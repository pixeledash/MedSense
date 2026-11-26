import asyncio
import hmac
import json
import os
import time
import uuid
from collections.abc import AsyncIterator
from contextlib import suppress

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from google.adk.agents import Agent
from google.adk.tools.function_tool import FunctionTool
from google.genai import types

from call_session import run_call
from channel import ChannelClosed

# No /docs or /openapi.json: the service is public. "/healthz" is reserved by Cloud Run's frontend, so use /health.
app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

MODEL = os.environ.get("LIVE_MODEL", "gemini-3.8-live")
JOIN_TIMEOUT_S = 5
MAX_FRAME_BYTES = 1280  # 40 ms of 16 kHz mono PCM16
MAX_LATENCY_MESSAGES = 200  # per call
LATENCY_KINDS = {"greeting", "reply", "barge_in"}
INSTRUCTION = """You are an AI voice assistant from MedSense Demo Lab. You are not a doctor.
Speak Hinglish: mirror how much Hindi and English the caller mixes. Use short, everyday sentences and
ask one question at a time.
1. Say you are an AI assistant from MedSense Demo Lab and ask how you can help.
2. Answer the caller. Call lab_hours when they ask about timings and use only what it returns.
Give no medical information: for any medical question, say their doctor will explain it."""


async def lab_hours() -> dict:
    """Returns the lab's opening hours."""
    await asyncio.sleep(1.5)  # long enough to hear whether the model waits for the result
    return {"status": "ok", "hours": "Monday to Saturday, 7 am to 8 pm. Closed on Sunday."}


hours_tool = FunctionTool(lab_hours)
hours_tool.behavior = types.Behavior.BLOCKING
agent = Agent(name="call_agent", model=MODEL, instruction=INSTRUCTION, tools=[hours_tool])


def log(message: str, **fields) -> None:
    # Cloud Run turns a JSON line on stdout into one structured log entry.
    print(json.dumps({"severity": "INFO", "message": message, **fields}), flush=True)


def log_latency(call_id: str, text: str) -> None:
    with suppress(ValueError, KeyError, TypeError, RecursionError):
        m = json.loads(text)
        kind, ms = m["kind"], m["ms"]
        if m["type"] == "latency" and kind in LATENCY_KINDS and type(ms) in (int, float) and 0 <= ms <= 60_000:
            log("latency", callId=call_id, model=MODEL, kind=kind, ms=round(ms))


class BrowserChannel:
    """CallChannel over the call page's WebSocket: binary frames are audio, text frames are JSON events."""

    def __init__(self, ws: WebSocket, call_id: str):
        self.ws, self.call_id, self.latency_messages = ws, call_id, 0

    async def incoming(self) -> AsyncIterator[bytes]:
        while (m := await self.ws.receive())["type"] != "websocket.disconnect":
            if text := m.get("text"):
                self.latency_messages += 1
                if self.latency_messages <= MAX_LATENCY_MESSAGES:
                    log_latency(self.call_id, text)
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


async def joined(ws: WebSocket) -> bool:
    key = os.environ.get("SPIKE_KEY", "")
    try:
        m = json.loads(await asyncio.wait_for(ws.receive_text(), JOIN_TIMEOUT_S))
        return m["type"] == "join" and key != "" and hmac.compare_digest(m["key"].encode(), key.encode())
    except Exception:  # anything late, malformed or gone is a refusal
        return False


@app.websocket("/ws")
async def call(ws: WebSocket):
    origin = ws.headers.get("origin")
    if not origin or origin not in os.environ.get("ALLOWED_ORIGINS", "").split(","):
        await ws.close(4403)  # before accept, so the handshake itself fails
        return
    await ws.accept()
    if not await joined(ws):
        with suppress(WebSocketDisconnect, RuntimeError):
            await ws.close(4403)
        return
    call_id, start = uuid.uuid4().hex, time.monotonic()
    log("call_started", callId=call_id, model=MODEL)
    reason = await run_call(BrowserChannel(ws, call_id), agent, lambda event: None)
    log("call_ended", callId=call_id, reason=reason, seconds=round(time.monotonic() - start))


@app.get("/health")
def health():
    return {"ok": True}
