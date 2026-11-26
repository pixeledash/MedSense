import asyncio
from unittest.mock import patch

import call_session
import pytest
from call_session import OPENING, run_call
from channel import ChannelClosed
from google.adk.agents import Agent
from google.adk.events.event import Event
from google.adk.runners import InMemoryRunner
from google.genai import types

pytestmark = pytest.mark.asyncio
AGENT = Agent(name="t", model="gemini-3.8-live", instruction="t")


class FakeChannel:
    call_id = "c1"

    def __init__(self, frames=(), drop=False, fail_send=False, block_send=False, block_close=False):
        self.frames, self.drop, self.fail_send = frames, drop, fail_send
        self.block_send, self.block_close = block_send, block_close
        self.log, self.events, self.closed = [], [], []

    async def incoming(self):
        for f in self.frames:
            yield f
        if not self.drop:
            await asyncio.Event().wait()

    async def send_audio(self, pcm24k):
        if self.fail_send:
            raise ChannelClosed
        if self.block_send:
            await asyncio.Event().wait()
        self.log.append(("audio", pcm24k))

    async def clear_audio(self):
        self.log.append(("clear",))

    async def send_event(self, event):
        self.events.append(event)

    async def close(self, reason):
        self.closed.append(reason)
        if self.block_close:
            await asyncio.Event().wait()


def content(*parts):
    return Event(author="t", content=types.Content(role="model", parts=list(parts)))


def audio(*chunks):
    return content(*[types.Part(inline_data=types.Blob(data=c, mime_type="audio/pcm;rate=24000")) for c in chunks])


def interrupted():
    return Event(author="t", interrupted=True)


async def drive(events, ch=None, hang=False, error=None, seen=None, on_event=lambda e: None):
    """Runs run_call with the ADK stream replaced by `events`. Returns the channel; the end reason is ch.closed[0]."""
    ch = ch or FakeChannel()
    live_closed = []

    async def run_live(self, **kw):
        if seen is not None:
            seen.update(kw)
        try:
            for e in events:
                yield e
            if error:
                raise error
            if hang:
                await asyncio.Event().wait()
        finally:
            await asyncio.sleep(0.01)  # closing a real Live session takes a few turns of the loop
            live_closed.append(True)

    with patch.object(InMemoryRunner, "run_live", run_live):
        reason = await asyncio.wait_for(run_call(ch, AGENT, on_event), 5)
    assert live_closed == [True]  # checked with no await since run_call returned: a Live session left open costs money
    assert ch.closed == [reason]
    return ch


async def drive_until_disconnect():
    return (await drive([], FakeChannel([b"\0\0"], drop=True), hang=True)).closed[0]


async def test_interruption_clears_playback_before_new_audio():
    ch = await drive([audio(b"a"), interrupted(), audio(b"b")])
    assert ch.log == [("audio", b"a"), ("clear",), ("audio", b"b")]
    assert {"type": "interrupted"} in ch.events


async def test_audio_of_the_interrupted_reply_is_not_played():
    stale = audio(b"stale")
    stale.interrupted = True
    assert (await drive([audio(b"a"), stale])).log == [("audio", b"a"), ("clear",)]


async def test_every_audio_part_is_forwarded():  # 3.x events carry several parts
    ch = await drive([audio(b"a", b"b")])
    assert ch.log == [("audio", b"a"), ("audio", b"b")]


async def test_channel_drop_returns_disconnected():
    assert await drive_until_disconnect() == "disconnected"


async def test_failed_send_returns_disconnected():
    assert (await drive([audio(b"a")], FakeChannel(fail_send=True), hang=True)).closed == ["disconnected"]


async def test_model_error_ends_the_call():
    assert (await drive([], error=ValueError("boom"))).closed == ["error"]


async def test_end_of_the_model_stream_ends_the_call():
    assert (await drive([audio(b"a")])).closed == ["agent_ended"]


async def test_call_stops_at_the_time_limit(monkeypatch):
    assert call_session.MAX_CALL_S == 8 * 60
    monkeypatch.setattr(call_session, "MAX_CALL_S", 0.05)
    assert (await drive([audio(b"a")], hang=True)).closed == ["time_limit"]


async def test_live_session_is_closed_when_the_call_ends_during_a_blocked_send(monkeypatch):
    monkeypatch.setattr(call_session, "MAX_CALL_S", 0.05)
    assert (await drive([audio(b"a")], FakeChannel(block_send=True))).closed == ["time_limit"]


