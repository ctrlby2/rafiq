"""A conversation: hears live, starts the first step early, writes as you talk.

Speech goes to Google's transcription model, which only turns sound into text.
What happens with the text is decided here: clear commands run on this
computer at once and exactly once, words to write are typed as they come, and
only the rest goes to the agent.
"""

from __future__ import annotations

import asyncio
import base64
import difflib
import json
import logging
import re
import ssl
import time
from typing import Awaitable, Callable

import numpy as np
from freefall.redact import redact
from websockets.exceptions import ConnectionClosedOK

from . import apps
from .agent import Agent
from .brain import _AFTER_STOP, _FILL, _verb, STOPS, stops_roughly, Step, before_stop, clean, is_chat, person, sends, split, steady, stops, tidy, without_stop, unfinished, write_body
from .config import Config
from .control import Controller, NotShown, Refused
from .ears import CHUNK, RATE, Segmenter
from .intents import Intent, match, split_wake
from .rules import answer
from .text import norm, skeleton

log = logging.getLogger("rafiq.talk")
_END = r"[\s.,،!؟?]*$"
STOP = re.compile(rf"(?:^|\s)(?:(?:خلص|خلصت|خلصنا|وقف|وقّف|بطل|سكر|انهي)\s+(?:ال)?(?:كتاب[ةه]|تكتب|اكتب)|stop\s+(?:typing|writing)){_END}", re.I)
FINISHED = re.compile(r"^(?:و?\s*)?(?:خلص|خلصت|خلصنا|خلاص|بس|بس هيك|بكفي|يكفي)$")  # done with it, not "stop at once"
NOT_SEND = {"بدي", "لازم", "رح", "ممكن", "كيف", "قبل", "بعد", "ما", "لا", "اللي", "الي", "انه", "انو", "وين", "ليش", "شو", "بدك", "راح"}
DELETE = re.compile(r"^(?:و?\s*)?(?:احذف|امسح|شيل|احذفي|امسحي|delete|erase)\s*(?:لي\s+)?(?P<what>.*)$")
SEND = re.compile(rf"(?:^|\s)و?\s*(?:[اأ]?بعث(?:ها|ه|و|يها|له)?|[اأ]رسل(?:ها|ه|و)?|دز(?:ها|ه)?|send(?: it)?){_END}", re.I)
VOCABULARY = ["رفيق", "جارفيس", "كلود", "بريف", "ديسكورد", "ستيم", "يوتيوب", "كروم", "واتساب", "تيليجرام", "انستغرام", "الرسام", "المفكرة", "الحاسبة"]


def same(a: str, b: str) -> bool:
    return bool(a) and (a == b or min(len(a), len(b)) > 8 and difflib.SequenceMatcher(None, a, b).ratio() > 0.85)


def after(text: str, handled: str) -> str:
    """What was said after a part that was already acted on as a guess."""
    toks, done = clean(text).split(), len(handled.split())
    for i in range(len(toks) - 1, max(-1, done - 4), -1):
        if norm(toks[i]) in STOPS:
            i += 1
            while i < len(toks) and norm(toks[i]) in _AFTER_STOP:
                i += 1
            return " ".join(toks[i:])
    return " ".join(toks[done:]) if len(toks) > done + 1 else ""


class Page:
    """What is typed for the current sentence and how to change it."""

    def __init__(self):
        self.typed = ""
        self.any = False  # something is already written before this sentence
        self.past: list[str] = []  # the sentences before it

    def change(self, want: str) -> tuple[int, str]:
        """(characters to delete, text to type) to turn what is there into `want`."""
        want = (" " if self.any and want else "") + want
        n = 0
        while n < min(len(want), len(self.typed)) and want[n] == self.typed[n]:
            n += 1
        out = len(self.typed) - n, want[n:]
        self.typed = want
        return out

    def end_sentence(self) -> None:
        self.any = self.any or bool(self.typed)
        if self.typed:
            self.past.append(self.typed)
        self.typed = ""

    def forget(self) -> None:
        """The user clicked or typed: what is written is not to be touched any more."""
        self.typed, self.past = "", []

    def take_back(self, what: str) -> int | None:
        """How many characters to delete for "احذف اخر كلمة" and the like; None
        when these words are not about what was just written."""
        w = norm(what)
        if re.fullmatch(r"(?:هاي |هذا |هاذ )?(?:اخر )?(?:ال)?كلمه(?: الاخيره)?|the last word", w):
            if not self.past:
                return 0
            last = self.past[-1]
            n = len(last) - len(last.rstrip().rpartition(" ")[0])
            self.past[-1] = last[: len(last) - n]
        elif re.fullmatch(r"(?:هاي |هذا |هاذ )?(?:اخر )?(?:ال)?(?:جمله|سطر)(?: الاخيره?)?|ها|هاي|اخر شي|اخر اشي|it|that", w):
            n = len(self.past[-1]) if self.past else 0
            self.past = self.past[:-1]
        elif re.fullmatch(r"(?:كل|كلها|كله|كل شي|كل اشي|كل ا?لكلام|كل ا?لكتابه|(?:كل )?(?:الي|اللي|شو|ما) كتبت\w*|all|everything)", w):
            n, self.past = sum(map(len, self.past)), []
        else:
            return None
        self.past = [p for p in self.past if p]
        self.any = bool(self.past)
        return n


