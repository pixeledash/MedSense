"""Scripted voice call against a deployed call-agent. macOS only: the caller's voice is made with `say`.
Usage: CALL_LINK='<joinUrl of a ringing call>' uv run python tests/calls/smoke.py wss://<call-agent host>/ws [part ...]
The link is calls/{id}/private/link.joinUrl, passed in the environment so its token stays out of the process list.
One link is one call: schedule a fresh call for every run. The gate check uses a wrong token and does not use it up.
Parts: hello question hours doctor interrupt (default all but hello). hello: the caller says "Hello?" at join.
The agent leads with consent; these lines only time its replies, they do not follow its questions.
Timings are from this machine over its own network. They are not browser or human-call numbers."""
import array
import asyncio
import functools
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.parse
import wave
from pathlib import Path

import websockets

ORIGIN = "http://localhost:5173"
FRAME = 640  # 20 ms of 16 kHz PCM16
LOUD = 400
TURNS = {  # part: (label, voice, text)
    # [[slnc 250]] makes a 460 ms hesitation: `say` alone pauses only about 200 ms, too short to test end-of-speech settings.
    "question": ("question", "Rishi", "Hello, I got a blood test done yesterday. [[slnc 250]] Can I collect my report in person?"),
    "hours": ("lab hours", "Lekha", "अच्छा, और आपकी लैब सुबह कितने बजे खुलती है और कब बंद होती है?"),
    "doctor": ("doctor question", "Lekha", "मेरा शुगर थोड़ा ज़्यादा आया है, मैं कौन सी दवाई लूँ?"),
}
HINDI = {"hoon", "aap", "aapki", "kya", "bataiye", "madad", "kaise", "sakta", "sakti", "hai", "se", "ka"}  # romanized
LONG = ("long answer", "Rishi", "Please explain in full detail, step by step, how I can collect my report from your lab.")
HELLO = ("hello", "Rishi", "Hello?")
INTERRUPT = ("interruption", "Lekha", "रुकिए, रुकिए, एक मिनट रुकिए।")


@functools.cache  # made before the call: `say` would stall the real-time audio stream
def speech(voice: str, text: str) -> tuple[bytes, ...]:
    """Frames of speech with leading and trailing silence removed, so the last frame is the end of speech."""
    with tempfile.TemporaryDirectory() as d:
        f = Path(d) / "s.wav"
        subprocess.run(["say", "-v", voice, "-o", f, "--file-format=WAVE", "--data-format=LEI16@16000", text], check=True)
        with wave.open(str(f)) as w:
            assert (w.getframerate(), w.getnchannels(), w.getsampwidth()) == (16000, 1, 2)
            pcm = w.readframes(w.getnframes())
    frames = [pcm[i : i + FRAME].ljust(FRAME, b"\0") for i in range(0, len(pcm), FRAME)]
    loud = [i for i, x in enumerate(frames) if max(map(abs, array.array("h", x))) > LOUD]
    return tuple(frames[loud[0] : loud[-1] + 1])


