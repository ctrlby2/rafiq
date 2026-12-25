"""One open session that keeps seeing the screen while the user talks to it.

A picture goes out every second when something changed, so when a request comes
the model has already seen the screen and answers in about half a second. The
session gets no sound and is told never to act by itself: a turn starts only
when a finished request is sent here.
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import ssl
import time
from typing import Awaitable, Callable

from freefall.redact import redact

log = logging.getLogger("rafiq.eyes")


def _upper(t):
    """The live service wants the type names of a schema in capitals."""
    if isinstance(t, dict):
        return {k: v.upper() if k == "type" and isinstance(v, str) else _upper(v) for k, v in t.items()}
    return [_upper(x) for x in t] if isinstance(t, list) else t


class Eyes:
    def __init__(self, key: str, models: list[str], system: str, tools: list[dict], picture: Callable[[], Awaitable[tuple[bytes, float]]] | None, *,
                 base_url: str | None = None):
        """picture() gives a JPEG and how much of it changed since the last one."""
        self.key, self.models, self.system, self.tools, self.picture, self.base_url = key, models, system, tools, picture, base_url
        self.ws = None
        self.msgs: asyncio.Queue[dict] = asyncio.Queue()
        self.busy = False  # a request is open: the stream leaves the pictures to it
        self.idle = asyncio.Event()  # the model is not saying anything
        self.idle.set()
        self.waiting = asyncio.Lock()
        self.jobs: list[asyncio.Task] = []
        self.tokens = 0
        self.sent = 0.0

    @property
    def ready(self) -> bool:
        return self.ws is not None

    async def open(self) -> bool:
        import certifi
        from freefall.config import ws_proxy
        from freefall.providers.gemini_live import DEFAULT_BASE_URL, build_ws_url
        from websockets.asyncio.client import connect

        url = build_ws_url(self.base_url or DEFAULT_BASE_URL)
        tls = ssl.create_default_context(cafile=certifi.where()) if url.startswith("wss") else None
        for model in self.models:
            try:
                ws = await connect(url, ssl=tls, additional_headers={"x-goog-api-key": self.key}, proxy=ws_proxy(url), open_timeout=8, max_size=None)
                await ws.send(json.dumps({"setup": {
                    "model": f"models/{model}",
                    "generationConfig": {"responseModalities": ["AUDIO"], "mediaResolution": "MEDIA_RESOLUTION_MEDIUM"},
                    "systemInstruction": {"parts": [{"text": self.system}]},
                    "tools": [{"functionDeclarations": _upper(self.tools)}],
                    "outputAudioTranscription": {},
                    "realtimeInputConfig": {"automaticActivityDetection": {"disabled": True}},
                    "contextWindowCompression": {"triggerTokens": 12000, "slidingWindow": {"targetTokens": 5000}}}}))
                async with asyncio.timeout(8):
                    while "setupComplete" not in json.loads(await ws.recv()):
                        pass
            except Exception as exc:
                log.warning("live model %s: %s", model, redact(str(exc) or type(exc).__name__, (self.key,))[:140])
                continue
            self.ws = ws
            self.jobs = [asyncio.create_task(self._read(ws))]
            if self.picture:
                self.jobs.append(asyncio.create_task(self._watch()))
            return True
        return False

    async def close(self) -> None:
        for j in self.jobs:
            j.cancel()
        ws, self.ws = self.ws, None
        if ws is not None:
            await ws.close()

    async def _read(self, ws) -> None:
        try:
            async for raw in ws:
                m = json.loads(raw)
                if u := (m.get("usageMetadata") or {}).get("totalTokenCount"):
                    self.tokens += u
                sc = m.get("serverContent") or {}
                if m.get("toolCall") or sc.get("modelTurn") or sc.get("outputTranscription"):
                    self.idle.clear()
                if m.get("toolCall") and not self.busy:  # nobody asked for anything now
                    await self._answer(m["toolCall"].get("functionCalls") or [], [{"error": "no request is open; do nothing"}] * 9)
                elif self.busy:
                    self.msgs.put_nowait(m)
                if sc.get("turnComplete") or sc.get("interrupted"):
                    self.idle.set()
        except Exception as exc:
            log.info("live session ended: %s", redact(str(exc) or type(exc).__name__, (self.key,))[:120])
        self.ws = None
        self.msgs.put_nowait({"closed": True})

    async def _send(self, body: dict) -> None:
        if self.ws is None:
            raise ConnectionError("live session closed")
        await self.ws.send(json.dumps(body))

    async def show(self, jpeg: bytes) -> None:
        self.sent = time.monotonic()
        await self._send({"realtimeInput": {"video": {"data": base64.b64encode(jpeg).decode(), "mimeType": "image/jpeg"}}})

    async def _watch(self) -> None:
        while self.ws is not None:
            try:
                if not self.busy:
                    jpeg, changed = await self.picture()
                    if not self.busy and (changed > 0.6 or time.monotonic() - self.sent > 20):
                        await self.show(jpeg)
            except (ConnectionError, OSError):
                return
            except Exception as exc:
                log.debug("no picture: %s", type(exc).__name__)
            await asyncio.sleep(1.0)  # the service takes one picture a second

    async def begin(self, text: str) -> None:
        """Start a request; its picture has been shown."""
        try:
            async with asyncio.timeout(1.5):
                await self.idle.wait()
        except TimeoutError:
            pass
        while not self.msgs.empty():
            self.msgs.get_nowait()
        self.busy = True
        await self._send({"realtimeInput": {"text": text}})

    async def _answer(self, calls: list[dict], results: list[dict]) -> None:
        await self._send({"toolResponse": {"functionResponses": [{"id": c.get("id"), "name": c.get("name"), "response": r} for c, r in zip(calls, results)]}})

    async def answer(self, calls: list[dict], results: list[dict]) -> None:
        self.idle.clear()  # an answer always starts the model again
        await self._answer(calls, results)

    async def next(self, seconds: float = 9.0) -> tuple[list[dict], str]:
        """What the model wants to do, or what it says when it wants nothing."""
        said, began = "", time.monotonic()
        async with asyncio.timeout(seconds):
            while True:
                m = await self.msgs.get()
                if m.get("closed"):
                    raise ConnectionError("live session closed")
                if calls := (m.get("toolCall") or {}).get("functionCalls"):
                    log.debug("decided in %.2f s", time.monotonic() - began)
                    return calls, said
                sc = m.get("serverContent") or {}
                said += (sc.get("outputTranscription") or {}).get("text") or ""
                # Some models close the turn of a call before its answer is sent.
                if sc.get("turnComplete") and (said or time.monotonic() - began > 0.25):
                    return [], said.strip()

    async def end(self, calls: list[dict] = ()) -> None:
        """The request is over. Calls that got no answer get one, so that the
        model is done with them before the next request."""
        self.busy = False
        if calls and self.ws is not None:
            try:
                await self.answer(calls, [{"result": "done; the request is complete, say nothing"}] * len(calls))
            except Exception as exc:
                log.debug("late answer: %s", type(exc).__name__)