async def run_intent(ctl: Controller, it: Intent) -> str:
    """A command that needs no model. Says what was done."""
    if it.kind == "open":
        return await ctl.open(it.text)
    if it.kind == "minimize":
        return await ctl.minimize(it.text)
    if it.kind == "close":
        return await ctl.close_window(it.text)
    if it.kind == "search":
        return await ctl.search(it.text, it.where)
    if it.kind == "sound":
        return await ctl.sound(it.text, it.where, it.n if it.text == "set" else None, it.n == 1)
    if it.kind == "video":
        return await ctl.video(it.text)
    if it.kind == "press":
        return await ctl.press(it.text)
    if it.kind == "scroll":
        return await ctl.scroll(it.text, 5)
    return ""


class Conversation:
    def __init__(self, cfg: Config, key: str, ctl: Controller, agent: Agent, say: Callable[..., None], chime: Callable[[bool], None], *,
                 base_url: str | None = None, first: list[np.ndarray] | None = None, listen: Callable[[np.ndarray], Awaitable[str]] | None = None):
        self.cfg, self.key, self.ctl, self.agent, self.say, self.chime, self.base_url = cfg, key, ctl, agent, say, chime, base_url
        # The transcription service gives nothing for a lone short word such as
        # "وقف", so short words are heard on this computer as well.
        self.listen, self.words, self.listening = listen, Segmenter(end=13), None
        self.mic: asyncio.Queue[np.ndarray] = asyncio.Queue()
        for c in first or []:  # what was said before the connection was up
            self.mic.put_nowait(c)
        self.done = asyncio.Event()
        self.reason = ""
        self.finals: list[str] = []  # finished pieces of what is being said
        self.guess = ""
        self.changed = self.voice = self.active = time.monotonic()
        self.steps_done = 0
        self.did: list[str] = []
        self.blocked = False  # the next step is one for the agent
        self.job: asyncio.Task | None = None
        self.partial = False  # the job is an early part of what is still being said
        self.opened = ""
        self.ignored = 0
        self.shown = ""
        self._taken = 0  # how many finished pieces the present decision is about
        self.last = ("", 0.0)
        # writing
        self.page: Page | None = None
        self.window = 0
        self.first_piece = True
        self.head = ""  # finished pieces that came with the command
        self.moved = ("", "")
        self.lead = 0  # how many words of the first piece are the command
        self.skip = False
        self.to = ""  # the person it is for
        self.sending = False  # they asked to send it, not only to write
        self.dropping: tuple[str, float, bool] | None = None  # acted on as a guess; its final text is still to come (True: all of it is void)
        self.wary = False  # they may still be dictating: only a clear command counts
        self.busy = False  # a command is running
        self.asking: tuple[Callable[[bool], None], bool] | None = None  # a question on the screen: answer it, a spoken yes counts
        self.pieces: list[str] = []
        self.news = asyncio.Event()

    # ---- the app's side ----------------------------------------------------

    def feed(self, chunk: np.ndarray) -> None:
        self.mic.put_nowait(chunk)
        if float(np.sqrt(np.mean(chunk.astype(np.float32) ** 2))) > 350:
            self.voice = time.monotonic()
        if self.listen and (said := self.words.feed(chunk)) is not None and len(said) < 2.2 * RATE and (self.page or self.job or self.busy or self.asking) and not self.listening:
            self.listening = asyncio.ensure_future(self._short(said))

    async def _short(self, said: np.ndarray) -> None:
        """One short word between two pauses: only an order to stop or an answer counts."""
        try:
            text = await self.listen(said)
        except Exception as exc:
            log.warning("local hearing failed: %s", type(exc).__name__)
            return
        finally:
            self.listening = None
        if self.asking:
            say, by_voice = self.asking
            ok = False if stops_roughly(text) else answer(text)
            if ok is False or ok and by_voice:
                say(ok)
            return
        if not stops_roughly(text) or norm(text) == "بس":
            return
        log.info("stop heard on this computer")
        if self.busy:
            self.ctl.takeover()
        if self.page:
            guess = clean(self.guess)
            self.pieces.append(guess if self._ends(guess) else f"{guess} وقف".strip())
        elif self.job:
            self.finals.append("وقف")
        else:
            return
        self.dropping, self.guess = (norm(self.guess) or "وقف", time.monotonic(), False), ""
        self.news.set()

    @property
    def working(self) -> bool:
        return bool(self.job or self.busy)

    def finish(self, reason: str) -> None:
        self.reason = self.reason or reason
        self.done.set()

    def _setup(self) -> dict:
        return {"setup": {"model": f"models/{self.cfg.speech_model}", "generationConfig": {"responseModalities": ["TEXT"]},
                          "inputAudioTranscription": {"languageCodes": list(self.cfg.speech_languages), "customVocabulary": VOCABULARY + self.cfg.wake_words}}}

    async def run(self) -> str:
        import certifi
        from freefall.config import ws_proxy
        from freefall.providers.gemini_live import DEFAULT_BASE_URL, build_ws_url
        from websockets.asyncio.client import connect

        url = build_ws_url(self.base_url or DEFAULT_BASE_URL)
        tls = ssl.create_default_context(cafile=certifi.where()) if url.startswith("wss") else None
        began = time.monotonic()
        async with connect(url, ssl=tls, additional_headers={"x-goog-api-key": self.key}, proxy=ws_proxy(url), open_timeout=12) as ws:
            await ws.send(json.dumps(self._setup()))
            async with asyncio.timeout(12):
                while "setupComplete" not in (m := json.loads(await ws.recv())):
                    if "error" in m:
                        raise RuntimeError(str(m["error"].get("status") or "setup error"))
            self.changed = self.active = time.monotonic()
            self.say("live", "بسمعك…", None)
            eyes = asyncio.create_task(self.agent.wake())  # sees the screen from the first word on
            jobs = [asyncio.create_task(f) for f in (self._send(ws), self._receive(ws), self._think())]
            end = asyncio.create_task(self.done.wait())
            try:
                await asyncio.wait([end, *jobs], return_when=asyncio.FIRST_COMPLETED)
                if self.job and not self.job.done() and self.listen and not jobs[2].done() and self.reason in ("", "connection closed"):
                    await self._go_on_alone(jobs)
                for j in jobs:
                    if j.done() and not j.cancelled() and j.exception():
                        raise j.exception()
            finally:
                for j in [*jobs, end, eyes, *([self.job] if self.job else [])]:
                    j.cancel()
                await self.agent.sleep()
                self.ctl.takeover()
        log.info("conversation closed: %s after %.0f s", self.reason, time.monotonic() - began)
        return self.reason

    async def _go_on_alone(self, jobs: list[asyncio.Task]) -> None:
        """The hearing service ends a connection after some minutes. A long task
        goes on; "وقف" is still heard, on this computer."""
        log.info("hearing closed; the task goes on")
        for j in jobs[:2]:
            j.cancel()
        await asyncio.gather(*jobs[:2], return_exceptions=True)
        self.reason = ""
        self.done.clear()

        async def drain():
            while True:
                await self.mic.get()

        empty = asyncio.create_task(drain())
        try:
            while self.job and not self.job.done() and not self.done.is_set() and not jobs[2].done():
                await asyncio.sleep(0.2)
            await asyncio.sleep(0.3)
        finally:
            empty.cancel()
        self.finish("connection closed")

    async def run_text(self, text: str) -> str:
        """The same for typed text, with no microphone."""
        self.finals, self.changed = [text], time.monotonic() - 60
        self.voice = self.active = self.changed
        think = asyncio.create_task(self._think())
        while not think.done():
            await asyncio.sleep(0.05)
            if not (self.finals or self.guess or self.page or self.job or self.busy):
                self.finish("done")
                think.cancel()
                break
        await asyncio.gather(think, return_exceptions=True)
        return self.reason

    async def _send(self, ws) -> None:
        part: list[np.ndarray] = []
        while True:
            part.append(await self.mic.get())
            if sum(map(len, part)) >= RATE // 10:
                data = base64.b64encode(np.concatenate(part).tobytes()).decode()
                part = []
                try:
                    await ws.send(json.dumps({"realtimeInput": {"audio": {"data": data, "mimeType": f"audio/pcm;rate={RATE}"}}}))
                except ConnectionClosedOK:  # the server ends a session after some minutes
                    self.finish("connection closed")
                    return

    async def _receive(self, ws) -> None:
        async for raw in ws:
            m = json.loads(raw)
            if "error" in m:
                raise RuntimeError(redact(str(m["error"].get("status") or m["error"]), (self.key,)))
            sc = m.get("serverContent") or {}
            if t := (sc.get("interimInputTranscription") or {}).get("text"):
                self._heard(t, False)
            if t := (sc.get("inputTranscription") or {}).get("text"):
                self._heard(t, True)
        self.finish("connection closed")

    def _heard(self, text: str, final: bool) -> None:
        now = time.monotonic()
        self.active = now
        text = text.lstrip(" .،,؟?!")  # the end of the sentence before
        if not text:
            return
        if self.dropping:
            handled, at, void = self.dropping
            if now - at > 6 or norm(text) != "" and difflib.SequenceMatcher(None, norm(text)[: len(handled)], handled).ratio() < 0.5:
                self.dropping = None  # something else is being said
            else:
                text = "" if void else after(text, handled)
                self.dropping = handled, now, void
                if final:
                    self.dropping = None
                if not text:
                    return
        if final and self.asking:
            say, by_voice = self.asking
            ok = answer(text)
            if ok is False or ok and by_voice:
                self.guess = ""
                say(ok)
                return
        if (self.busy or self.asking) and stops(text) and (final or norm(text) != "بس"):
            self.ctl.takeover()  # the command that runs now ends at once
        if final:
            # Acted on as a guess already, because the final text was slow.
            if not self.finals and not self.guess and now - self.last[1] < 6 and same(norm(text), self.last[0]):
                self.last = ("", 0.0)
                return
            (self.pieces if self.page else self.finals).append(text)
            self.guess, self.changed = "", now
        elif clean(text) != clean(self.guess):
            self.guess, self.changed = text, now
        self.news.set()

    # ---- deciding ----------------------------------------------------------

    def talking(self) -> bool:
        return bool(self.guess) or time.monotonic() - self.voice < 0.5

    async def _quiet(self) -> None:
        """Until they stopped talking and what they said reached the agent."""
        began = time.monotonic()
        while time.monotonic() - began < 30 and (self.talking() or self.finals):
            await asyncio.sleep(0.1)

    def _text(self) -> str:
        return without_stop(self._unnamed(" ".join([*self.finals, self.guess])))

    def _unnamed(self, text: str) -> str:
        """Without "يا رفيق" at its start."""
        text = clean(text)
        rest = split_wake(text, self.cfg.wake_words)
        if rest is None:
            return text
        n = len(rest.split())  # keep the user's own spelling
        return " ".join(text.split()[-n:]) if n else ""

    async def _think(self) -> None:
        while True:
            try:
                async with asyncio.timeout(0.08):
                    await self.news.wait()
            except TimeoutError:
                pass
            self.news.clear()
            now = time.monotonic()
            if self.ctl.kill.stopped:
                self.finish("stopped with Esc twice")
                return
            if self.page:
                await self._write()
                continue
            text = self._text()
            if self.job and self.job.done():
                self.job, self.partial = None, False
                self.active = now
            still = now - self.changed
            # "وقف" acts at once, on a guess too, whatever is running.
            if self.job and (stops(text) or self.partial and before_stop(text) is not None) and (not self.guess or still > 0.3):
                self._drop_guess(text)
                self.job.cancel()
                self.ctl.takeover()
                self.agent.more.clear()
                self.job, self.partial = None, False
                self._reset(text)
                self.say("sleep", "وقفت", 2)
                continue
            if self.partial:
                continue
            if not text:
                if (self.finals or self.guess) and now - self.changed > 1.0:  # only the name: keep listening
                    self._reset()
                if not self.job and now - max(self.active, self.voice if self.guess else 0) > self.cfg.follow_up_seconds:
                    self.finish("quiet")
                    return
                continue
            if self.wary and not self.job and not self._clear_command(text):
                if still > (2.5 if self.guess else 0.15):
                    log.info("left alone: %d words after the writing ended", len(text.split()))
                    self._reset(text)
                continue
            if text != self.shown:
                self.shown = text
                self.say("heard", text, None)
            settled = still >= (2.2 if unfinished(text) else 0.12 if now - self.voice > 0.8 else 0.35) if not self.guess else still > 2.5
            if settled and self.cfg.learn and (note := self.agent.lessons.command(text)) is not None:
                self._reset(text)
                self.say("reply", note, 8)
                continue
            if self.job:
                if settled:
                    self._reset(text)
                    self.agent.tell(text)
                continue
            await self._advance(text, settled, still)

    def _drop_guess(self, text: str) -> None:
        """This guess was acted on: its final text must not run again."""
        if self.guess:
            self.dropping = norm(text), time.monotonic(), False
            self.guess = ""

    def _clear_command(self, text: str) -> bool:
        """Right after writing, most of what is said is still dictation and must
        not become a request. The name, or a command as such, does count."""
        ok = split_wake(clean(" ".join([*self.finals, self.guess])), self.cfg.wake_words) is not None
        if not ok:
            steps = split(text)
            first = next((t for t in text.split() if norm(t) not in _FILL), "")
            ok = bool(steps) and (steps[0].kind in ("local", "write") or _verb(first) != "" or bool(SEND.fullmatch(text))) and (not self.guess or time.monotonic() - self.changed > 0.4)
        self.wary = self.wary and not ok
        return ok

    async def _advance(self, text: str, settled: bool, still: float) -> None:
        steps = split(text)
        self.ctl.request = text
        self._taken = len(self.finals)
        silent = time.monotonic() - self.voice
        while self.steps_done < len(steps) and not self.blocked:
            s, last = steps[self.steps_done], self.steps_done == len(steps) - 1
            if s.kind == "write":
                if await self._start_writing(s, settled):
                    return
                break
            if s.kind == "task":  # not "blocked": half a sentence often looks like one
                if any(x.kind == "write" for x in steps[self.steps_done + 1 :]):  # what is dictated after it must not wait
                    self.partial = True
                    self.job = asyncio.create_task(self._agent(s.text, list(self.did), True))
                    self.did.append(s.text)
                    self.steps_done += 1
                    return
                break
            # A step is complete when the next one began or the user is quiet;
            # opening something is harmless enough to do on a steady guess.
            early = s.intent.kind == "open" and still >= 0.3 and silent >= 0.45
            if last and not (settled or early):
                return
            if not last and self.guess and s.intent.kind != "open" and still < 0.3:
                return
            self.busy = True
            try:
                done = await self._local(s)
            finally:
                self.busy = False
            if not done:
                self.blocked = True
                break
            self.steps_done += 1
        if not settled:
            return
        rest = self.steps_done < len(steps)
        # The kinds of the steps, never the words: enough to see why something was slow.
        log.info("request of %d words: %s%s", len(text.split()), ", ".join(s.intent.kind if s.intent else s.kind for s in steps), " -> agent" if rest else "")
        did = list(self.did)
        self._reset(text)
        if rest:
            self.job = asyncio.create_task(self._agent(text, did))
        elif did:
            self.agent.remember(text, did)

    def _reset(self, handled: str = "") -> None:
        self.finals, self.guess, self.steps_done, self.did, self.blocked = [], "", 0, [], False
        self.active = time.monotonic()
        if handled:
            self.last = (norm(handled), time.monotonic())

    async def _local(self, s: Step) -> bool:
        """Runs a command on this computer. False: the agent has to do it."""
        it = s.intent
        if it.kind == "stop":
            self.ctl.takeover()
            self._drop_guess(s.text)
            return True
        if it.kind == "open" and await asyncio.to_thread(apps.resolve, it.text) is None:
            return False
        self.say("act", s.text, None)
        try:
            result = await run_intent(self.ctl, it)
        except NotShown as exc:
            log.info("%s: %s", it.kind, exc)
            self.chime(False)
            self.say("error", "لسا بفتح، ما طلعت نافذته بعد" if it.kind == "open" else "لسا مفتوح، شوف إذا بسألك عن الحفظ", 5)
            self.did.append(f"{it.kind} {it.text} (started)")
            return True
        except Refused as exc:
            log.info("%s refused: %s", it.kind, exc)
            if "did not approve" in str(exc):
                self.did.append(f"{it.kind}: the user said no")
                return True
            return False
        log.info("did %s", it.kind)
        if it.kind == "open":
            self.opened = it.text
        self.did.append(result[:100])
        self.chime(True)
        self.say("sleep", "تم", 1.5)
        return True

    async def _agent(self, text: str, did: list[str], early: bool = False) -> None:
        self.say("act", "لحظة…", None)
        try:
            answer = await self.agent.run(text, did, (lambda: False) if early else self.talking, self._quiet)
            if self.agent.more:  # said while the last step ran
                more, self.agent.more = " ".join(self.agent.more), []
                answer = await self.agent.run(more, [], self.talking, self._quiet)
            if answer == "IGNORE":  # they talk to someone else
                self.ignored += 1
                self.say("live", "بسمعك…", None)
                if self.ignored >= 2:
                    self.finish("not talking to me")
            elif answer:
                self.ignored = 0
                self.say("reply", answer, 8)
            else:
                self.chime(True)
                self.say("sleep", "تم", 2)
        except asyncio.CancelledError:
            raise
        except Refused as exc:
            log.info("agent stopped: %s", exc)
            self.say("error", "وقفت", 2)
        except Exception as exc:
            why = redact(str(exc) or type(exc).__name__, (self.key,))
            log.warning("agent failed: %s", why)
            self.chime(False)
            from .app import explain

            self.say("error", explain(why), 8)
        finally:
            self.active = time.monotonic()

    # ---- writing while they talk -------------------------------------------

    async def _start_writing(self, s: Step, settled: bool) -> bool:
        chat = bool(self.did) and is_chat(self.opened) or await asyncio.to_thread(self.ctl.in_chat)
        if s.intent is not None and not settled:
            return False  # "اكتب" alone may go on with what to write
        who, app, body = person(s.text, chat) or ("", "", "")
        if who:
            if not body and not settled:
                return False  # the name may be half said
            where, compose = app, norm(body).startswith("عن ")
        else:
            if sends(s.text) and not write_body(s.text, self.opened)[1]:
                return False
            body, where, compose = write_body(s.text, self.opened)
        if s.intent is None:
            if compose:
                return False
            if not who and len(body.split()) < 2 and not settled:
                return False  # one more word tells words to write from a text to compose
        self.busy = True
        try:
            just_opened = bool(self.did) and apps.key(where) == apps.key(self.opened)
            if where and not just_opened and not await self._in_front(where):
                await self.ctl.open(where)
            if who and not where and not chat and sends(s.text):
                self.say("error", f"وين أبعث لـ{who}؟ احكيلي مثلاً «ابعث على الديسكورد لـ{who}»", 7)
                self._reset(s.text)
                return True
            if who and (where or chat) and not await self._chat_with(who):
                self.chime(False)
                self.say("error", f"ما لقيت محادثة {who}، وما كتبت إشي. افتحها وبعدها احكيلي «اكتب»", 7)
                self._leave()
                return True
            self.window = await self.ctl.ready_to_write()
        except Refused as exc:
            log.info("cannot write: %s", exc)
            self.chime(False)
            self.say("error", "ما بكتب هون (كلمة سر أو Terminal)" if "password" in str(exc) or "terminal" in str(exc) else
                     "ما لقيت مكان أكتب فيه. اكبس عليه وبعدها احكيلي «اكتب»", 6)
            self._leave()
            return True
        finally:
            self.busy = False
        log.info("writing live from word %d on", len(self._text().split()))
        if where:
            self.opened = where
        self.page, self.first_piece, self.skip, self.lead = Page(), True, False, 0
        self.to, self.sending = who, sends(s.text)
        # What was finished before now is one piece with the command in it.
        n = self._taken
        self.head, self.pieces, self.finals = "", [clean(" ".join(self.finals[:n])), *self.finals[n:]] if n else self.finals, []
        self.news.set()
        self.say("live", "بكتب وراك… «وقف» لتوقف، «ابعث» لترسل", None)
        return True

    async def _chat_with(self, who: str) -> bool:
        """The chat with this person in front. Nothing is written before it is."""
        self.say("act", f"بفتح محادثة {who}…", None)
        if await self.ctl.open_chat(who):
            return True
        request, self.ctl.request = self.ctl.request, f"ابحث عن محادثة {who} وافتحها"
        try:
            await self.agent.run(f"ابحث عن محادثة {who} في البرنامج اللي قدامك وافتحها، وبس. لا تكتب إلا الاسم في خانة البحث", [], lambda: False, self._quiet)
        except Refused:
            pass
        except Exception as exc:
            log.warning("no chat: %s", redact(str(exc) or type(exc).__name__, (self.key,)))
        finally:
            self.agent.more.clear()
            self.ctl.request = request
        return await asyncio.to_thread(self.ctl.chat_is, who)

    def _leave(self) -> None:
        """Not writing after all. What they still dictate is not a request."""
        guess = self.guess
        self._reset()
        if guess:
            self.dropping = norm(guess), time.monotonic(), True
        self.wary = True

    async def _in_front(self, name: str) -> bool:
        from . import front
        from .windows_ui import BROWSERS, foreground, window_exe, window_title

        t = await asyncio.to_thread(apps.resolve, name)
        f = foreground()
        k = apps.key(name)
        if (url := apps._SITE.get(k)) and window_exe(f) in BROWSERS and apps.tab_name(url) in window_title(f):
            return True  # the site will do when that is what they have open
        return t is not None and any(w.hwnd == f and (front.belongs(w, t.name, t.folder) or t.kind == "site" and apps.tab_name(t.value) in w.title) for w in await asyncio.to_thread(front.windows))

    def _body(self, piece: str, final: bool) -> str:
        """The words to write in a piece of speech, never the command itself."""
        if not self.first_piece:
            return tidy(piece, self.opened, bool(self.to))
        said = self._unnamed(f"{self.head} {piece}")
        body = None
        for s in split(said):
            if s.kind == "write":
                if s.intent:
                    body = ""
                elif self.to:
                    p = person(s.text, True)
                    body = p[2] if p else self._after_name(s.text)
                else:
                    body = write_body(s.text, self.opened)[0]
        toks = said.split()
        if body is None:  # the final text spells the command another way
            body = " ".join(toks[self.lead :]) if final and self.lead else ""
        elif not final:
            self.lead = len(toks) - len(body.split())
        return tidy(body, self.opened, bool(self.to))

    async def _elsewhere(self, piece: str, final: bool) -> bool:
        """Who or what it is for was named only now ("اكتب ... لكلود مرحبا"):
        start over, before anything is written in the wrong place."""
        said = self._unnamed(f"{self.head} {piece if final else steady(piece)}")
        if self.page.typed or self.page.past:
            return False
        step = next((s for s in split(said) if s.kind == "write" and s.intent is None), None)
        if step is None:
            return False
        who, app, _ = person(step.text, await asyncio.to_thread(self.ctl.in_chat)) or ("", "", "")
        where = app or ("" if who else write_body(step.text, self.opened)[1])
        if (who, where) == self.moved or who in ("", self.to) and (not where or apps.key(where) == apps.key(self.opened) or await self._in_front(where)):
            return False
        self.moved = who, where  # once
        self.page, rest, self.pieces, guess = None, self.pieces, [], self.guess
        self._reset()
        self.finals, self.guess, self.changed = ([said] if final else [self.head] if self.head else []) + rest, guess, time.monotonic()
        return True

    def _after_name(self, said: str) -> str:
        toks = said.split()
        want = skeleton(self.to.split()[-1])
        for i, t in enumerate(toks[1:5], 1):
            if want and want in (skeleton(t), skeleton(t.removeprefix("ل"))):
                return " ".join(toks[i + 1 :])
        return " ".join(toks[self.lead :]) if self.lead else ""

    async def _write(self) -> None:
        while self.pieces and self.page:
            await self._put(self.pieces.pop(0), True)
        if self.page and self.guess:
            still = time.monotonic() - self.changed
            if still > 4 and time.monotonic() - self.voice > 2:  # its final text never came
                piece, self.guess = self.guess, ""
                self.last = (norm(piece), time.monotonic())
                await self._put(piece, True)
            elif still > (0.3 if time.monotonic() - self.voice > 0.35 else 0.8) and self._ends(self.guess):
                piece = clean(self.guess)
                self._drop_guess(piece)
                await self._put(piece, True)
            else:
                await self._put(self.guess, False)
        if self.page and not self.guess and time.monotonic() - max(self.changed, self.voice) > self.cfg.write_pause_seconds:
            await self._finish_writing()

    @staticmethod
    def _ends(piece: str) -> bool:
        return stops(piece) or before_stop(piece) is not None

    async def _put(self, piece: str, final: bool) -> None:
        if self.first_piece and await self._elsewhere(piece, final):
            return
        want, stop, send, again, done = self._body(piece if final else steady(piece), final), False, False, "", False
        if final:
            rest = None if self.first_piece else split_wake(clean(piece), self.cfg.wake_words)
            if stops(want) or rest and stops(rest):
                done, want, stop = bool(FINISHED.match(norm(want))), "", True
            elif rest is not None:  # "يا رفيق ..." is a new request
                want, stop, again = "", True, self._unnamed(piece)
            elif (kept := before_stop(want)) is not None:
                done = bool(FINISHED.match(norm(want[len(kept) :])))
                want, stop = kept, True
            elif m := STOP.search(want):
                want, stop = want[: m.start()].rstrip(" ،,"), True
            elif (m := SEND.search(want)) and norm((want[: m.start()].split() or [""])[-1]) not in NOT_SEND:
                want, stop, send = want[: m.start()].rstrip(" ،,"), True, True
            elif (m := DELETE.match(norm(want))) and not self.first_piece and not self.page.typed.strip() and not self.skip and (n := self.page.take_back(m["what"])) is not None:
                await self._dictate(n, "")
                self.ctl.dictation_sentence()
                return
        elif (kept := before_stop(want)) is not None:
            want = kept
        elif not self.first_piece and (stops(want) or split_wake(clean(piece), self.cfg.wake_words) is not None
                                       or len(want.split()) < 5 and DELETE.match(norm(want))):
            want = self.page.typed.strip()  # perhaps an order: not written until it is known
        if not self.skip and self.page:
            if not await self._dictate(*self.page.change(want)):
                return
        if final:
            if self.first_piece:
                self.first_piece = not want  # "اكتب" and a pause: who it is for may still come
                self.head = self._unnamed(f"{self.head} {piece}")
            self.page.end_sentence()
            self.skip = False
            self.ctl.dictation_sentence()
        if stop:
            written = bool(self.page.past)
            self._stop_writing("خلصت الكتابة" if done or send else "وقفت")
            if send or done and self.sending and written:
                await self._send_it()
            if again:
                self.finals = [again, *self.finals]
                self.changed = time.monotonic()

    async def _dictate(self, back: int, add: str) -> bool:
        """False when the writing ended here."""
        if not back and not add:
            return True
        try:
            ok = await self.ctl.dictate(back, add, self.window)
        except Refused as exc:
            log.info("writing stopped: %s", exc)
            self.page, self.pieces = None, []
            self._leave()  # the rest of what they dictate goes nowhere
            self.say("sleep", "وقفت الكتابة لأنك انتقلت لنافذة ثانية. احكي «اكتب» لأكمّل" if "another window" in str(exc) else "وقفت الكتابة. احكي «اكتب» لأكمّل", 5)
            return False
        if not ok:  # they clicked or typed: leave this sentence as it is
            self.skip = True
            self.page.forget()
        return True

    async def _send_it(self) -> None:
        self.busy = True
        try:
            await self.ctl.send_now(self.to)
            self.say("sleep", "انبعثت", 2)
        except Refused:
            self.say("sleep", "ما بعثتها", 2)
        finally:
            self.busy = False

    async def _finish_writing(self) -> None:
        """They were quiet for some seconds."""
        send = self.sending and bool(self.page.past)
        self._stop_writing("خلصت الكتابة")
        self.wary = True
        if send:
            await self._send_it()

    def _stop_writing(self, note: str) -> None:
        self.page, self.moved = None, ("", "")
        rest, self.pieces = self.pieces, []  # said after the order to stop
        self._reset()
        self.finals = rest
        self.say("sleep", note, 3)


__all__ = ["Conversation", "Page", "run_intent", "match"]
