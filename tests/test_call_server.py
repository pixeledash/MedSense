"""Runs the exact start command from the Dockerfile. No message sent here is a valid join, so no database or model
is reached."""
import os
import re
import socket
import subprocess
import time
from pathlib import Path

import pytest
import websockets

ROOT = Path(__file__).parent.parent
ORIGIN = "http://localhost:5173"


@pytest.fixture(scope="module")
def url():
    cmd = re.search(r"^CMD (.+)$", (ROOT / "Dockerfile").read_text(), re.M)[1].replace("0.0.0.0", "127.0.0.1")
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    env = os.environ | {
        "SERVICE": "call-agent", "PORT": str(port), "ALLOWED_ORIGINS": ORIGIN,
        "PYTHONPATH": "shared:services/call-agent", "GOOGLE_APPLICATION_CREDENTIALS": "/nonexistent",
    }
    server = subprocess.Popen(["sh", "-c", cmd], cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(300):
        with socket.socket() as s:
            if s.connect_ex(("127.0.0.1", port)) == 0:
                break
        time.sleep(0.1)
    yield f"ws://127.0.0.1:{port}/ws"
    server.terminate()
    server.wait()


@pytest.mark.parametrize("name,value", [("VAD_SILENCE_MS", v) for v in ("abc", "500ms", "0", "-5")] + [
    ("VAD_PREFIX_MS", "0"), ("VAD_START", "medium"), ("VAD_END", "LOW")])
def test_bad_vad_setting_stops_the_server_at_boot(name, value):  # not a green /health with every call failing
    cmd = re.search(r"^CMD (.+)$", (ROOT / "Dockerfile").read_text(), re.M)[1].replace("0.0.0.0", "127.0.0.1")
    env = os.environ | {"SERVICE": "call-agent", "PORT": "0", "PYTHONPATH": "shared:services/call-agent",
                        "GOOGLE_APPLICATION_CREDENTIALS": "/nonexistent", name: value}
    r = subprocess.run(["sh", "-c", cmd], cwd=ROOT, env=env, capture_output=True, text=True, timeout=30)
    assert r.returncode != 0 and name in r.stderr


async def first_message(url, message):
    """Sends one first message. Returns the close code and whether compression was agreed."""
    async with websockets.connect(url, origin=ORIGIN) as ws:
        await ws.send(message)
        with pytest.raises(websockets.ConnectionClosed) as e:
            await ws.recv()
        return e.value.rcvd.code, ws.response.headers.get("Sec-WebSocket-Extensions")


@pytest.mark.asyncio
@pytest.mark.parametrize("message", ["[" * 4097, ["[" * 3000, "[" * 3000], bytes(4097)], ids=["text", "fragments", "bytes"])
async def test_oversized_first_message_is_refused_before_parsing(url, message):
    code, _ = await first_message(url, message)
    assert code == 1009  # the protocol layer closed it. A message the app parsed closes with 4403.


@pytest.mark.asyncio
async def test_legal_size_message_reaches_the_gate(url):
    assert (await first_message(url, "[" * 4096))[0] == 4403


@pytest.mark.asyncio
async def test_compression_is_not_agreed(url):  # the client offers it; 16 KB on the wire could unpack to megabytes
    assert (await first_message(url, "x"))[1] is None
