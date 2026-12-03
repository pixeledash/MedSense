"""Keeps a call's audio and transcript, and only from the moment the patient agreed to a recorded call.
ADK's own audio saving would start before consent, so it stays off (RunConfig.save_live_blob)."""
import io
import json
import wave
from collections.abc import Callable
from datetime import datetime, timezone

from google.adk.events.event import Event


class Recorder:
    # shortcut: the whole call is held in memory (about 40 MB at the 8 minute limit); stream to the bucket if calls
    # get longer or an instance serves many at once.
    def __init__(self, consented: Callable[[], bool]):
        self.consented = consented  # asked at every frame and line, so nothing from before consent is ever held
        self.patient, self.agent, self.turns = bytearray(), bytearray(), []

    def caller_audio(self, pcm16k: bytes) -> None:
        if self.consented():
            self.patient += pcm16k

    def event(self, event: Event) -> None:
        if not self.consented():
            return
        if not event.interrupted:  # the same rule as forwarding: audio in an interrupted event was never sent
            for part in (event.content and event.content.parts) or []:
                if part.inline_data and part.inline_data.data:
                    self.agent += part.inline_data.data
        # ADK may deliver the patient's transcription after the tool call it led to, so the patient's own consent
        # sentence (that turn) may be kept.
        for role, t in (("patient", event.input_transcription), ("agent", event.output_transcription)):
            if t and t.finished and t.text and t.text.strip():
                self.turns.append({"role": role, "text": t.text.strip(), "ts": datetime.now(timezone.utc).isoformat()})

    def files(self) -> dict[str, tuple[bytes, str]]:
        """name -> (bytes, content type). Nothing at all unless the patient agreed."""
        if not self.consented():
            return {}
        # shortcut: two separate tracks, mix them if playback in the portal needs one file. The patient track runs in
        # real time; the agent track is its speech back to back, so the two are not aligned.
        return {"transcript.json": (json.dumps(self.turns, ensure_ascii=False).encode(), "application/json"),
                "patient.wav": (_wav(self.patient, 16000), "audio/wav"),
                "agent.wav": (_wav(self.agent, 24000), "audio/wav")}


def _wav(pcm: bytes, rate: int) -> bytes:
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm)
    return out.getvalue()
