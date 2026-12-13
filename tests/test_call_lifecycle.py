"""The real call, end to end over the WebSocket: Firestore emulator, a scripted stand-in for the Live model that calls
the real tools, and fakes for the bucket, Pub/Sub and BigQuery."""
import asyncio
import io
import json
import threading
import time
import wave
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import patch

import call_agent
import call_session
import pytest
import scheduling
from fastapi.testclient import TestClient
from google.adk.events.event import Event
from google.adk.runners import InMemoryRunner
from google.cloud import firestore
from google.genai import types
from call_tools import CallContext
from prompt import build_booking_prompt, build_prompt
from recorder import Recorder
from seed import data
from starlette.websockets import WebSocketDisconnect

ORIGIN = "http://localhost:5173"
CALL = "call_r1"
TOKEN = "tok_" + "Z" * 40
NAME = "Asha Verma"
c = TestClient(call_agent.app)


def seed_call(db, status="ringing", expires=timedelta(hours=1), report=None):
    db.collection("labs").document("lab1").set(data.LAB)
    db.collection("patients").document("p1").set(
        {"labId": "lab1", "name": NAME, "yearOfBirth": 1985, "preferredLanguage": "ta"})
    db.collection("reports").document("r1").set(report or {
        "labId": "lab1", "patientId": "p1", "status": "call_scheduled", "hasCritical": False,
        "tests": [{"name": "Hemoglobin", "code": "HGB", "value": "14.8", "unit": "g/dL", "flag": "normal"}]})
    ref = db.collection("calls").document(CALL)
    ref.set({"labId": "lab1", "reportId": "r1", "patientId": "p1", "status": status, "attempt": 1})
    ref.collection("private").document("link").set(
        {"token": TOKEN, "joinUrl": f"https://x/call.html#c={CALL}&t={TOKEN}",
         "expiresAt": datetime.now(timezone.utc) + expires})


def seed_booking_call(db, status="ringing"):
    """Makes the call the update call of booking a1, an approved re-test whose seat is held in a future slot.
    The call keeps its id, so the helpers below apply to it."""
    seed_call(db, status)
    db.collection("slots").document("s1").set({"labId": "lab1", "type": "book_retest", "capacity": 3, "booked": 1,
                                               "start": datetime.now(timezone.utc) + timedelta(days=1)})
    db.collection("actions").document("a1").set(
        {"labId": "lab1", "reportId": "r1", "patientId": "p1", "type": "book_retest", "status": "approved",
         "seatHeld": True, "slotId": "s1", "update": {"status": "scheduled", "callId": CALL}})
    db.collection("calls").document(CALL).update({"purpose": "booking", "actionId": "a1"})


def booking_update(env):
    return env.db.collection("actions").document("a1").get().get("update")


def report_doc(env):
    return env.db.collection("reports").document("r1").get().to_dict()


@pytest.fixture
def env(db, monkeypatch):
    """A ringing call with its link, and every outside service replaced by a recorder."""
    e = SimpleNamespace(db=db, bucket={}, published=[], events=[], fail_publish=False)

    def publish(call_id):
        if e.fail_publish:
            raise RuntimeError("pubsub down")
        e.published.append(call_id)

    monkeypatch.setattr(call_agent.deps, "db", lambda: db)
    monkeypatch.setattr(call_agent.deps, "put", lambda path, body, kind: e.bucket.__setitem__(path, (body, kind)))
    monkeypatch.setattr(call_agent.deps, "publish", publish)
    monkeypatch.setattr(call_agent, "log_event", lambda type, **kw: e.events.append((type, kw)))
    monkeypatch.setenv("ALLOWED_ORIGINS", ORIGIN)
    monkeypatch.setenv("BUCKET", "test-bucket")
    seed_call(db)
    return e


def connect(origin=ORIGIN):
    return c.websocket_connect("/ws", headers={} if origin is None else {"origin": origin})


