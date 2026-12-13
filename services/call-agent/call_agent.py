"""Call Agent: the patient's one-time link joins a ringing call, which runs once and is reported once."""
import asyncio
import functools
import hmac
import json
import math
import os
import re
import time
from collections.abc import AsyncIterator
from contextlib import suppress
from datetime import datetime, timezone
from types import SimpleNamespace

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from google.adk.agents import Agent
from google.adk.events.event import Event
from google.cloud import firestore
from google.genai import types

from call_session import CLOSE_TIMEOUT_S, VAD, run_call
from call_tools import CallContext, make_booking_tools, make_call_tools
from channel import ChannelClosed
from medsense.actions import end_update
from medsense.enums import LANGUAGES, CallStatus, ReportStatus
from medsense.events import log_event
from medsense.store import _NEXT
from prompt import build_booking_prompt, build_prompt
from recorder import Recorder

# No /docs or /openapi.json: the service is public. "/healthz" is reserved by Cloud Run's frontend, so use /health.
app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

MODEL = os.environ.get("LIVE_MODEL", "gemini-3.8-live")
JOIN_TIMEOUT_S = 5
MAX_FRAME_BYTES = 1280  # 40 ms of 16 kHz mono PCM16
MAX_LATENCY_MESSAGES = 200  # per call
LATENCY_KINDS = {"greeting", "reply", "barge_in"}
CALL_ID = re.compile(r"[A-Za-z0-9_-]{1,128}")  # a document id, never a path
# Close codes the call page explains. Unknown call and wrong token share one, so a guess learns nothing.
REFUSED, USED, EXPIRED, BROKEN = 4403, 4409, 4410, 1011
MODALITIES = {types.MediaModality.TEXT: "text", types.MediaModality.AUDIO: "audio"}
TOKEN_KINDS = ("input_text", "input_audio", "output_text", "output_audio")


# ---- real integrations; tests replace the attributes of `deps` ----
@functools.cache
def _db():
    return firestore.Client(project=os.environ["PROJECT_ID"])


def _put(path, body, content_type):
    from google.cloud import storage
    storage.Client(project=os.environ["PROJECT_ID"]).bucket(os.environ["BUCKET"]).blob(path).upload_from_string(
        body, content_type=content_type)


def _publish(call_id):
    from google.cloud import pubsub_v1
    p = pubsub_v1.PublisherClient()
    p.publish(p.topic_path(os.environ["PROJECT_ID"], os.environ["TOPIC"]),
              json.dumps({"callId": call_id}).encode()).result(timeout=10)


deps = SimpleNamespace(db=_db, put=_put, publish=_publish)


def log(message: str, **fields) -> None:
    # Cloud Run turns a JSON line on stdout into one structured log entry. Ids and counts only: never a token,
    # a name, a value or anything said in the call.
    print(json.dumps({"severity": "INFO", "message": message, **fields}), flush=True)


def latency_sample(text: str) -> tuple[str, int] | None:
    with suppress(ValueError, KeyError, TypeError, RecursionError):
        m = json.loads(text)
        kind, ms = m["kind"], m["ms"]
        if m["type"] == "latency" and kind in LATENCY_KINDS and type(ms) in (int, float) and 0 <= ms <= 60_000:
            return kind, round(ms)


class BrowserChannel:
    """CallChannel over the call page's WebSocket: binary frames are audio, text frames are JSON events."""

    def __init__(self, ws: WebSocket, call_id: str):
        self.ws, self.call_id, self.latency_messages, self.latency = ws, call_id, 0, []

    async def incoming(self) -> AsyncIterator[bytes]:
        while (m := await self.ws.receive())["type"] != "websocket.disconnect":
            if text := m.get("text"):
                self.latency_messages += 1
                if self.latency_messages <= MAX_LATENCY_MESSAGES and (sample := latency_sample(text)):
                    log("latency", callId=self.call_id, model=MODEL, kind=sample[0], ms=sample[1])
                    self.latency.append(sample)
            elif (pcm := m.get("bytes")) and len(pcm) <= MAX_FRAME_BYTES and len(pcm) % 2 == 0:
                yield pcm

    async def _send(self, send, data) -> None:
        try:
            await send(data)
        except (WebSocketDisconnect, RuntimeError) as e:  # Starlette raises RuntimeError once the socket is closed
            raise ChannelClosed from e

    async def send_audio(self, pcm24k: bytes) -> None:
        await self._send(self.ws.send_bytes, pcm24k)

    async def clear_audio(self) -> None:
        await self.send_event({"type": "clear"})

    async def send_event(self, event: dict) -> None:
        await self._send(self.ws.send_json, event)

    async def close(self, reason: str) -> None:
        with suppress(ChannelClosed):
            await self.send_event({"type": "ended", "reason": reason})
            await self._send(self.ws.close, 1000)


