import json

import call_agent
import pytest
from starlette.websockets import WebSocketDisconnect
from test_call_lifecycle import CALL, ORIGIN, TOKEN, call_doc, connect, env, join  # noqa: F401 (env is a fixture)


@pytest.fixture(autouse=True)
def calls(env, monkeypatch):
    """run_call replaced by one that says it started, then echoes microphone frames. Returns the frames per call."""
    monkeypatch.setenv("ALLOWED_ORIGINS", f"{ORIGIN},https://medsense-hack.web.app")
    started = []

    async def fake(channel, agent, on_event, *a):
        started.append([])
        await channel.send_event({"type": "started"})  # so a wrongly accepted join fails a test instead of hanging it
        async for pcm in channel.incoming():
            started[-1].append(pcm)
            await channel.send_audio(pcm)
        return "disconnected"

    monkeypatch.setattr(call_agent, "run_call", fake)
    return started


def refused(send=None, data=None):
    """Connects, sends one first message, returns the close code."""
    with connect() as ws:
        if send:
            getattr(ws, send)(data)
        with pytest.raises(WebSocketDisconnect) as e:
            ws.receive_text()
    return e.value.code


def start(ws):
    ws.send_json(join())
    assert ws.receive_json() == {"type": "started"}


def test_right_token_starts_one_call(calls):
    with connect() as ws:
        start(ws)
        ws.send_bytes(b"\1\0")
        assert ws.receive_bytes() == b"\1\0"
        ws.send_json(join())  # a second join does not start a second call
        ws.send_bytes(b"\2\0")
        assert ws.receive_bytes() == b"\2\0"
    assert calls == [[b"\1\0", b"\2\0"]]


@pytest.mark.parametrize(
    "send,data",
    [
        ("send_json", join(token="wrong")),
        ("send_json", join(token="")),
        ("send_json", join(token=None)),
        ("send_json", join(token=7)),
        ("send_json", join(token="कुंजी")),
        ("send_json", join(token=[TOKEN])),
        ("send_json", join(call_id="")),
        ("send_json", join(call_id=None)),
        ("send_json", join(call_id="calls/" + CALL)),
        ("send_json", join(call_id="../" + CALL)),
        ("send_json", join(call_id="x" * 129)),
        ("send_json", {"type": "join", "callId": CALL}),
        ("send_json", {"type": "join", "token": TOKEN}),
        ("send_json", {**join(), "type": "other"}),
        ("send_json", [CALL, TOKEN]),
        ("send_text", "not json"),
        ("send_text", "[" * 100_000),
        ("send_bytes", b"\1\0"),
    ],
)
def test_bad_first_message_closes_4403(calls, env, send, data):
    assert refused(send, data) == 4403
    assert calls == [] and call_doc(env)["status"] == "ringing"


def test_silent_client_closes_4403(calls, monkeypatch):
    assert call_agent.JOIN_TIMEOUT_S == 5
    monkeypatch.setattr(call_agent, "JOIN_TIMEOUT_S", 0.05)
    assert refused() == 4403
    assert calls == []


@pytest.mark.parametrize("origin", [None, "", "https://evil.example", ORIGIN + ".evil.example", ORIGIN[:-1], "null"])
def test_unlisted_origin_is_refused(calls, origin):
    with pytest.raises(WebSocketDisconnect) as e, connect(origin):
        pass
    assert e.value.code == 4403
    assert calls == []


@pytest.mark.parametrize("allowed", [None, "", ","])
@pytest.mark.parametrize("origin", [None, "", ORIGIN])
def test_no_allowed_origins_refuses_everyone(calls, monkeypatch, allowed, origin):
    monkeypatch.delenv("ALLOWED_ORIGINS") if allowed is None else monkeypatch.setenv("ALLOWED_ORIGINS", allowed)
    with pytest.raises(WebSocketDisconnect) as e, connect(origin):
        pass
    assert e.value.code == 4403


def test_odd_or_oversized_audio_frames_are_dropped(calls):
    with connect() as ws:
        start(ws)
        for frame in (b"\1", b"\0" * 1282, b"", b"\0" * 1280):
            ws.send_bytes(frame)
        ws.receive_bytes()
    assert calls == [[b"\0" * 1280]]


def test_latency_samples_are_logged_one_line_each_without_text(calls, capsys):
    with connect() as ws:
        start(ws)
        for m in (
            {"type": "latency", "kind": "reply", "ms": 812.4, "text": "SECRET"},
            {"type": "latency", "kind": "barge_in", "ms": 90},
            {"type": "latency", "kind": "SECRET", "ms": 1},
            {"type": "latency", "kind": ["reply"], "ms": 1},
            {"type": "latency", "kind": "reply", "ms": "SECRET"},
            {"type": "latency", "kind": "reply", "ms": -1},
            {"type": "latency", "kind": "reply", "ms": 10**9},
            {"type": "latency", "kind": "reply"},
            {"type": "SECRET"},
            ["SECRET"],
        ):
            ws.send_json(m)
        ws.send_text('{"type": "latency", "kind": "reply", "ms": NaN}')
        ws.send_text("SECRET")
        ws.send_bytes(b"\0\0")
        ws.receive_bytes()
    out = capsys.readouterr().out
    lines = [json.loads(x) for x in out.splitlines() if '"latency"' in x]
    assert [(x["kind"], x["ms"]) for x in lines] == [("reply", 812), ("barge_in", 90)]
    assert all(x["callId"] == CALL and x["model"] for x in lines)
    assert "SECRET" not in out and TOKEN not in out


def test_latency_messages_are_capped_per_call(calls, capsys):
    with connect() as ws:
        start(ws)
        for _ in range(call_agent.MAX_LATENCY_MESSAGES + 50):
            ws.send_json({"type": "latency", "kind": "reply", "ms": 1})
        ws.send_bytes(b"\0\0")  # audio still flows
        ws.receive_bytes()
    assert call_agent.MAX_LATENCY_MESSAGES == 200
    assert capsys.readouterr().out.count('"latency"') == 200


def test_channel_close_sends_ended(monkeypatch):
    async def fake(channel, agent, on_event, *a):
        await channel.clear_audio()
        await channel.close("time_limit")
        return "time_limit"

    monkeypatch.setattr(call_agent, "run_call", fake)
    with connect() as ws:
        ws.send_json(join())
        assert ws.receive_json() == {"type": "clear"}
        assert ws.receive_json() == {"type": "ended", "reason": "time_limit"}
        with pytest.raises(WebSocketDisconnect) as e:
            ws.receive_text()
    assert e.value.code == 1000


def test_call_started_logs_model_and_vad(calls, capsys, monkeypatch, env):
    for want in ({"silence_duration_ms": 400, "start_of_speech_sensitivity": "START_SENSITIVITY_LOW"}, {}):
        monkeypatch.setattr(call_agent, "VAD", want)
        env.db.collection("calls").document(CALL).update({"status": "ringing"})
        with connect() as ws:
            start(ws)
        line = next(json.loads(x) for x in capsys.readouterr().out.splitlines() if '"call_started"' in x)
        assert (line["model"], line["vad"], line["callId"]) == (call_agent.MODEL, want, CALL)


def test_spike_key_and_spike_tool_are_gone():
    assert not hasattr(call_agent, "lab_hours") and not hasattr(call_agent, "INSTRUCTION")
    assert "SPIKE_KEY" not in open(call_agent.__file__).read()
