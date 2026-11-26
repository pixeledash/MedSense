import asyncio
import logging
from collections.abc import Callable
from contextlib import aclosing, suppress
from time import monotonic

from google.adk.agents import Agent
from google.adk.agents.run_config import RunConfig, StreamingMode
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
APP = "call-agent"
RUN_CONFIG = RunConfig(
    streaming_mode=StreamingMode.BIDI,
    response_modalities=[types.Modality.AUDIO],
    input_audio_transcription=types.AudioTranscriptionConfig(),
    output_audio_transcription=types.AudioTranscriptionConfig(),
    session_resumption=types.SessionResumptionConfig(),
    context_window_compression=types.ContextWindowCompressionConfig(sliding_window=types.SlidingWindow()),
)


async def forward(channel: CallChannel, event: Event) -> None:
    if event.interrupted:  # any audio in this event belongs to the reply the caller just cut off
        await channel.clear_audio()
        await channel.send_event({"type": "interrupted"})
    else:
        for part in (event.content and event.content.parts) or []:
            if part.inline_data and part.inline_data.data:
                await channel.send_audio(part.inline_data.data)
    for call in event.get_function_calls():
        await channel.send_event({"type": "tool_call", "name": call.name})
    for result in event.get_function_responses():
        await channel.send_event({"type": "tool_result", "name": result.name})
    for who, t in (("patient", event.input_transcription), ("agent", event.output_transcription)):
        if t and t.text:
            await channel.send_event({"type": "caption", "who": who, "text": t.text, "final": bool(t.finished)})
    if event.turn_complete:
        await channel.send_event({"type": "turn_complete"})


async def run_call(channel: CallChannel, agent: Agent, on_event: Callable[[Event], None]) -> str:
    """Runs one call to its end. Returns disconnected, agent_ended, time_limit or error."""
    runner = InMemoryRunner(agent=agent, app_name=APP)
    session = await runner.session_service.create_session(app_name=APP, user_id="patient")
    queue = LiveRequestQueue()
    queue.send_content(types.Content(role="user", parts=[types.Part(text=OPENING)]))

    async def listen() -> str:
        budget, last = BURST_BYTES, monotonic()
        async for pcm in channel.incoming():
            now = monotonic()
            budget, last = min(BURST_BYTES, budget + (now - last) * MAX_BYTES_PER_S), now
            if len(pcm) <= budget:  # ADK's queue is unbounded, so faster than real time is dropped
                budget -= len(pcm)
                queue.send_realtime(types.Blob(data=pcm, mime_type="audio/pcm;rate=16000"))
        return "disconnected"

    async def speak() -> str:
        stream = runner.run_live(
            user_id="patient", session_id=session.id, live_request_queue=queue, run_config=RUN_CONFIG
        )
        async with aclosing(stream) as events:
            async for event in events:
                on_event(event)
                await forward(channel, event)
        return "agent_ended"

    tasks = [asyncio.create_task(listen()), asyncio.create_task(speak())]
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