# ---- join -------------------------------------------------------------------------------------------
@firestore.transactional
def _answer(txn, ref) -> bool:
    """ringing -> in_progress, once: a second join with the same link finds the call already in progress."""
    snap = ref.get(transaction=txn)
    if not snap.exists or snap.to_dict().get("status") != CallStatus.ringing:
        return False
    ts = firestore.SERVER_TIMESTAMP
    txn.update(ref, {"status": CallStatus.in_progress.value, "startedAt": ts, "updatedAt": ts})
    return True


def _doc(db, collection, id):
    return {**db.collection(collection).document(id).get().to_dict(), "id": id}  # a missing record raises


def admit(db, call_id: str, token: str) -> tuple[CallContext, Agent] | int:
    """Checks the one-time link and starts the call. Returns its context and agent, or the close code.
    Everything that can fail on bad records runs before the call moves, so such a call stays ringing."""
    ref = db.collection("calls").document(call_id)
    want = ref.collection("private").document("link").get().to_dict() or {}
    if not isinstance(want.get("token"), str) or not hmac.compare_digest(token.encode(), want["token"].encode()):
        return REFUSED
    expires = want.get("expiresAt")
    if not isinstance(expires, datetime) or expires <= datetime.now(timezone.utc):
        return EXPIRED
    call = ref.get().to_dict() or {}
    if call.get("status") != CallStatus.ringing:  # early, so a used or cancelled link never loads the patient
        return USED
    booking = call.get("purpose") == "booking"
    if booking and not (isinstance(call.get("actionId"), str) and call["actionId"]):
        raise ValueError("booking call without its action")
    patient = _doc(db, "patients", call["patientId"])
    lang = patient.get("preferredLanguage")
    ctx = CallContext(call_id, _doc(db, "labs", call["labId"]), patient, _doc(db, "reports", call["reportId"]),
                      language=lang if lang in LANGUAGES else "en-hi", model=MODEL,
                      purpose="booking" if booking else "report", action_id=call["actionId"] if booking else None)
    # Each raises unless the call, report, patient and lab (and a booking's action) belong together.
    tools = (make_booking_tools if booking else make_call_tools)(ctx, db)
    prompt = (build_booking_prompt if booking else build_prompt)(ctx)
    # A provider, not a string: ADK would read braces (a lab name's, the booking prompt's {day}) as state placeholders.
    agent = Agent(name="call_agent", model=MODEL, instruction=lambda _: prompt, tools=tools)
    return (ctx, agent) if _answer(db.transaction(), ref) else USED


async def join(ws: WebSocket):
    """Reads the first message. Returns (context, agent), or the close code."""
    try:
        m = json.loads(await asyncio.wait_for(ws.receive_text(), JOIN_TIMEOUT_S))
        call_id, token = m["callId"], m["token"]
        valid = m["type"] == "join" and isinstance(token, str) and token and isinstance(call_id, str)
    except Exception:  # anything late, malformed or gone is a refusal
        return REFUSED
    if not valid or not CALL_ID.fullmatch(call_id):
        return REFUSED
    try:
        started = await asyncio.to_thread(admit, deps.db(), call_id, token)
    except Exception as e:  # records missing or not matching: the call stays ringing for the ring timeout
        log("join_failed", callId=call_id, error=type(e).__name__)
        return BROKEN
    if isinstance(started, int):
        log("join_refused", callId=call_id, code=started)
    return started


# ---- the end ----------------------------------------------------------------------------------------
def _percentile(values, p):  # nearest rank
    return sorted(values)[math.ceil(p / 100 * len(values)) - 1] if values else None


def add_usage(usage: dict, event: Event) -> None:
    """Token counts by direction and modality.
    shortcut: adds up every usage message, taking each as one response's own count; check it against billing after
    the first real calls."""
    u = event.usage_metadata
    for side, details in (("input", u and u.prompt_tokens_details), ("output", u and u.candidates_tokens_details)):
        for d in details or []:
            if (kind := MODALITIES.get(d.modality)) and d.token_count:
                key = f"{side}_{kind}_tokens"
                usage[key] = usage.get(key, 0) + d.token_count


@firestore.transactional
def _end(txn, ref, report_ref, status: CallStatus, fields: dict, act_ref=None, answered=True) -> bool:
    """in_progress -> status with the end fields, and the report -> called, in one write. A booking call (act_ref,
    its action) never touches its report, and ends an unanswered update as not_told. False, writing nothing,
    when someone else (the sweep) has already ended the call: they publish it."""
    snap = ref.get(transaction=txn)
    if not snap.exists or snap.to_dict().get("status") != CallStatus.in_progress:
        return False
    if status not in _NEXT[CallStatus.in_progress]:
        raise ValueError(f"in_progress -> {status} is not allowed")
    if act_ref and not answered:  # it reads the action: a transaction's reads must come before its writes
        end_update(txn, act_ref, ref.id, "not_told")
    txn.update(ref, {"status": status.value, "updatedAt": firestore.SERVER_TIMESTAMP, **fields})
    if not act_ref:
        txn.update(report_ref, {"status": ReportStatus.called.value, "updatedAt": firestore.SERVER_TIMESTAMP})
    return True


