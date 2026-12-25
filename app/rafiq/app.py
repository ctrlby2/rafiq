"""Ties it together: sleeps until its name is said, then listens and acts."""

from __future__ import annotations

import asyncio
import collections
import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import numpy as np

from .agent import Agent
from .config import Config, get_key
from .control import Controller, NotShown, Refused
from .ears import Microphone, Segmenter, Transcriber
from .intents import match, split_wake
from .sound import Speaker, tone
from .talk import Conversation, run_intent

log = logging.getLogger("rafiq")
WAKE_CHIME, DONE_CHIME, NO_CHIME = tone((660, 880)), tone((880,), 70), tone((440, 330))
FOLLOW_UP_S = 7.0  # after the bare name with no key, the next words need no name
EARLY = 50  # chunks (1.5 s): the name is looked for while the sentence still goes on
NAME_PART = 100  # 3 s: the name is in the first words, so no more is transcribed


class Assistant:
    def __init__(self, cfg: Config, ui=None, *, speech_url: str | None = None, agent_url: str | None = None, live_url: str | None = None):
        self.cfg, self.ui, self.speech_url, self.agent_url, self.live_url = cfg, ui, speech_url, agent_url, live_url
        self.loop = asyncio.new_event_loop()
        self.ears = ThreadPoolExecutor(1, thread_name_prefix="ears")
        self.seg = Segmenter()
        self.stt = Transcriber(cfg.whisper_model, cfg.language, " ".join(cfg.wake_words) + " افتح يوتيوب")
        self.mic: Microphone | None = None
        self.live: Conversation | None = None
        self.agent: Agent | None = None
        self.ctl: Controller | None = None
        self.speaker: Speaker | None = None
        self.hotkey = self.mute_key = None
        self.paused = False
        self.awake_until = 0.0
        self.waiting = 0
        self.recent: collections.deque[tuple[int, np.ndarray]] = collections.deque(maxlen=900)  # 27 s, in memory only
        self.count = 0
        self.checked = False
        self._tasks: set[asyncio.Task] = set()
        self.thread = threading.Thread(target=self._run_loop, name="assistant", daemon=True)
        self.ready = threading.Event()
        self.failed: str | None = None

    # ---- lifecycle ---------------------------------------------------------

    def start(self) -> None:
        self.thread.start()

    def _run_loop(self) -> None:
        asyncio.set_event_loop(self.loop)
        try:
            self.loop.run_until_complete(self._open())
        except Exception as exc:
            log.exception("start failed")
            self.failed = str(exc)
            self.say("error", f"ما قدرت أبلّش: {exc}", None)
            self.ready.set()
            return
        self.ready.set()
        self.loop.run_forever()

    async def _open(self) -> None:
        self.speaker = Speaker(self.cfg.output_device)
        self.ctl = Controller(self._confirm, on_stop=lambda: self.say("error", "وقفت", 2))
        self.ctl.start()
        if self.mic is None:
            await self.loop.run_in_executor(self.ears, self.stt.load)
            self.mic = Microphone(lambda c: self.loop.call_soon_threadsafe(self._chunk, c), self.cfg.input_device)
            self.mic.start()
            from .hotkey import Hotkey, parse

            self.hotkey = Hotkey(self.cfg.hotkey, lambda: self.loop.call_soon_threadsafe(self.toggle))
            self.ctl.not_a_takeover = parse(self.cfg.mute_hotkey)
            self.mute_key = Hotkey(self.cfg.mute_hotkey, lambda: self.loop.call_soon_threadsafe(lambda: self._pause(not self.paused)))
        self._hello()

    def _hello(self) -> None:
        self.say("sleep", f"جاهز. احكي «يا {self.cfg.wake_words[0]}» أو اكبس {self.cfg.hotkey}. لتسكير المايك عليّ: {self.cfg.mute_hotkey}", 6)

    def reload(self) -> None:
        """New settings: a new key or name."""
        def apply():
            self.stt.hint = " ".join(self.cfg.wake_words) + " افتح يوتيوب"
            self.agent = None
            self._hello()

        self.loop.call_soon_threadsafe(apply)

    def set_paused(self, paused: bool) -> None:
        self.loop.call_soon_threadsafe(self._pause, paused)

    def _pause(self, paused: bool) -> None:
        """Shut the microphone for Rafiq only. A task that runs, a game for
        example, goes on; Esc twice still stops it."""
        self.paused = paused
        self.seg.reset()
        self.recent.clear()
        if paused and self.live and not self.live.working:
            self.live.finish("paused")
        log.info("microphone %s", "shut" if paused else "open")
        self.say("paused" if paused else "sleep", f"ما بسمعك هسا. {self.cfg.mute_hotkey} لترجع تحكي معي" if paused else "رجعت أسمع", 3)
        if self.ui is not None:
            self.ui.post(lambda: self.ui.show_paused(paused))

    def stop(self) -> None:
        async def close():
            if self.live:
                self.live.finish("quit")
                await asyncio.sleep(0.3)
            if self.agent:
                await self.agent.sleep()
            for k in (self.hotkey, self.mute_key):
                if k:
                    k.close()
            if self.mic:
                self.mic.stop()
            if self.ctl:
                self.ctl.close()
            if self.speaker:
                self.speaker.close()
            self.loop.stop()

        if self.loop.is_running():
            asyncio.run_coroutine_threadsafe(close(), self.loop)
            self.thread.join(4)

    # ---- output ------------------------------------------------------------

    def say(self, state: str, text: str, hide: float | None = 5.0) -> None:
        text = _ACTS.get(text, text) if state == "act" else text
        if self.ui is not None:
            self.ui.post(lambda: self.ui.status(state, text, hide))
        else:
            print(f"[{state}] {text}", flush=True)

    def chime(self, good: bool) -> None:
        self.speaker.play(DONE_CHIME if good else NO_CHIME)

    def mark(self, x: float, y: float, note: str) -> None:
        if self.ui is not None:
            self.ui.post(lambda: self.ui.mark(x, y, note))

    async def _confirm(self, what: str) -> bool:
        if self.ui is None:
            return False
        """A small question at the top. A spoken "لا" always counts; a spoken yes
        only for sending, never for paying, deleting for good or a terminal."""
        answer: asyncio.Future[bool] = self.loop.create_future()

        def done(ok: bool) -> None:
            self.loop.call_soon_threadsafe(lambda: answer.done() or answer.set_result(ok))

        by_voice = what.startswith("أبعثها")
        self.ui.post(lambda: self.ui.confirm(what, done, by_voice=by_voice))
        live = self.live
        if live:
            live.asking = (lambda ok: self.ui.post(lambda: self.ui.answer(ok)), by_voice)
        try:
            async with asyncio.timeout(40):
                return await answer
        except TimeoutError:
            return False
        finally:
            if live:
                live.asking = None

    # ---- hearing -----------------------------------------------------------

    def _spawn(self, coro) -> None:
        t = self.loop.create_task(coro)
        self._tasks.add(t)
        t.add_done_callback(self._tasks.discard)

    def _chunk(self, chunk: np.ndarray) -> None:
        if self.paused:
            if self.live is not None:  # silence keeps the connection open while the task goes on
                self.live.feed(np.zeros_like(chunk))
            return
        if self.live is not None:
            self.live.feed(chunk)
            return
        self.count += 1
        self.recent.append((self.count, chunk))
        if self.speaker.talking and not self.waiting:  # its own chime
            return
        said = self.seg.feed(chunk)
        n = len(self.seg.cur)
        if n == EARLY and self.waiting < 2 and get_key():
            self.checked = True
            self.waiting += 1
            self._spawn(self._look_for_name(np.concatenate(self.seg.cur), self.count - n))
        elif said is not None:
            again, self.checked = self.checked, False
            start = self.count - len(said) // len(chunk)
            # A short sentence was heard whole in the early look, or nearly.
            if self.waiting < 2 and not (again and len(said) < (EARLY + 25) * len(chunk)):
                self.waiting += 1
                self._spawn(self._utterance(said, start))

    async def _hear(self, pcm: np.ndarray) -> str:
        try:
            return await self.loop.run_in_executor(self.ears, self.stt.text, pcm)
        finally:
            self.waiting -= 1

    async def _look_for_name(self, pcm: np.ndarray, start: int) -> None:
        heard = await self._hear(pcm)
        if heard and self.live is None and split_wake(heard, self.cfg.wake_words) is not None:
            await self.converse(start)

    async def _utterance(self, pcm: np.ndarray, start: int) -> None:
        key = get_key()
        heard = await self._hear(pcm[: NAME_PART * 480] if key else pcm)
        if not heard or self.live is not None:
            return
        rest = split_wake(heard, self.cfg.wake_words)
        if rest is None and time.monotonic() < self.awake_until:
            rest = heard
        if rest is None:
            return  # not for us: neither logged nor kept
        self.awake_until = 0.0
        if key:
            await self.converse(start)
        else:
            await self._local_only(rest)

    def toggle(self) -> None:
        """The shortcut: start listening, or stop."""
        if self.live is not None:
            self.live.finish("shortcut")
            self.say("sleep", "سكّرت السماع", 2)
        elif self.paused:
            self.say("paused", f"المايك مسكّر عليّ. اكبس {self.cfg.mute_hotkey} أول", 3)
        else:
            if get_key():
                self._spawn(self.converse(self.count))
            else:
                self.awake_until = time.monotonic() + FOLLOW_UP_S
                self.say("live", "تفضّل…", FOLLOW_UP_S)

    # ---- doing -------------------------------------------------------------

    def _conversation(self, key: str, first: list[np.ndarray] | None = None) -> Conversation:
        if self.agent is None or self.agent.key != key:
            self.agent = Agent(self.cfg, key, self.ctl, lambda st, t: self.say(st, t, None), self.mark, base_url=self.agent_url, live_url=self.live_url)
        self.ctl.reset_stop()
        return Conversation(self.cfg, key, self.ctl, self.agent, self.say, self.chime, base_url=self.speech_url, first=first,
                            listen=lambda pcm: self.loop.run_in_executor(self.ears, self.stt.text, pcm, ""))

    async def converse(self, start: int) -> None:
        """Listen from chunk `start` on, so nothing said meanwhile is lost."""
        key = get_key()
        if self.live is not None or not key:
            return
        self.speaker.play(WAKE_CHIME)
        c = self.live = self._conversation(key, [chunk for n, chunk in self.recent if n > start])
        self.recent.clear()
        self.say("live", "بسمعك…", None)
        try:
            await c.run()
            self.say("sleep", "", 0.1)
        except Exception as exc:
            from freefall.redact import redact

            while isinstance(exc, ExceptionGroup):
                exc = exc.exceptions[0]
            why = redact(str(exc) or type(exc).__name__, (key,))
            log.warning("conversation failed: %s", why)
            self.chime(False)
            self.say("error", explain(why), 9)
        finally:
            self.live = None
            self.checked = False
            self.seg.reset()

    async def handle(self, text: str) -> None:
        """A typed request, done the same way as a spoken one."""
        key = get_key()
        if not key:
            await self._local_only(text)
            return
        await self._conversation(key).run_text(text)

    async def _local_only(self, phrase: str) -> None:
        """Without a key: single clear commands."""
        self.ctl.reset_stop()
        self.ctl.request = phrase
        if not phrase:
            self.speaker.play(WAKE_CHIME)
            self.awake_until = time.monotonic() + FOLLOW_UP_S
            self.say("live", "تفضّل…", FOLLOW_UP_S)
            return
        it = match(phrase)
        try:
            if it is None or it.kind == "dictate":
                raise Refused("needs a key")
            await run_intent(self.ctl, it)
            self.chime(True)
            self.say("sleep", "تم", 2)
        except NotShown:
            self.chime(False)
            self.say("error", "لسا بفتح، ما طلعت نافذته بعد", 5)
        except Refused as exc:
            log.info("without a key: %s", exc)
            self.chime(False)
            self.say("error", "هاي بدها مفتاح Gemini. افتح الإعدادات من الأيقونة جنب الساعة.", 7)


_ACTS = {"sound": "بغيّر الصوت…", "video": "بيوتيوب…", "open": "بفتح…", "minimize": "بنزّله…", "close_window": "بسكّر…", "search": "ببحث…",
         "click": "بكبس…", "type_text": "بكتب…", "press": "بكبس…", "scroll": "بنزّل…", "draw_picture": "برسم…", "draw_shapes": "برسم…", "point": "بأشّرلك…", "wait": "بستنى…"}


def explain(why: str) -> str:
    w = why.lower()
    if "api key" in w or "401" in w or "403" in w or "unauthenticated" in w or "permission" in w:
        return "Gemini رفض المفتاح. راجعه من الإعدادات."
    if "quota" in w or "429" in w or "exhausted" in w:
        return "خلص حد الاستخدام على مفتاح Gemini. جرّب بعد دقيقة أو فعّل الدفع."
    if "503" in w or "unavailable" in w:
        return "خوادم جوجل مشغولة هسا. جرّب بعد شوي."
    if "timeout" in w or "getaddrinfo" in w or "connect" in w or "network" in w:
        return "ما قدرت أوصل لـ Gemini. افحص الإنترنت."
    return f"صار خطأ: {why[:120]}"
