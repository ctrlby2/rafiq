"""Small chimes: the assistant itself does not talk."""

from __future__ import annotations

import threading
import time

import numpy as np

OUT_RATE = 24_000


class Speaker:
    def __init__(self, device=None):
        self.device, self.buf, self.lock, self.stream = device, bytearray(), threading.Lock(), None
        self.quiet_since = 0.0

    def _cb(self, out, _frames, _t, _status):
        with self.lock:
            n = min(len(out), len(self.buf))
            out[:n] = bytes(self.buf[:n])
            out[n:] = bytes(len(out) - n)
            del self.buf[:n]
            if n:
                self.quiet_since = time.monotonic()

    def play(self, pcm: bytes) -> None:
        with self.lock:
            self.buf += pcm
            self.quiet_since = time.monotonic()
        if self.stream is None:
            import sounddevice as sd

            self.stream = sd.RawOutputStream(samplerate=OUT_RATE, channels=1, dtype="int16", device=self.device, callback=self._cb)
            self.stream.start()

    @property
    def talking(self) -> bool:
        """Also true briefly after the last sample: the room still echoes it."""
        return time.monotonic() - self.quiet_since < 0.3

    def close(self) -> None:
        if self.stream is not None:
            self.stream.close()
            self.stream = None


def tone(freqs: tuple[int, ...], ms: int = 90) -> bytes:
    """A soft chime, made here so no sound file ships."""
    parts = []
    for f in freqs:
        t = np.arange(OUT_RATE * ms // 1000) / OUT_RATE
        parts.append(np.sin(2 * np.pi * f * t) * np.hanning(len(t)) * 5000)
    return np.concatenate(parts).astype(np.int16).tobytes()