def finish(ctx: CallContext, reason: str, rec: Recorder, latency: list, usage: dict, seconds: int):
    """Saves what consent allows, writes the end, then publishes call.ended once. Blocking: run it on a thread."""
    db = deps.db()
    ref = db.collection("calls").document(ctx.call_id)
    # From the context, never from the event stream. An escalation always wins.
    status = CallStatus.escalated if ctx.escalated else CallStatus(ctx.end_status or CallStatus.failed)
    replies = [ms for kind, ms in latency if kind == "reply"]  # greeting and barge-in samples stay in the logs
    # endedPublished false with the status: if this instance dies before the publish, the sweep publishes it.
    fields = {"endedAt": firestore.SERVER_TIMESTAMP, "endedBy": "call-agent", "endReason": reason,
              "consentGiven": ctx.consent is True, "identityVerified": ctx.verified, "latencyMs": replies,
              "usage": usage, "endedPublished": False}
    folder = f"calls/{ctx.call_id}/"
    try:
        for name, (body, kind) in rec.files().items():  # transcript.json first: the after-call agent needs it most
            deps.put(folder + name, body, kind)
            if name == "transcript.json":
                fields["transcriptUri"] = f"gs://{os.environ['BUCKET']}/{folder}{name}"
        if "transcriptUri" in fields:
            fields["recordingUri"] = f"gs://{os.environ['BUCKET']}/{folder}"  # patient.wav and agent.wav
    except Exception as e:
        log("recording_not_saved", callId=ctx.call_id, error=type(e).__name__)
    booking = ctx.purpose == "booking"
    act_ref = db.collection("actions").document(ctx.action_id) if booking else None
    if not _end(db.transaction(), ref, db.collection("reports").document(ctx.report["id"]), status, fields,
                act_ref, ctx.answered):
        log("call_already_ended", callId=ctx.call_id)
        return
    try:  # before the slow metric inserts, so the sweep has the shortest window to publish it too
        deps.publish(ctx.call_id)
    except Exception as e:  # endedPublished stays False for the sweep
        log("publish_failed", callId=ctx.call_id, error=type(e).__name__)
    else:
        ref.update({"endedPublished": True})
        log("call_reported", callId=ctx.call_id, status=status.value)
    lab, report = ctx.lab["id"], ctx.report["id"]
    names = ("booking_call_ended", "booking_call_usage") if booking else ("call_ended", "call_usage")
    log_event(names[0], lab_id=lab, call_id=ctx.call_id, report_id=report, status=status.value,
              duration_s=seconds, language=ctx.language, latency_p50_ms=_percentile(replies, 50),
              latency_p95_ms=_percentile(replies, 95))
    log_event(names[1], lab_id=lab, call_id=ctx.call_id, model=MODEL,
              **{f"{k}_tokens": usage.get(f"{k}_tokens") for k in TOKEN_KINDS})


# ---- the WebSocket ------------------------------------------------------------------------------------
@app.websocket("/ws")
async def call(ws: WebSocket):
    origin = ws.headers.get("origin")
    if not origin or origin not in os.environ.get("ALLOWED_ORIGINS", "").split(","):
        await ws.close(4403)  # before accept, so the handshake itself fails
        return
    await ws.accept()
    started = await join(ws)
    if isinstance(started, int):
        with suppress(WebSocketDisconnect, RuntimeError):
            await ws.close(started)
        return
    ctx, agent = started
    rec, usage = Recorder(lambda: ctx.consent is True), {}

    def on_event(event: Event) -> None:
        ctx.hear(event)
        rec.event(event)
        add_usage(usage, event)

    channel, t0 = BrowserChannel(ws, ctx.call_id), time.monotonic()
    log("call_started", callId=ctx.call_id, model=MODEL, vad=VAD)
    try:
        reason = await run_call(channel, agent, on_event, rec.caller_audio, lambda: ctx.must_end)
    except Exception as e:  # setup failed (runner, session): the call is in progress, so it still ends, once
        log("call_failed", callId=ctx.call_id, error=type(e).__name__)
        reason = "error"
        with suppress(TimeoutError):
            await asyncio.wait_for(channel.close(reason), CLOSE_TIMEOUT_S)
    seconds = round(time.monotonic() - t0)
    try:
        await asyncio.to_thread(finish, ctx, reason, rec, channel.latency, usage, seconds)
    except Exception as e:  # the call stays in progress, so the sweep fails and publishes it
        log("finish_failed", callId=ctx.call_id, error=type(e).__name__)
    log("call_ended", callId=ctx.call_id, reason=reason, seconds=seconds)


@app.get("/health")
def health():
    return {"ok": True}