async def test_call_returns_when_closing_the_channel_hangs(monkeypatch):
    assert call_session.CLOSE_TIMEOUT_S == 5
    monkeypatch.setattr(call_session, "CLOSE_TIMEOUT_S", 0.05)
    assert (await drive([], FakeChannel(block_close=True))).closed == ["agent_ended"]


async def test_error_log_has_the_type_and_call_id_but_not_the_text(caplog):
    await drive([], error=ValueError("SECRET"))
    assert "ValueError" in caplog.text and "c1" in caplog.text and "SECRET" not in caplog.text


def microphone_bytes(seen):
    q = seen["live_request_queue"]._queue
    return sum(len(r.blob.data) for r in (q.get_nowait() for _ in range(q.qsize())) if r.blob)


async def test_audio_flood_is_dropped_beyond_a_small_burst(monkeypatch):
    seen = {}
    monkeypatch.setattr(call_session, "monotonic", lambda: 100.0)
    await drive([], FakeChannel([bytes(1280)] * 1000, drop=True), hang=True, seen=seen)
    assert microphone_bytes(seen) == call_session.BURST_BYTES == 64_000  # 2 s


@pytest.mark.parametrize("seconds_per_frame", [0.04, 0.038])  # 40 ms frames, on time and from a clock 5% fast
async def test_real_time_audio_is_never_dropped(monkeypatch, seconds_per_frame):
    seen, clock = {}, iter(range(10**6))
    monkeypatch.setattr(call_session, "monotonic", lambda: next(clock) * seconds_per_frame)
    await drive([], FakeChannel([bytes(1280)] * 2000, drop=True), hang=True, seen=seen)
    assert microphone_bytes(seen) == 2000 * 1280


async def test_budget_refills_with_time_but_not_beyond_the_burst(monkeypatch):
    seen, times = {}, iter([0.0] + [0.0] * 60 + [1.0] * 60 + [1000.0] * 60)
    monkeypatch.setattr(call_session, "monotonic", lambda: next(times))
    await drive([], FakeChannel([bytes(1280)] * 180, drop=True), hang=True, seen=seen)
    # 50 frames of burst, then 1 s at 35,200 bytes/s is 27 frames, then a long silence refills only the burst
    assert microphone_bytes(seen) == (50 + 27 + 50) * 1280


async def test_opening_turn_is_sent_before_microphone_audio():
    seen = {}
    await drive([], FakeChannel([b"\1\0", b"\2\0"], drop=True), hang=True, seen=seen)
    sent = [await seen["live_request_queue"].get() for _ in range(3)]
    assert OPENING == "The patient has just joined. Begin with step 1."
    assert [p.text for p in sent[0].content.parts] == [OPENING]  # single part: ADK sends it as realtime text
    assert [(r.blob.data, r.blob.mime_type) for r in sent[1:]] == [
        (b"\1\0", "audio/pcm;rate=16000"),
        (b"\2\0", "audio/pcm;rate=16000"),
    ]


async def test_run_config():
    seen = {}
    await drive([], seen=seen)
    cfg = seen["run_config"]
    assert cfg.response_modalities == [types.Modality.AUDIO]
    assert cfg.input_audio_transcription and cfg.output_audio_transcription
    assert cfg.session_resumption and cfg.context_window_compression.sliding_window
    assert cfg.proactivity is None and cfg.enable_affective_dialog is None and cfg.save_live_blob is False


async def test_captions_tools_and_turn_end_become_events():
    heard = Event(author="user", input_transcription=types.Transcription(text="kab khulta hai", finished=True))
    said = Event(author="t", output_transcription=types.Transcription(text="Saat baje", finished=False))
    call = content(types.Part(function_call=types.FunctionCall(id="1", name="lab_hours", args={})))
    result = content(types.Part(function_response=types.FunctionResponse(id="1", name="lab_hours", response={})))
    all_events = []
    stream = [heard, call, result, said, Event(author="t", turn_complete=True)]
    ch = await drive(stream, on_event=all_events.append)
    assert ch.events == [
        {"type": "caption", "who": "patient", "text": "kab khulta hai", "final": True},
        {"type": "tool_call", "name": "lab_hours"},
        {"type": "tool_result", "name": "lab_hours"},
        {"type": "caption", "who": "agent", "text": "Saat baje", "final": False},
        {"type": "turn_complete"},
    ]
    assert all_events == stream
