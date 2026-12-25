"""Hear the wake word and short commands on this computer (Whisper, CPU).

Nothing here leaves the machine: audio is kept in memory, only long enough to
transcribe one utterance.
"""

from __future__ import annotations

import collections
import threading
from typing import Callable

import numpy as np

RATE = 16_000
CHUNK = 480  # 30 ms
START_CHUNKS, END_CHUNKS = 3, 23  # 90 ms of voice opens, ~0.7 s of quiet closes
PRE_CHUNKS = 14  # kept from before the voice, so the first letter is not cut
MAX_CHUNKS = 330  # 10 s: longer talk is not a command


class Segmenter:
    """Splits a microphone stream into utterances by loudness over the room's
    own noise level."""

    def __init__(self, floor: float = 90.0, end: int = END_CHUNKS):
        self.end = end
        self.noise, self.floor = floor, floor
        self.pre: collections.deque[np.ndarray] = collections.deque(maxlen=PRE_CHUNKS)
        self.cur: list[np.ndarray] = []
        self.loud = self.quiet = 0

    def feed(self, chunk: np.ndarray) -> np.ndarray | None:
        level = float(np.sqrt(np.mean(chunk.astype(np.float32) ** 2)))
        voice = level > max(self.floor * 1.6, self.noise * 2.6)
        if not self.cur:
            self.noise += (level - self.noise) * (0.02 if level > self.noise else 0.15)
            self.pre.append(chunk)
            self.loud = self.loud + 1 if voice else 0
            if self.loud >= START_CHUNKS:
                self.cur, self.quiet = list(self.pre), 0
                self.pre.clear()
            return None
        self.cur.append(chunk)
        self.quiet = 0 if voice else self.quiet + 1
        if self.quiet < self.end and len(self.cur) < MAX_CHUNKS:
            return None
        out, cut = np.concatenate(self.cur), len(self.cur) >= MAX_CHUNKS
        self.reset()
        if cut:  # steady sound (music, a fan) is the room, not a command
            self.noise = max(self.noise, float(np.sqrt(np.mean(out.astype(np.float32) ** 2))) / 2)
        return out

    def reset(self) -> None:
        self.cur, self.loud, self.quiet = [], 0, 0
        self.pre.clear()


class Transcriber:
    def __init__(self, model: str = "small", language: str = "ar", hint: str = ""):
        self.model_name, self.language, self.hint = model, language, hint
        self._model = None
        self._lock = threading.Lock()

    def load(self) -> None:
        with self._lock:
            if self._model is None:
                from faster_whisper import WhisperModel

                self._model = WhisperModel(self.model_name, device="cpu", compute_type="int8", cpu_threads=4)

    def has_speech(self, pcm: np.ndarray) -> bool:
        from faster_whisper.vad import VadOptions, get_speech_timestamps

        audio = pcm.astype(np.float32) / 32768
        found = get_speech_timestamps(audio, VadOptions(threshold=0.5, min_speech_duration_ms=200))
        return sum(s["end"] - s["start"] for s in found) >= RATE * 0.25

    def text(self, pcm: np.ndarray, hint: str | None = None) -> str:
        """What was said, or "" for noise and for Whisper's guesses at silence."""
        self.load()
        if not self.has_speech(pcm):
            return ""
        segs, _ = self._model.transcribe(
            pcm.astype(np.float32) / 32768, language=self.language, beam_size=1, temperature=0.0,
            condition_on_previous_text=False, without_timestamps=True, hotwords=(self.hint if hint is None else hint) or None)
        return " ".join(s.text.strip() for s in segs if s.no_speech_prob < 0.7 and s.avg_logprob > -1.3).strip()


class Microphone:
    """16 kHz mono from the chosen microphone, to a callback on its thread."""

    def __init__(self, on_chunk: Callable[[np.ndarray], None], device=None):
        self.on_chunk, self.device, self.stream = on_chunk, device, None

    def start(self) -> None:
        import sounddevice as sd

        def cb(data, _frames, _t, _status):
            self.on_chunk(np.frombuffer(bytes(data), dtype=np.int16))

        self.stream = sd.RawInputStream(samplerate=RATE, channels=1, dtype="int16", blocksize=CHUNK, device=self.device, callback=cb)
        self.stream.start()

    def stop(self) -> None:
        if self.stream is not None:
            self.stream.close()
            self.stream = None
