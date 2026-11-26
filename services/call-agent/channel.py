from collections.abc import AsyncIterator
from typing import Protocol


class ChannelClosed(Exception):
    """Raised by the send methods when the caller is gone."""


class CallChannel(Protocol):
    """One caller's audio path. The browser implements it now; a phone adapter can later."""

    call_id: str  # for logs

    def incoming(self) -> AsyncIterator[bytes]: ...  # 16 kHz mono PCM16, 20-40 ms frames; ends when the caller is gone
    async def send_audio(self, pcm24k: bytes) -> None: ...
    async def clear_audio(self) -> None: ...  # barge-in: drop queued playback
    async def send_event(self, event: dict) -> None: ...
    async def close(self, reason: str) -> None: ...