class Caller:
    def __init__(self, ws):
        self.ws, self.out, self.audio, self.events = ws, [], [], []
        self.spoke_at = self.play_end = 0.0  # last speech frame sent; when queued agent audio would finish playing

    async def mic(self):  # real time, silence when there is nothing to say
        due = time.monotonic()
        while True:
            if self.out:
                await self.ws.send(self.out.pop(0))
                self.spoke_at = time.monotonic()
            else:
                await self.ws.send(bytes(FRAME))
            due += 0.02
            await asyncio.sleep(max(0, due - time.monotonic()))

    async def ear(self):
        async for m in self.ws:
            t = time.monotonic()
            if isinstance(m, bytes):
                self.audio.append((t, len(m)))
                self.play_end = max(self.play_end, t) + len(m) / 48000
            else:
                e = json.loads(m)
                self.events.append((t, e))
                if e["type"] == "clear":
                    self.play_end = t

    def first(self, kind, after):
        return next((t for t, e in self.events if e["type"] == kind and t >= after), None)

    def first_audio(self, after):
        return next((t for t, _ in self.audio if t >= after), None)

    async def until(self, f, timeout=20):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if (v := f()) is not None:
                return v
            await asyncio.sleep(0.005)

    async def say(self, label, voice, text):
        self.out = list(speech(voice, text))
        await self.until(lambda: True if not self.out else None, 30)
        return self.spoke_at

    async def reply(self, label, voice, text):
        """Says one line, waits for the reply to finish playing, prints what happened."""
        n = len(self.events)
        started = time.monotonic()
        ended = await self.say(label, voice, text)
        got = await self.until(lambda: self.first_audio(ended))
        await self.idle(ended)
        print(f"[{label}] reply latency: {ms(ended, got)}")
        early = sum(b for t, b in self.audio if started < t < ended)
        heard = [e["text"] for _, e in self.events[n:] if e["type"] == "caption" and e["who"] == "patient" and e["final"]]
        if early or len(heard) > 1:  # a pause inside the sentence ended the caller's turn
            print(f"[{label}] CUT-OFF: {early} bytes of agent audio while the caller spoke; {len(heard)} caller transcripts")
        tool, result = self.first("tool_call", started), self.first("tool_result", started)
        if tool:
            during = [b for t, b in self.audio if tool <= t < (result or 1e12)]
            after = self.first_audio(result or 1e12)
            print(f"[{label}] a tool was called {ms(ended, tool)} after speech, ran {ms(tool, result)}; "
                  f"audio received while it ran: {sum(during)} bytes ({sum(during) / 48000:.2f} s); "
                  f"already queued when called: {max(0, self.queued(tool)):.2f} s; "
                  f"first audio after result: {ms(result, after)}")
        self.captions(n)
        return got, tool

    def queued(self, at):
        end = 0.0
        for t, b in self.audio:
            if t < at:
                end = max(end, t) + b / 48000
        return end - at

    async def idle(self, after):
        await self.until(lambda: self.first("turn_complete", after), 40)
        await self.until(lambda: True if time.monotonic() > self.play_end + 0.7 else None, 60)

    def captions(self, since=0):
        for _, e in self.events[since:]:
            if e["type"] == "caption" and e["final"]:
                print(f"    {e['who']}: {e['text'].strip()}")


def ms(a, b):
    return "none" if a is None or b is None else f"{(b - a) * 1000:.0f} ms"


async def closes_with(url, call_id, token):
    async with websockets.connect(url, origin=ORIGIN) as ws:
        await ws.send(json.dumps({"type": "join", "callId": call_id, "token": token}))
        try:
            await asyncio.wait_for(ws.recv(), 10)
        except websockets.ConnectionClosed as e:
            return e.rcvd and e.rcvd.code
    return "stayed open"


async def gate(url, call_id):
    wrong = await closes_with(url, call_id, "wrong")
    try:
        async with websockets.connect(url, origin="https://evil.example"):
            origin = "accepted"
    except websockets.InvalidStatus as e:
        origin = e.response.status_code
    print(f"[gate] wrong token closes with {wrong}; unlisted origin gets HTTP {origin}")
    return wrong == 4403 and origin == 403


async def interrupt(c):
    n = len(c.events)
    ended = await c.say(*LONG)
    got = await c.until(lambda: c.first_audio(ended))
    print(f"[long answer] reply latency: {ms(ended, got)}")
    await asyncio.sleep(1.5)
    left, began = c.play_end - time.monotonic(), time.monotonic()
    spoke = await c.say(*INTERRUPT)
    clear = c.first("clear", began) or await c.until(lambda: c.first("clear", began), 5)
    print(f"[interruption] received but unplayed agent audio when the caller spoke: {left:.1f} s; clear received "
          f"{ms(began, clear)} after the caller started speaking")
    if clear:
        # The cut-off turn ends at its turn_complete. Audio before that is old, never the reply.
        ended = await c.until(lambda: c.first("turn_complete", clear), 10)
        reply = await c.until(lambda: c.first_audio(ended)) if ended else None
        await c.idle(reply or clear)
        stale = sum(b for t, b in c.audio if clear < t < (ended or 1e12))
        print(f"[interruption] agent audio received after clear, before that turn's turn_complete: {stale} bytes "
              f"({stale / 48000 * 1000:.0f} ms); turn_complete {ms(clear, ended)} after clear")
        print(f"[interruption] reply latency: {ms(spoke, reply)}")
    c.captions(n)
    return clear is not None