def join(call_id=CALL, token=TOKEN):
    return {"type": "join", "callId": call_id, "token": token}


def close_code(message):
    """Connects, sends one first message, returns the close code and reason."""
    with connect() as ws:
        ws.send_json(message)
        with pytest.raises(WebSocketDisconnect) as e:
            ws.receive_text()
    return e.value.code, e.value.reason


def call_doc(env):
    return env.db.collection("calls").document(CALL).get().to_dict()


def wait_for(check, timeout=10):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if check():
            return
        time.sleep(0.02)
    raise AssertionError("timed out")


def ended(env):
    """Waits for the server to finish the call: status written and the publish tried."""
    wait_for(lambda: call_doc(env).get("status") not in ("ringing", "in_progress") and "endedPublished" in call_doc(env)
             and (env.published or env.fail_publish or call_doc(env)["endedPublished"]))
    time.sleep(0.1)  # a second publish, if there were one, would come now


# ---- the stand-in for the Live model -------------------------------------------------------------
def audio(pcm):
    return Event(author="call_agent", content=types.Content(
        role="model", parts=[types.Part(inline_data=types.Blob(data=pcm, mime_type="audio/pcm;rate=24000"))]))


def said(who, text):
    t = types.Transcription(text=text, finished=True)
    return Event(author="user" if who == "patient" else "call_agent",
                 **{"input_transcription" if who == "patient" else "output_transcription": t})


TURN_END = Event(author="call_agent", turn_complete=True)
GREETING = [audio(b"\1\0"), TURN_END]  # the greeting releases the caller's audio


def tool(name, **args):
    return ("tool", name, args)


def hear(n=1):
    return ("hear", n)


def live(*steps, seen=None):
    """Replaces runner.run_live: plays `steps` and then stays connected. A tool step calls the real tool on a worker
    thread, as ADK's pool does, and yields its result. A hear step waits for that many microphone frames."""
    async def run_live(self, *, live_request_queue, run_config, **kw):
        if seen is not None:
            seen.update(agent=self.agent, run_config=run_config)
        tools = {t.name: t.func for t in self.agent.tools}
        for s in steps:
            if isinstance(s, Event):
                yield s
            elif isinstance(s, float):
                await asyncio.sleep(s)
            elif s[0] == "quiet_tool":  # its result event never reaches the stream
                await asyncio.to_thread(tools[s[1]], **s[2])
            elif s[0] == "tool":
                out = await asyncio.to_thread(tools[s[1]], **s[2])
                yield Event(author="call_agent", content=types.Content(role="user", parts=[
                    types.Part(function_response=types.FunctionResponse(id=s[1], name=s[1], response=out))]))
            elif s[0] == "hear":
                n = 0
                while n < s[1]:
                    n += (await live_request_queue.get()).blob is not None
        await asyncio.Event().wait()

    return patch.object(InMemoryRunner, "run_live", run_live)


def until(ws, kind, name=None):
    """Reads the page's messages until an event of `kind` (and tool `name`). Returns the audio seen on the way."""
    pcm = []
    while True:
        m = ws.receive()
        if m.get("bytes") is not None:
            pcm.append(m["bytes"])
        elif (e := json.loads(m["text"]))["type"] == kind and e.get("name", name) == name:
            return pcm


def to_the_end(ws):
    """Reads until the server closes. Returns the audio and events received."""
    pcm, events = [], []
    with pytest.raises(WebSocketDisconnect) as e:
        while True:
            m = ws.receive()
            if m["type"] == "websocket.close":
                raise WebSocketDisconnect(m.get("code", 1000), m.get("reason"))
            if m.get("bytes") is not None:
                pcm.append(m["bytes"])
            else:
                events.append(json.loads(m["text"]))
    return pcm, events, e.value.code


def start(ws):
    ws.send_json(join())
    until(ws, "turn_complete")  # the greeting has played; the caller is heard from now on


def wav(env, name):
    with wave.open(io.BytesIO(env.bucket[f"calls/{CALL}/{name}"][0])) as w:
        return w.getframerate(), w.readframes(w.getnframes())


