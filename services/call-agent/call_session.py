import asyncio
import logging
import os
from collections.abc import Callable
from contextlib import aclosing, suppress
from time import monotonic

from google.adk.agents import Agent
from google.adk.agents.run_config import RunConfig, StreamingMode, ToolThreadPoolConfig
from google.adk.events.event import Event
from google.adk.live.live_request_queue import LiveRequestQueue
from google.adk.runners import InMemoryRunner
from google.genai import types

from channel import CallChannel, ChannelClosed

OPENING = "The patient has just joined. Begin with step 1."
MAX_CALL_S = 8 * 60  # the Live API cuts a connection at about 10 minutes
CLOSE_TIMEOUT_S = 5
MAX_BYTES_PER_S = 35_200  # 16 kHz PCM16 plus 10% for clock drift
BURST_BYTES = 64_000  # 2 s, so a short network stall loses nothing
GREETING_HOLD_S = 3  # longest the caller can go unheard while the agent's greeting is due
GOODBYE_S = 20  # longest the agent may keep talking once a tool has ended the call
MUST_END_POLL_S = 0.1
APP = "call-agent"


VAD_ENV = {  # environment variable -> AutomaticActivityDetection field. Unset: the model's own default.
    "VAD_SILENCE_MS": "silence_duration_ms",  # the pause that ends the caller's turn
    "VAD_PREFIX_MS": "prefix_padding_ms",  # speech needed before a turn, or a barge-in, starts
    "VAD_START": "start_of_speech_sensitivity",  # low or high; low: noise is less likely to start a turn
    "VAD_END": "end_of_speech_sensitivity",  # low or high
}


def _vad() -> dict:
    """Read once at import, so a bad value stops the server at boot instead of failing every call."""
    vad = {}
    for name, field in VAD_ENV.items():
        if (value := os.environ.get(name)) is None:
            continue
        if field.endswith("_ms"):
            if not value.isdigit() or int(value) == 0:
                raise SystemExit(f"{name} must be a whole number of milliseconds above 0, not {value!r}")
            vad[field] = int(value)
        elif value in ("low", "high"):
            vad[field] = f"{field.split('_')[0].upper()}_SENSITIVITY_{value.upper()}"  # e.g. START_SENSITIVITY_LOW
        else:
            raise SystemExit(f"{name} must be low or high, not {value!r}")
    return vad


VAD = _vad()


def run_config() -> RunConfig:
    return RunConfig(
        streaming_mode=StreamingMode.BIDI,
        response_modalities=[types.Modality.AUDIO],
        input_audio_transcription=types.AudioTranscriptionConfig(),
        output_audio_transcription=types.AudioTranscriptionConfig(),
        session_resumption=types.SessionResumptionConfig(),
        context_window_compression=types.ContextWindowCompressionConfig(sliding_window=types.SlidingWindow()),
        realtime_input_config=types.RealtimeInputConfig(
            automatic_activity_detection=types.AutomaticActivityDetection(**VAD)
        ) if VAD else None,
        # The tools are sync Firestore calls: never on the event loop. ADK keeps one pool per event loop, shared by every
        # call on the instance, so size it for the instance's calls (deploy.sh sets no --concurrency: 32).
        tool_thread_pool_config=ToolThreadPoolConfig(max_workers=32),
    )


async def forward(channel: CallChannel, event: Event) -> bool:
    """Sends one event to the caller. Returns whether it carried agent audio."""
    sent = False
    if event.interrupted:  # any audio in this event belongs to the reply the caller just cut off
        await channel.clear_audio()
        await channel.send_event({"type": "interrupted"})
    else:
        for part in (event.content and event.content.parts) or []:
            if part.inline_data and part.inline_data.data:
                await channel.send_audio(part.inline_data.data)
                sent = True
    for call in event.get_function_calls():
        await channel.send_event({"type": "tool_call", "name": call.name})
    for result in event.get_function_responses():  # the status only (ok, retry, unclear...), never a value
        status = result.response.get("status") if isinstance(result.response, dict) else None
        await channel.send_event({"type": "tool_result", "name": result.name, "status": status})
    for who, t in (("patient", event.input_transcription), ("agent", event.output_transcription)):
        if t and t.text:
            await channel.send_event({"type": "caption", "who": who, "text": t.text, "final": bool(t.finished)})
    if event.turn_complete:
        await channel.send_event({"type": "turn_complete"})
    return sent


async def run_call(channel: CallChannel, agent: Agent, on_event: Callable[[Event], None],
                   on_caller_audio: Callable[[bytes], None] = lambda pcm: None,
                   must_end: Callable[[], bool] = lambda: False) -> str:
    """Runs one call to its end. Returns disconnected, agent_ended, time_limit or error.
    on_caller_audio sees each frame the model hears. Once must_end() is true, the call ends with the agent's turn."""
    runner = InMemoryRunner(agent=agent, app_name=APP)
    session = await runner.session_service.create_session(app_name=APP, user_id="patient")
    queue = LiveRequestQueue()
    queue.send_content(types.Content(role="user", parts=[types.Part(text=OPENING)]))
    greeted = asyncio.Event()

    async def listen() -> str:
        budget, last = BURST_BYTES, monotonic()
        hold_until = last + GREETING_HOLD_S  # in case the first turn never ends at all
        async for pcm in channel.incoming():
            now = monotonic()
            # The agent speaks first. A "hello?" heard before that made the model wait for the caller (6.5 s).
            if not greeted.is_set() and now < hold_until:
                continue
            budget, last = min(BURST_BYTES, budget + (now - last) * MAX_BYTES_PER_S), now
            if len(pcm) <= budget:  # ADK's queue is unbounded, so faster than real time is dropped
                budget -= len(pcm)
                queue.send_realtime(types.Blob(data=pcm, mime_type="audio/pcm;rate=16000"))
                on_caller_audio(pcm)
        return "disconnected"

    async def speak() -> str:
        stream = runner.run_live(
            user_id="patient", session_id=session.id, live_request_queue=queue, run_config=run_config()
        )
        async with aclosing(stream) as events:
            async for event in events:
                on_event(event)
                # Any end of the first turn releases the caller, with or without audio in it.
                if await forward(channel, event) or event.turn_complete or event.interrupted:
                    greeted.set()
                if event.turn_complete and must_end():  # the goodbye has been sent in full
                    break
        return "agent_ended"

    async def goodbye() -> str:
        while not must_end():  # set by a tool, on a worker thread
            await asyncio.sleep(MUST_END_POLL_S)
        await asyncio.sleep(GOODBYE_S)  # the end of the agent's turn normally comes long before this
        return "agent_ended"

    tasks = [asyncio.create_task(listen()), asyncio.create_task(speak()), asyncio.create_task(goodbye())]
    try:
        done, _ = await asyncio.wait(tasks, timeout=MAX_CALL_S, return_when=asyncio.FIRST_COMPLETED)
        reason = await done.pop() if done else "time_limit"
    except ChannelClosed:
        reason = "disconnected"
    except Exception as e:  # the text could quote the caller, so only the type is logged
        logging.error("call failed callId=%s error=%s", channel.call_id, type(e).__name__)
        reason = "error"
    finally:
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
    with suppress(TimeoutError):
        await asyncio.wait_for(channel.close(reason), CLOSE_TIMEOUT_S)
    return reason