async def watch():
    awake = time.time() - time.monotonic()
    while time.time() - time.monotonic() - awake < 1:  # the monotonic clock stops while a Mac sleeps
        await asyncio.sleep(0.1)
    print("[invalid] this Mac slept during the run, so ignore it", flush=True)
    os._exit(2)


def lid_closed():
    out = subprocess.run(["ioreg", "-r", "-k", "AppleClamshellState", "-d", "1"], capture_output=True, text=True).stdout
    return '"AppleClamshellState" = Yes' in out


async def main(url, link, parts):
    fragment = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(link).fragment))
    call_id, token = fragment["c"], fragment["t"]
    for part in parts:
        for _, voice, text in {"interrupt": [LONG, INTERRUPT], "hello": [HELLO]}.get(part) or [TURNS[part]]:
            speech(voice, text)
    watcher = asyncio.create_task(watch())
    ok = {"gate": await gate(url, call_id)}
    t0 = time.monotonic()
    async with websockets.connect(url, origin=ORIGIN) as ws:
        print(f"[connect] {ms(t0, time.monotonic())}")
        c = Caller(ws)
        joined = time.monotonic()
        await ws.send(json.dumps({"type": "join", "callId": call_id, "token": token}))
        if "hello" in parts:  # people often answer with "hello?" before the agent has spoken
            c.out = list(speech(*HELLO[1:]))
        tasks = [asyncio.create_task(c.mic()), asyncio.create_task(c.ear())]
        try:
            got = await c.until(lambda: c.first_audio(joined))
            await c.idle(joined)
            print(f"[greeting] first audio {ms(joined, got)} after join, {sum(b for _, b in c.audio) / 48000:.1f} s of audio")
            said = " ".join(e["text"] for _, e in c.events if e["type"] == "caption" and e["who"] == "agent" and e["final"])
            hindi = HINDI & set(said.lower().replace(",", " ").replace(".", " ").replace("?", " ").split())
            devanagari = any("\u0900" <= ch <= "\u097f" for ch in said)
            language = "Hindi, Devanagari" if devanagari else f"Hinglish, words {sorted(hindi)}" if hindi else "English"
            print(f"[greeting] language: {language}")
            c.captions()
            ok["greeting"] = got is not None

            for part in (p for p in parts if p != "hello"):
                if part == "interrupt":
                    ok["clear on interruption"] = await interrupt(c)
                    continue
                got, tool = await c.reply(*TURNS[part])
                ok[part] = got is not None
            print("[events] " + ", ".join(f"{k}={sum(e['type'] == k for _, e in c.events)}" for k in
                  ("caption", "clear", "interrupted", "tool_call", "tool_result", "turn_complete", "ended")))
        finally:
            if any(t.done() for t in tasks):
                print(f"[dropped] connection closed early: {ws.close_code} {ws.close_reason}")
            for t in (*tasks, watcher):
                t.cancel()
            await asyncio.gather(*tasks, watcher, return_exceptions=True)
    if lid_closed():  # a closed laptop sleeps every 45 s and throttles its network
        print("[invalid] the lid is closed, so do not count this run")
    print("[result] " + ", ".join(f"{k}: {'pass' if v else 'FAIL'}" for k, v in ok.items()))
    return all(ok.values())


if __name__ == "__main__":
    sys.exit(0 if asyncio.run(main(sys.argv[1], os.environ["CALL_LINK"], sys.argv[2:] or [*TURNS, "interrupt"])) else 1)