def transcript(env):
    return [(t["role"], t["text"]) for t in json.loads(env.bucket[f"calls/{CALL}/transcript.json"][0])]


# ---- join ------------------------------------------------------------------------------------------
def test_wrong_token_closes_4403(env):
    for message in (join(token="wrong"), join(token=TOKEN[:-1]), join(token=TOKEN + "x"), join(call_id="call_r2")):
        assert close_code(message) == (4403, "")  # unknown call and wrong token look the same
    assert call_doc(env)["status"] == "ringing" and env.published == []


def test_not_ringing_closes_4409(env):
    for status in ("scheduled", "completed", "failed", "no_answer"):
        env.db.collection("calls").document(CALL).update({"status": status})
        assert close_code(join()) == (4409, "")
        assert call_doc(env)["status"] == status and "startedAt" not in call_doc(env)


def test_expired_link_closes_4410(env):
    seed_call(env.db, expires=timedelta(seconds=-1))
    assert close_code(join()) == (4410, "")
    assert call_doc(env)["status"] == "ringing"


def test_expired_link_with_a_wrong_token_says_nothing_about_expiry(env):
    seed_call(env.db, expires=timedelta(seconds=-1))
    assert close_code(join(token="wrong")) == (4403, "")


def test_second_join_refused(env):
    with live(*GREETING), connect() as first:
        start(first)
        assert call_doc(env)["status"] == "in_progress" and call_doc(env)["startedAt"]
        assert close_code(join()) == (4409, "")  # the same link, opened again while the call runs
        first.close()
        ended(env)
    assert close_code(join()) == (4409, "")  # and after it ended
    assert env.published == [CALL]


def test_two_joins_at_once_start_one_call(env):  # ringing -> in_progress is a transaction
    results = []

    def admit():
        results.append(call_agent.admit(env.db, CALL, TOKEN))

    threads = [threading.Thread(target=admit) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(r if isinstance(r, int) else 0 for r in results) == [0, 4409, 4409, 4409]


def test_disallowed_origin_refused(env):
    for origin in (None, "https://evil.example", ORIGIN + ".evil.example"):
        with pytest.raises(WebSocketDisconnect) as e, connect(origin):
            pass
        assert e.value.code == 4403
    assert call_doc(env)["status"] == "ringing"


@pytest.mark.parametrize("collection,id,fields", [
    ("reports", "r1", {"patientId": "someone-else"}),  # make_call_tools refuses it
    ("labs", "lab1", {"name": firestore.DELETE_FIELD}),  # the prompt cannot be built
])
def test_bad_records_start_no_call(env, collection, id, fields):
    env.db.collection(collection).document(id).update(fields)
    assert close_code(join()) == (1011, "")
    assert call_doc(env)["status"] == "ringing"  # left for the ring timeout to retry


def test_call_uses_the_reviewed_tools_prompt_and_a_tool_thread_pool(env):
    seen = {}
    with live(*GREETING, seen=seen), connect() as ws:
        start(ws)
        ws.close()
        ended(env)
    agent, cfg = seen["agent"], seen["run_config"]
    assert [t.name for t in agent.tools] == [
        "record_consent", "verify_identity", "get_report_summary", "list_slots", "book_slot",
        "request_doctor_callback", "escalate_to_human", "set_preferred_language", "end_call"]
    assert agent.model == call_agent.MODEL
    prompt = agent.instruction(None)  # a provider: braces in a lab name are never read as state placeholders
    assert data.LAB["name"] in prompt and "Tamil" in prompt  # the patient's saved language
    assert NAME not in prompt and "1985" not in prompt
    assert prompt == build_prompt(SimpleNamespace(lab=data.LAB, language="ta"))
    assert cfg.tool_thread_pool_config is not None  # sync tools (Firestore) never run on the event loop


# ---- consent and recording -------------------------------------------------------------------------
def test_no_audio_or_transcript_without_consent(env):
    with live(*GREETING, hear(), said("patient", "nahin"), tool("record_consent", given=False),
              audio(b"\5\0"), said("agent", "Theek hai"), TURN_END), connect() as ws:
        start(ws)
        ws.send_bytes(b"\7\0")
        to_the_end(ws)
        ended(env)
    assert env.bucket == {}
    doc = call_doc(env)
    assert doc["status"] == "escalated" and doc["consentGiven"] is False and doc["identityVerified"] is False
    assert "transcriptUri" not in doc and "recordingUri" not in doc
    assert env.db.collection("escalations").document(f"{CALL}_consent_refused").get().exists
    assert env.published == [CALL]


def test_consent_never_given_saves_nothing(env):
    with live(*GREETING, hear(), said("patient", "hello?")), connect() as ws:
        start(ws)
        ws.send_bytes(b"\7\0")
        until(ws, "caption")
        ws.close()
        ended(env)
    assert env.bucket == {}
    assert call_doc(env)["status"] == "failed" and call_doc(env)["consentGiven"] is False


def test_recording_starts_after_consent(env):
    with live(*GREETING, hear(), said("patient", "haan theek hai"), tool("record_consent", given=True),
              audio(b"\2\0"), said("agent", "Year of birth?"), hear(), said("patient", "1985"),
              tool("verify_identity", year_of_birth=1985), tool("end_call", status="completed"),
              audio(b"\3\0"), said("agent", "Bye"), TURN_END), connect() as ws:
        start(ws)
        ws.send_bytes(b"\7\0")  # before consent: never kept
        until(ws, "tool_result", "record_consent")
        ws.send_bytes(b"\x08\0")
        to_the_end(ws)
        ended(env)
    assert set(env.bucket) == {f"calls/{CALL}/{n}" for n in ("patient.wav", "agent.wav", "transcript.json")}
    assert wav(env, "patient.wav") == (16000, b"\x08\0")
    assert wav(env, "agent.wav") == (24000, b"\2\0\3\0")  # not the greeting, said before consent
    assert transcript(env) == [("agent", "Year of birth?"), ("patient", "1985"), ("agent", "Bye")]
    turns = json.loads(env.bucket[f"calls/{CALL}/transcript.json"][0])
    assert all(datetime.fromisoformat(t["ts"]).tzinfo for t in turns)
    assert env.bucket[f"calls/{CALL}/transcript.json"][1] == "application/json"
    doc = call_doc(env)
    assert doc["status"] == "completed" and doc["consentGiven"] is True and doc["identityVerified"] is True
    assert doc["transcriptUri"] == f"gs://test-bucket/calls/{CALL}/transcript.json"
    assert doc["recordingUri"] == f"gs://test-bucket/calls/{CALL}/"
    assert doc["endedAt"] and doc["endedPublished"] is True
    assert env.published == [CALL]


def test_tab_close_ends_once_as_failed(env):
    with live(*GREETING, hear(), said("patient", "haan ji"), tool("record_consent", given=True), said("agent", "Thank you"),
              hear(), said("patient", "mera saal")), connect() as ws:
        start(ws)
        ws.send_bytes(b"\7\0")
        until(ws, "tool_result", "record_consent")
        ws.send_bytes(b"\x08\0")
        until(ws, "caption")
        until(ws, "caption")
        ws.close()  # the patient closes the tab
        ended(env)
    doc = call_doc(env)
    assert doc["status"] == "failed" and doc["endedPublished"] is True and doc["consentGiven"] is True
    assert transcript(env) == [("agent", "Thank you"), ("patient", "mera saal")]  # kept
    assert env.published == [CALL]


# ---- ending ----------------------------------------------------------------------------------------
def test_goodbye_is_not_cut_when_must_end_flips_during_a_turn(env):
    with live(*GREETING, hear(), said("patient", "nahin"), tool("record_consent", given=False), 0.3, audio(b"\4\0"), 0.3, audio(b"\5\0"),
              TURN_END, audio(b"\6\0")), connect() as ws:
        start(ws)
        ws.send_bytes(b"\7\0")
        t = time.monotonic()
        pcm, events, code = to_the_end(ws)
        ended(env)
    assert pcm == [b"\4\0", b"\5\0"]  # the whole goodbye, and nothing after its turn ended
    assert events[-1] == {"type": "ended", "reason": "agent_ended"} and code == 1000
    assert time.monotonic() - t < 5  # closed at the end of the turn, not at the 20 s cap


def test_must_end_forces_close_within_20s(env, monkeypatch):
    assert call_session.GOODBYE_S == 20
    monkeypatch.setattr(call_session, "GOODBYE_S", 0.3)
    with live(*GREETING, hear(), said("patient", "nahin"), tool("record_consent", given=False), audio(b"\4\0")), connect() as ws:
        start(ws)
        ws.send_bytes(b"\7\0")
        pcm, events, code = to_the_end(ws)  # the model never ends its turn
        ended(env)
    assert pcm == [b"\4\0"] and events[-1] == {"type": "ended", "reason": "agent_ended"}
    assert call_doc(env)["status"] == "escalated" and env.published == [CALL]


def test_escalated_call_ends_escalated(env):
    with live(*GREETING, hear(), said("patient", "haan ji"), tool("record_consent", given=True), tool("verify_identity", year_of_birth=1985),
              tool("escalate_to_human", reason="distress"), tool("end_call", status="completed"), TURN_END), \
            connect() as ws:
        start(ws)
        ws.send_bytes(b"\7\0")
        to_the_end(ws)
        ended(env)
    assert call_doc(env)["status"] == "escalated"
    assert env.db.collection("escalations").document(f"{CALL}_distress").get().exists
    assert env.published == [CALL]


@pytest.mark.parametrize("steps,want", [
    ([said("patient", "haan ji"), tool("record_consent", given=True), tool("verify_identity", year_of_birth=1985),
      tool("end_call", status="completed"), TURN_END], "completed"),
    ([said("patient", "haan ji"), tool("record_consent", given=True), tool("verify_identity", year_of_birth=1985),
      tool("end_call", status="failed"), TURN_END], "failed"),
    ([said("patient", "haan ji"), tool("record_consent", given=True), tool("end_call", status="completed"), TURN_END], "failed"),  # not verified
    ([said("patient", "haan ji"), tool("record_consent", given=True), tool("escalate_to_human", reason="asked_for_human"),
      tool("end_call", status="completed"), TURN_END], "escalated"),
    ([said("patient", "haan ji"), tool("record_consent", given=True), tool("verify_identity", year_of_birth=1985)], "failed"),  # dropped
    ([said("patient", "haan ji"), tool("record_consent", given=True), tool("escalate_to_human", reason="emergency")], "escalated"),  # dropped
], ids=["completed", "model_says_failed", "unverified", "escalated", "dropped", "dropped_escalated"])
def test_final_status(env, steps, want):
    with live(*GREETING, hear(), *steps), connect() as ws:
        start(ws)
        ws.send_bytes(b"\7\0")
        if steps[-1] is TURN_END:
            to_the_end(ws)
        else:
            until(ws, "tool_result", steps[-1][1])
            ws.close()
        ended(env)
    assert call_doc(env)["status"] == want and env.published == [CALL]
    assert env.db.collection("reports").document("r1").get().get("status") == "called"  # the patient joined


def test_time_limit_ends_as_failed(env, monkeypatch):
    monkeypatch.setattr(call_session, "MAX_CALL_S", 0.5)
    with live(*GREETING, hear(), said("patient", "haan ji"), tool("record_consent", given=True), tool("verify_identity", year_of_birth=1985)), \
            connect() as ws:
        start(ws)
        ws.send_bytes(b"\7\0")
        _, events, _ = to_the_end(ws)
        ended(env)
    assert events[-1] == {"type": "ended", "reason": "time_limit"}
    assert call_doc(env)["status"] == "failed" and env.published == [CALL]


def test_failed_publish_is_left_for_the_sweep(env):
    env.fail_publish = True
    with live(*GREETING), connect() as ws:
        start(ws)
        ws.close()
        ended(env)
    doc = call_doc(env)
    assert doc["status"] == "failed" and doc["endedPublished"] is False and env.published == []
    swept = []
    scheduling.sweep(env.db, lambda cid, lab, status: swept.append((cid, status)), datetime.now(timezone.utc))
    assert swept == [(CALL, "failed")] and call_doc(env)["endedPublished"] is True


def test_call_ended_elsewhere_is_not_published_again(env, capsys):
    out = []
    with live(*GREETING, hear()), connect() as ws:
        start(ws)
        # the sweep gave up on this call and published it while the agent was still connected
        env.db.collection("calls").document(CALL).update(
            {"status": "failed", "endedPublished": True, "endedBy": "portal-api-sweep"})
        ws.close()
        wait_for(lambda: out.append(capsys.readouterr().out) or "call_already_ended" in "".join(out))
    doc = call_doc(env)
    assert env.published == [] and doc["status"] == "failed"
    assert doc["endedPublished"] is True and doc["endedBy"] == "portal-api-sweep"  # nothing of ours was written
    assert env.events == []


def test_end_status_does_not_depend_on_the_event_stream(env):
    with live(*GREETING, hear(), said("patient", "haan ji"), tool("record_consent", given=True), tool("verify_identity", year_of_birth=1985),
              ("quiet_tool", "end_call", {"status": "completed"}), TURN_END), connect() as ws:
        start(ws)
        ws.send_bytes(b"\7\0")
        to_the_end(ws)
        ended(env)
    assert call_doc(env)["status"] == "completed" and env.published == [CALL]


def test_escalation_wins_over_the_end_status(env):
    env.db.collection("calls").document(CALL).update({"status": "in_progress"})
    ctx = CallContext(CALL, {"id": "lab1"}, {"id": "p1"}, {"id": "r1"}, escalated=True, end_status="completed")
    call_agent.finish(ctx, "agent_ended", Recorder(lambda: False), [], {}, 3)
    assert call_doc(env)["status"] == "escalated" and env.published == [CALL]


def test_transcript_is_saved_even_when_the_audio_upload_fails(env, monkeypatch):
    def put(path, body, kind):
        if path.endswith(".wav"):
            raise RuntimeError("bucket down")
        env.bucket[path] = (body, kind)

    monkeypatch.setattr(call_agent.deps, "put", put)
    with live(*GREETING, hear(), said("patient", "haan ji"), tool("record_consent", given=True), said("agent", "Thank you")), connect() as ws:
        start(ws)
        ws.send_bytes(b"\7\0")
        until(ws, "caption")
        ws.close()
        ended(env)
    assert transcript(env) == [("agent", "Thank you")]
    doc = call_doc(env)
    assert doc["transcriptUri"] == f"gs://test-bucket/calls/{CALL}/transcript.json" and "recordingUri" not in doc
    assert doc["status"] == "failed" and env.published == [CALL]


def test_publish_comes_before_the_slow_metric_inserts(env, monkeypatch):
    monkeypatch.setattr(call_agent.deps, "publish", lambda cid: env.events.append(("publish", cid)))
    with live(*GREETING), connect() as ws:
        start(ws)
        ws.close()
        wait_for(lambda: len(env.events) == 3)
    assert [t for t, _ in env.events] == ["publish", "call_ended", "call_usage"]


def test_a_setup_error_still_ends_the_call_once(env, monkeypatch):
    def broken(*a, **kw):
        raise RuntimeError("no runner")

    monkeypatch.setattr(call_session, "InMemoryRunner", broken)
    with connect() as ws:
        ws.send_json(join())
        _, events, _ = to_the_end(ws)
        ended(env)
    assert events[-1] == {"type": "ended", "reason": "error"}
    assert call_doc(env)["status"] == "failed" and call_doc(env)["endReason"] == "error" and env.published == [CALL]


# ---- what is stored and logged ---------------------------------------------------------------------
def usage_event():
    return Event(author="call_agent", usage_metadata=types.GenerateContentResponseUsageMetadata(
        prompt_token_count=130, candidates_token_count=40,
        prompt_tokens_details=[types.ModalityTokenCount(modality=types.MediaModality.TEXT, token_count=100),
                               types.ModalityTokenCount(modality=types.MediaModality.AUDIO, token_count=30)],
        candidates_tokens_details=[types.ModalityTokenCount(modality=types.MediaModality.AUDIO, token_count=40)]))


def test_latency_usage_and_metrics_are_stored_without_personal_data(env, capsys, caplog):
    with live(*GREETING, usage_event(), hear(), said("patient", "haan ji"), tool("record_consent", given=True), said("patient", "Mera naam " + NAME),
              tool("verify_identity", year_of_birth=1985), said("agent", "Thank you " + NAME), usage_event(),
              tool("end_call", status="completed"), TURN_END), connect() as ws:
        ws.send_json(join())
        for ms in (812.4, 1500, 2400, 90):
            ws.send_json({"type": "latency", "kind": "reply", "ms": ms})
        ws.send_json({"type": "latency", "kind": "greeting", "ms": 900})
        until(ws, "turn_complete")
        ws.send_bytes(b"\7\0")
        to_the_end(ws)
        ended(env)
    doc = call_doc(env)
    assert doc["latencyMs"] == [812, 1500, 2400, 90]  # reply samples
    assert doc["usage"] == {"input_text_tokens": 200, "input_audio_tokens": 60, "output_audio_tokens": 80}
    assert [t for t, _ in env.events] == ["call_ended", "call_usage"]
    (_, ended_), (_, used) = env.events
    assert ended_ == {"lab_id": "lab1", "call_id": CALL, "report_id": "r1", "status": "completed",
                      "duration_s": ended_["duration_s"], "language": "ta",
                      "latency_p50_ms": 812, "latency_p95_ms": 2400}
    assert isinstance(ended_["duration_s"], int)
    assert used == {"lab_id": "lab1", "call_id": CALL, "model": call_agent.MODEL, "input_text_tokens": 200,
                    "input_audio_tokens": 60, "output_text_tokens": None, "output_audio_tokens": 80}
    out = capsys.readouterr().out + caplog.text + json.dumps(env.events)
    assert '"call_ended"' in out
    for secret in (TOKEN, NAME, "Mera naam", "1985"):
        assert secret not in out


def test_no_latency_samples_give_no_percentiles(env):
    with live(*GREETING), connect() as ws:
        start(ws)
        ws.close()
        ended(env)
    assert call_doc(env)["latencyMs"] == [] and call_doc(env)["usage"] == {}
    (_, ended_), (_, used) = env.events
    assert ended_["latency_p50_ms"] is None and ended_["latency_p95_ms"] is None
    assert used["input_audio_tokens"] is None and used["output_text_tokens"] is None


def test_token_never_appears_in_logs_or_close_reasons(env, capsys, caplog):
    reasons = [close_code(join(token="wrong"))[1], close_code(join(call_id="call_nope"))[1]]
    with live(*GREETING), connect() as ws:
        start(ws)
        ws.close()
        ended(env)
    reasons.append(close_code(join())[1])
    assert reasons == ["", "", ""]
    out = capsys.readouterr().out + caplog.text
    assert TOKEN not in out and "wrong" not in out and "call_started" in out and "join_refused" in out


# ---- booking update calls ----------------------------------------------------------------------------
def test_booking_call_uses_the_booking_prompt_and_tools(env):
    seed_booking_call(env.db)
    seen = {}
    with live(*GREETING, seen=seen), connect() as ws:
        start(ws)
        ws.close()
        ended(env)
    agent = seen["agent"]
    assert [t.name for t in agent.tools] == [
        "record_consent", "verify_identity", "get_booking", "booking_answer", "escalate_to_human",
        "set_preferred_language", "end_call"]
    prompt = agent.instruction(None)  # a provider: ADK would fill {service}, {day} and {time} from session state
    assert "{service}" in prompt and "{day}" in prompt and "{time}" in prompt
    assert prompt == build_booking_prompt(SimpleNamespace(lab=data.LAB, language="ta"))


def test_booking_call_told(env):
    seed_booking_call(env.db)
    report = report_doc(env)
    with live(*GREETING, hear(), said("patient", "haan ji"), tool("record_consent", given=True),
              tool("verify_identity", year_of_birth=1985), tool("get_booking"), said("patient", "haan theek hai"),
              tool("booking_answer", works=True), tool("end_call", status="completed"), TURN_END), connect() as ws:
        start(ws)
        ws.send_bytes(b"\7\0")
        to_the_end(ws)
        ended(env)
    assert call_doc(env)["status"] == "completed" and env.published == [CALL]
    u = booking_update(env)
    assert (u["status"], u["slotId"], u["by"], u["callId"]) == ("told", "s1", "call", CALL)
    assert report_doc(env) == report  # a booking call never changes its report


def test_booking_call_ended_early_is_not_told(env):
    seed_booking_call(env.db)
    report = report_doc(env)
    with live(*GREETING, hear(), said("patient", "nahin"), tool("record_consent", given=False), TURN_END), \
            connect() as ws:
        start(ws)
        ws.send_bytes(b"\7\0")
        to_the_end(ws)
        ended(env)
    assert call_doc(env)["status"] == "escalated" and env.published == [CALL]
    assert booking_update(env)["status"] == "not_told" and booking_update(env)["by"] == "call"
    assert report_doc(env) == report


def test_booking_call_hung_up_is_not_told(env):
    seed_booking_call(env.db)
    report = report_doc(env)
    with live(*GREETING, hear(), said("patient", "haan ji"), tool("record_consent", given=True),
              tool("verify_identity", year_of_birth=1985)), connect() as ws:
        start(ws)
        ws.send_bytes(b"\7\0")
        until(ws, "tool_result", "verify_identity")
        ws.close()
        ended(env)
    assert call_doc(env)["status"] == "failed" and env.published == [CALL]
    assert booking_update(env)["status"] == "not_told"
    assert report_doc(env) == report


def test_booking_call_events(env):
    seed_booking_call(env.db)
    with live(*GREETING), connect() as ws:
        start(ws)
        ws.close()
        ended(env)
    wait_for(lambda: len(env.events) == 2)
    (t1, ended_), (t2, used) = env.events
    assert (t1, t2) == ("booking_call_ended", "booking_call_usage")
    assert ended_ == {"lab_id": "lab1", "call_id": CALL, "report_id": "r1", "status": "failed",
                      "duration_s": ended_["duration_s"], "language": "ta", "latency_p50_ms": None,
                      "latency_p95_ms": None}
    assert used == {"lab_id": "lab1", "call_id": CALL, "model": call_agent.MODEL,
                    **{f"{k}_tokens": None for k in call_agent.TOKEN_KINDS}}


def test_cancelled_booking_call_link_is_refused(env):
    seed_booking_call(env.db, status="cancelled")
    assert close_code(join()) == (4409, "")  # as for a used link
    assert call_doc(env)["status"] == "cancelled" and booking_update(env)["status"] == "scheduled"


def test_booking_call_without_its_action_starts_no_call(env):
    seed_booking_call(env.db)
    for action_id in (firestore.DELETE_FIELD, ""):
        env.db.collection("calls").document(CALL).update({"actionId": action_id})
        assert close_code(join()) == (1011, "")
        assert call_doc(env)["status"] == "ringing"
