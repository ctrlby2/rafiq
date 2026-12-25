"""Act on the computer: every action passes the safety gate and Esc-Esc stops it."""

from __future__ import annotations

import asyncio
import logging
import re
import time
from typing import Awaitable, Callable

from freefall.act.events import OSEvent
from freefall.act.executor import Executor
from freefall.act.interrupt import UserInputMonitor
from freefall.act.windows import WindowsBackend
from freefall.capture.displays import pick_display
from freefall.clock import SessionClock
from freefall.commands import Command, parse_line, quote
from freefall.safety import KillSwitch, SafetyGate
from freefall.types import Frame

from .hotkey import MODIFIERS, held
from . import apps, drawing, front
from .rules import chat_window, must_ask
from .text import norm, skeleton
from .windows_ui import BROWSERS, TEXT_ROLES, Controls, Screen, control_at, foreground, owner, match_control, summary, window_exe, window_rect, window_title

log = logging.getLogger("rafiq.control")
# Text typed here runs programs, so every line and Return asks first.
TERMINALS = {"cmd.exe", "powershell.exe", "pwsh.exe", "windowsterminal.exe", "conhost.exe", "openconsole.exe", "wsl.exe", "bash.exe",
             "mintty.exe", "powershell_ise.exe", "regedit.exe", "wt.exe"}
# Return in these starts a new line; it sends nothing.
EDITORS = {"notepad.exe", "winword.exe", "wordpad.exe", "write.exe", "mspaint.exe"}

Confirm = Callable[[str], Awaitable[bool]]


_MAP = re.compile(r"^(?:map|world map|google maps?|الخريطه|خريطه)(?:\W.*)?$")


class Refused(RuntimeError):
    """The action did not run; the message says why, for the model."""


class NotShown(Refused):
    """It was started, but its window is not in front of the user."""


SEND_IT = "أبعثها؟"


def named(name: str, title: str, first: int = 99) -> bool:
    """A title that names this person: "سمير" also in "@SAMIR - Discord"."""
    words = [w for w in re.split(r"[\W_\d]+", norm(title)) if w][:first]
    want = [w for w in norm(name).split() if w]
    if not want or not words:
        return False
    sounds = [skeleton(w) for w in words]
    return all(w in words or len(skeleton(w)) >= 2 and skeleton(w) in sounds for w in want)


def main_field(controls: list[dict]) -> dict | None:
    """Where a message is written: a named message field, else the lowest
    text field that is not a search box or the address bar."""
    found = [c for c in controls if c["role"] in TEXT_ROLES and c["role"] != "AXComboBox" and not c["password"] and not c["off"] and c["id"] != "RootWebArea"
             and "Omnibox" not in c["cls"] and c["w"] >= 120 and c["h"] >= 12]
    named = [c for c in found if re.search(r"(?i)message|prompt|reply|write|chat|ask|رسال|اكتب|محادث", c["title"])]
    pool = named or [c for c in found if c["role"] != "AXSearchField"] or found
    return max(pool, key=lambda c: c["y"], default=None)


LINE_STEP = 0.001  # between the points of a line; what goes wrong is found and drawn again


class Controller:
    def __init__(self, confirm: Confirm, on_stop: Callable[[], None] | None = None):
        self.confirm_user = confirm
        self.screen, self.controls = Screen(), Controls()
        self.kill = KillSwitch()
        self.backend = WindowsBackend()
        self.exec = Executor(self.backend, SessionClock(), self.kill, live=True)
        self.exec.user_event_count = lambda: self.user_presses
        self.gate = SafetyGate(None, live=True, confirm=self._gate_confirm, platform="windows")
        self.user_presses = 0
        self.not_a_takeover: tuple[int, int] | None = None  # the shortcut that only shuts the microphone
        self.eye = Screen(1024)  # a smaller picture is decided on two to three times faster
        self._small = None
        self.last_frame: Frame | None = None  # what the points of a click refer to
        self.request = ""  # the user's own last words: context for the risk check
        self._what = ""
        self.lock = asyncio.Lock()  # one action at a time, a confirmation included
        self.monitor = UserInputMonitor(self.kill, self._on_input, on_stop)

    def start(self) -> None:
        self.monitor.start()
        if self.monitor.error:
            raise RuntimeError(self.monitor.error)  # no Esc-Esc stop, so no control

    def close(self) -> None:
        self.exec.release_all()
        self.monitor.stop()

    def _on_input(self, kind, _key, _at) -> None:
        if kind == "key_down" and (_key in MODIFIERS or self.not_a_takeover and _key == self.not_a_takeover[1] and held() == self.not_a_takeover[0]):
            return  # ctrl or shift alone does nothing yet, but see _hands_off
        if kind in ("key_down", "mouse_down"):
            self.user_presses += 1

    def reset_stop(self) -> None:
        """A new request after Esc-Esc."""
        self.kill._stopped.clear()
        self.kill.reason = None

    def _hands_off(self) -> None:
        """With ctrl or alt held down by the user, typed letters would be shortcuts."""
        end = time.monotonic() + 2.0
        while held():
            if time.monotonic() > end:
                raise Refused("the user took over the mouse or keyboard; ask before you continue")
            time.sleep(0.03)

    def _check_running(self, presses: int) -> None:
        if self.kill.stopped:
            raise Refused("the user stopped everything with Esc twice")
        if self.user_presses != presses:
            raise Refused("the user took over the mouse or keyboard; ask before you continue")

    def takeover(self) -> None:
        """Stop the action that is running now, as a key press by the user does."""
        self.user_presses += 1

    async def _confirmed(self, what: str) -> bool:
        before = self.user_presses
        ok = await self.confirm_user(what)
        self.user_presses = before  # the click that answered is not a takeover
        return ok

    async def _gate_confirm(self, cmd: Command, verdict) -> bool:
        return True  # when to ask is decided in rules.py; the gate only forbids

    async def _ask(self, what: str) -> None:
        if not await self._confirmed(what):
            raise Refused("the user did not approve this action")

    async def _do(self, line: str, frame: Frame | None = None, targets: list[dict] = (), what: str = "",
                  glide: tuple[float, float] | None = None) -> None:
        cmd = parse_line(line, width=frame.width, height=frame.height) if frame else parse_line(line)
        if not isinstance(cmd, Command):
            raise Refused(f"invalid command: {getattr(cmd, 'reason', line)}")
        self._what = what or line
        exe = window_exe(foreground())
        if exe in TERMINALS and cmd.verb in ("type", "press"):
            v = self.gate.rule_check(cmd)
            if v is not None and v.action == "deny":
                raise Refused(v.reason)
            await self._ask(f"{self._what} (داخل {window_title(foreground())})")
        else:
            front = foreground()
            v = self.gate.rule_check(cmd)
            if v is not None and v.action == "deny":
                raise Refused(v.reason)
            if exe not in EDITORS and must_ask(cmd.verb, list(cmd.args.get("keys") or []), list(targets), exe, window_title(front), self.request):
                await self._ask(self._what)
                if foreground() != front:
                    raise Refused("another window came to the front; look at the screen again")
        if self.kill.stopped:
            raise Refused("the user stopped everything with Esc twice")
        if glide:  # only once it is allowed: hovering can already do things
            front_now = foreground()
            await asyncio.to_thread(self._glide, *glide)
            if self.kill.stopped or foreground() != front_now:
                raise Refused("stopped, or another window came to the front")
        if held():
            await asyncio.to_thread(self._hands_off)
        # Typing is paced and blocks, so it runs off the audio loop.
        res = await asyncio.to_thread(lambda: asyncio.run(self.exec.execute(cmd, frame)))
        if res.error:
            raise Refused(res.error)

    # ---- actions the model and the instant commands use -------------------

    async def open(self, name: str) -> str:
        t = await asyncio.to_thread(apps.resolve, name)
        if t is None:
            raise Refused(f"no installed app or known site called {name!r}; use web_search or give a full address")
        async with self.lock:
            if t.kind == "site" and await self._find_tab(apps.tab_name(t.value)):
                return f"switched to the open tab of {t.name}"
            await self._show(t)
        return f"{t.name} is in front of the user; window: {window_title(foreground())}"

    async def _show(self, t: apps.Target) -> int:
        """Switch to the program's window, or start it and wait for one, and
        return only when the user has it in front."""
        def mine() -> list[front.Window]:
            if t.kind == "site":
                return [w for w in front.windows() if w.exe == browser]
            return [w for w in front.windows() if front.belongs(w, t.name, t.folder)]

        browser = await asyncio.to_thread(front.default_browser) if t.kind == "site" else ""
        began = time.monotonic()
        seen = {w.hwnd for w in await asyncio.to_thread(front.windows)}
        if t.kind != "site":
            if (open_now := await asyncio.to_thread(mine)) and await asyncio.to_thread(front.bring, open_now[0].hwnd):
                return open_now[0].hwnd
        await asyncio.to_thread(apps.open_target, t)
        if t.kind == "site":
            await asyncio.sleep(0.4)  # the browser picks the window for the new tab
        limit = 40 if t.kind == "game" else 20
        while (waited := time.monotonic() - began) < limit:
            if self.kill.stopped:
                raise Refused("the user stopped everything with Esc twice")
            found = await asyncio.to_thread(mine)
            if not found and t.kind == "app" and waited > 2:  # a window under another name
                found = [w for w in await asyncio.to_thread(front.windows) if w.hwnd not in seen]
            # A splash screen comes first: wait for the real window.
            pick = next((w for w in found if w.big), found[0] if found and waited > 8 else None)
            if pick and await asyncio.to_thread(front.bring, pick.hwnd):
                if t.kind == "site":
                    return pick.hwnd
                # While it starts, a program may swap its window or lose the front.
                await asyncio.sleep(0.8)
                if front.is_front(pick.hwnd):
                    return pick.hwnd
            await asyncio.sleep(0.25)
        raise NotShown(f"{t.name} was started but its window is not in front yet; look at the screen, and do not say it is open")

    async def _windows_of(self, name: str) -> list[front.Window]:
        if not name:
            f = foreground()
            return [w for w in await asyncio.to_thread(front.windows) if w.hwnd == f]
        t = await asyncio.to_thread(apps.resolve, name)
        if t is None:
            raise Refused(f"no program called {name!r}")
        if t.kind == "site":
            raise Refused("that is a web page, not a program")
        return [w for w in await asyncio.to_thread(front.windows) if front.belongs(w, t.name, t.folder)]

    async def minimize(self, name: str = "") -> str:
        async with self.lock:
            found = await self._windows_of(name)
            if not found:
                raise Refused("it has no open window")
            for w in found:
                front.minimize(w.hwnd)
            await asyncio.sleep(0.3)
        return f"minimised; front window: {window_title(foreground())}"

    async def close_window(self, name: str = "") -> str:
        """Closes at once. A program with unsaved work asks about it by itself."""
        t = await asyncio.to_thread(apps.resolve, name) if name else None
        async with self.lock:
            if t is not None and t.kind == "site":
                return await self._close_tab(t)
            found = await self._windows_of(name)
            if not found:
                raise Refused("it has no open window")
            front.ask_to_close(found[0].hwnd)
            for _ in range(12):
                await asyncio.sleep(0.25)
                if not any(w.hwnd == found[0].hwnd for w in await asyncio.to_thread(front.windows)):
                    return "closed"
            await asyncio.to_thread(front.bring, found[0].hwnd)
        raise NotShown("it is still open; it may be asking the user about unsaved work")

    async def _close_tab(self, t: apps.Target) -> str:
        """The tab of a site, not the browser around it."""
        hwnd = await self._find_tab(apps.tab_name(t.value))
        if not hwnd and "google.com" in t.value:  # "سكر جوجل" is said of the page in front
            f = owner(foreground())
            hwnd = f if window_exe(f) in BROWSERS else 0
        if not hwnd or owner(foreground()) != hwnd:
            raise Refused(f"{t.name} is not open in a tab")
        self.backend.post(OSEvent("key_down", key="control"))
        try:
            await asyncio.to_thread(self._tap, "w")
        finally:
            self.backend.post(OSEvent("key_up", key="control"))
        await asyncio.sleep(0.3)
        return f"closed the tab of {t.name}"

    # ---- the chat with someone ---------------------------------------------

    def in_chat(self) -> bool:
        f = owner(foreground())
        return chat_window(window_exe(f), window_title(f))

    def chat_is(self, name: str) -> bool:
        """The chat with this person is the one in front: chat programs name it
        in the window title or in the message field."""
        if named(name, window_title(owner(foreground()))):
            return True
        c = main_field(self.controls.tree())
        return c is not None and named(name, c["title"])

    async def open_chat(self, name: str) -> bool:
        """Brings up the chat with someone from the list that is on the screen.
        False when it is not there; nothing is written then."""
        for n in range(6):  # a program that just came forward lists its parts late
            if await asyncio.to_thread(self.chat_is, name):
                return True
            tree = await asyncio.to_thread(self.controls.tree)
            found = [c for c in tree if c["role"] not in TEXT_ROLES and not c["off"] and c["w"] >= 24 and c["h"] >= 14 and len(c["title"].split()) <= 12 and named(name, c["title"], 3)]
            if found:
                async with self.lock:
                    # the left list first, not a mention inside a chat
                    c = min(found, key=lambda c: (len(c["title"].split()) > 4, c["x"] // 200, c["y"]))
                    x, y = c["x"] + c["w"] / 2, c["y"] + c["h"] / 2
                    frame, px, py = self._frame_for(x, y)
                    await self._do(f"click {px} {py}", frame, [c], f"فتح محادثة {name}", glide=(x, y))
                for _ in range(12):
                    await asyncio.sleep(0.2)
                    if await asyncio.to_thread(self.chat_is, name):
                        return True
                return False
            if n >= 2 and len(tree) > 40:
                return False
            await asyncio.sleep(0.4)
        return False

    async def _find_tab(self, name: str) -> int:
        """The browser window that shows a site, brought forward with its tab
        selected; 0 when no open tab has it."""
        found = [w for w in await asyncio.to_thread(front.windows) if w.exe in BROWSERS]
        for w in found:
            if name in w.title:
                return w.hwnd if await asyncio.to_thread(front.bring, w.hwnd) else 0
        for w in found:
            if await asyncio.to_thread(self.controls.select_tab, w.hwnd, name):
                if await asyncio.to_thread(front.bring, w.hwnd):
                    for _ in range(12):
                        await asyncio.sleep(0.1)
                        if name in window_title(w.hwnd):
                            return w.hwnd
        return 0

    async def search(self, query: str, where: str = "") -> str:
        """where: youtube, web, or "" for the site in front. Uses the tab that is
        open; a new tab only when that would replace another page."""
        async with self.lock:
            f = owner(foreground())
            in_browser, title = window_exe(f) in BROWSERS, window_title(f)
            if where == "youtube" or (not where and in_browser and "YouTube" in title):
                hwnd = await self._find_tab("YouTube")
                if hwnd and await asyncio.to_thread(self.controls.focus_search, hwnd):
                    await self._keys("press ctrl+a", "البحث")
                    before = window_title(hwnd)
                    await self._write_and_enter(query)
                    await self._page_changed(hwnd, before, query)
                    return f"searched YouTube for {query} in the same tab"
                if hwnd:
                    await self._address(apps.search_url(query, "youtube"))
                    return f"searched YouTube for {query} in the same tab"
                await self._show(apps.Target("site", "YouTube", apps.search_url(query, "youtube")))
                return f"opened YouTube with a search for {query}"
            if in_browser:
                if not re.search(r"(?i)new tab|google search|brave search|bing|duckduckgo|علامة تبويب جديدة|بحث google|^google -", title):
                    await self._keys("press ctrl+t", "تاب جديد للبحث")
                    await asyncio.sleep(0.4)
                before = window_title(f)
                await self._address(query)
                await self._page_changed(f, before, query)
            else:
                await self._show(apps.Target("site", "web", apps.search_url(query)))
            return f"searched the web for {query}"

    async def _page_changed(self, hwnd: int, before: str, query: str) -> None:
        """A search is reported as done only when the page shows it."""
        if query in before:
            return
        for _ in range(40):
            if window_title(hwnd) != before:
                return
            await asyncio.sleep(0.1)
        raise Refused("typed the search, but the page did not change; look at the screen")

    async def _keys(self, line: str, what: str) -> None:
        """A shortcut or text, with the focused control for the safety check to judge."""
        focus = None
        for _ in range(4):  # a page that just came forward answers late
            if focus := await asyncio.to_thread(self.controls.focused):
                break
            await asyncio.sleep(0.2)
        await self._do(line, targets=[focus] if focus else [], what=what)

    async def _address(self, text: str) -> None:
        await self._keys("press ctrl+l", "شريط العنوان")
        await asyncio.sleep(0.15)
        await self._write_and_enter(text, True)

    async def _write_and_enter(self, text: str, address: bool = False) -> None:
        presses = self.user_presses
        await self._keys("type " + quote(text), f"كتابة: {text[:120]}")
        self._check_running(presses)
        if address:
            await asyncio.to_thread(self._tap, "forwarddelete")  # what the browser completed by itself
        await asyncio.to_thread(self._tap, "return")  # a search box or the address bar, chosen above

    async def look(self) -> dict:
        hwnd = foreground()
        tree = await asyncio.to_thread(self.controls.tree, hwnd)
        return {"window": window_title(hwnd), "program": window_exe(hwnd), "controls": summary(tree)}

    def where(self) -> str:
        hwnd = foreground()
        return f"Front window: {window_title(hwnd)[:150]} ({window_exe(hwnd)})"

    async def names(self, most: int = 60) -> list[str]:
        """What can be read and pressed in the front window, with its centre in
        the numbers the model uses: it reads names well and guesses places badly."""
        try:
            tree = await asyncio.wait_for(asyncio.to_thread(self.controls.tree), 1.2)
        except TimeoutError:
            return []
        d = self.last_frame.display if self.last_frame is not None else pick_display(1)
        page = max((c for c in tree if c["id"] == "RootWebArea"), key=lambda c: c["w"] * c["h"], default=None)
        out = []
        for c in tree:
            name = re.sub(r"\s+", " ", c["title"]).strip()[:70]
            x, y = c["x"] + c["w"] / 2, c["y"] + c["h"] / 2
            if not name or c["off"] or c["password"] or c is page or c["id"] == "RootWebArea" or not (d.x <= x < d.x + d.width_pt and d.y <= y < d.y + d.height_pt):
                continue
            outside = page is not None and not (page["x"] <= x <= page["x"] + page["w"] and page["y"] <= y <= page["y"] + page["h"])
            plain = c["role"] in ("AXStaticText", "AXImage", "AXRow", "AXCell")
            out.append((outside, plain, y, x, f'{c["role"][2:]} "{name}" {round((x - d.x) * 1000 / d.width_pt)},{round((y - d.y) * 1000 / d.height_pt)}'))
        best = sorted(out)[:most]  # when there are too many: the page before the browser, buttons before text
        return list(dict.fromkeys(t[-1] for t in sorted(best, key=lambda t: t[2:4])))

    def _look_once(self) -> tuple[Frame, float]:
        """A picture, and how much of the screen differs from the one before (percent)."""
        from io import BytesIO

        from PIL import Image, ImageChops

        frame = self.eye.grab(68)
        small = Image.open(BytesIO(frame.jpeg)).convert("L").resize((128, 72))
        old, self._small = self._small, small
        if old is None:
            return frame, 100.0
        moved = ImageChops.difference(small, old).point(lambda v: 255 if v > 12 else 0)
        return frame, moved.histogram()[255] * 100 / (128 * 72)

    async def glance(self, settle: bool = False) -> tuple[bytes, float]:
        """The screen now; with `settle`, once it has stopped changing. A video
        never stops, so the wait is short."""
        most = 0.0
        if settle:
            await asyncio.sleep(0.15)
        for _ in range(8 if settle else 1):
            frame, changed = await asyncio.to_thread(self._look_once)
            most = max(most, changed)
            if changed < 1.5:
                break
            if settle:
                await asyncio.sleep(0.12)
        self.last_frame = frame
        return frame.jpeg, most

    def screen_point(self, at: tuple[float, float]) -> tuple[float, float]:
        """A point of the last picture (0 to 1000) on the screen."""
        d = self.last_frame.display if self.last_frame is not None else pick_display(1)
        x, y = (max(0.0, min(999.0, v)) for v in at)
        return d.x + x * d.width_pt / 1000, d.y + y * d.height_pt / 1000

    async def _locate(self, target: str, at: tuple[float, float] | None = None) -> tuple[float, float, list[dict]]:
        if at is not None and self.last_frame is not None:
            # What is really under the point, without reading the whole window.
            x, y = self.screen_point(at)
            c = await asyncio.to_thread(self.controls.under, x, y)
            if c and match_control(target, [c]):
                return x, y, [c]
        tree = await asyncio.to_thread(self.controls.tree)
        if c := match_control(target, tree):
            return c["x"] + c["w"] / 2, c["y"] + c["h"] / 2, [c]
        if at is not None and self.last_frame is not None:
            x, y = self.screen_point(at)
            real = control_at(x, y, tree)
            return x, y, [c for c in (real, {"role": "AXButton", "title": target, "x": x, "y": y, "w": 1, "h": 1}) if c]
        raise Refused(f"cannot find {target!r} on the screen")

    def _frame_for(self, x: float, y: float) -> tuple[Frame, int, int]:
        """A frame in real pixels, so a point is not rounded to the small picture."""
        from freefall.capture.displays import display_at

        d = display_at(x, y) or pick_display(1)
        return Frame(b"", int(d.width_pt), int(d.height_pt), time.monotonic(), 0, d), int(x - d.x), int(y - d.y)

    async def click(self, target: str, button: str = "left", double: bool = False, at: tuple[float, float] | None = None) -> str:
        async with self.lock:
            return await self._click(target, button, double, at)

    async def _click(self, target: str, button: str = "left", double: bool = False, at: tuple[float, float] | None = None) -> str:
        presses = self.user_presses
        x, y, on = await self._locate(target, at)
        self._check_running(presses)
        frame, px, py = self._frame_for(x, y)
        line = f"double {px} {py}" if double else f"click {px} {py}" + (" right" if button == "right" else "")
        await self._do(line, frame, on, f"الضغط على «{on[0]['title'] or target}»", glide=(x, y))
        await asyncio.sleep(0.12)
        c = on[0]
        if not match_control(target, [c]) and (c["id"] == "RootWebArea" or c["w"] * c["h"] > 250_000):
            # A picture or map has no names, so this can be right, but it is no proof.
            return f"clicked a bare spot of the page: no control named {target!r} is there; front window: {window_title(foreground())}"
        return f"clicked {c['title'] or target}; front window: {window_title(foreground())}"

    def _glide(self, x: float, y: float) -> None:
        """Move the pointer there in sight of the user, not in one jump."""
        import ctypes
        from ctypes import wintypes

        p = wintypes.POINT()
        ctypes.windll.user32.GetCursorPos(ctypes.byref(p))
        for i in range(1, 10):
            k = i / 9
            k = k * k * (3 - 2 * k)
            self.backend.post(OSEvent("mouse_move", p.x + (x - p.x) * k, p.y + (y - p.y) * k))
            time.sleep(0.014)

    # ---- writing while the user talks --------------------------------------

    async def can_dictate(self) -> int:
        """The window the words will go to, or why they cannot."""
        hwnd = foreground()
        exe = window_exe(hwnd)
        if exe in TERMINALS:
            raise Refused("no dictation in a terminal: its text runs programs")
        f = await asyncio.to_thread(self.controls.focused)
        if f and f["password"]:
            raise Refused("this is a password field")
        if exe not in EDITORS and (not f or f["role"] not in TEXT_ROLES or f["id"] == "RootWebArea"):
            raise Refused("no text field")
        self._sentence_presses = self.user_presses
        return hwnd

    async def ready_to_write(self) -> int:
        """The window to write in, with the cursor in a text field: the one that
        has it, else the window's message field, which is clicked."""
        clicks = 0
        for _ in range(14):
            try:
                return await self.can_dictate()
            except Refused as exc:
                if "no text field" not in str(exc):
                    raise
            c = main_field(await asyncio.to_thread(self.controls.tree))
            if c and clicks < 2:
                clicks += 1
                async with self.lock:
                    x, y = c["x"] + c["w"] / 2, c["y"] + c["h"] / 2
                    frame, px, py = self._frame_for(x, y)
                    await self._do(f"click {px} {py}", frame, [c], f"الضغط على «{c['title']}»", glide=(x, y))
            await asyncio.sleep(0.3)
        raise Refused("no text field")

    async def send_now(self, to: str = "") -> None:
        """Always asks: it reaches someone else and cannot be taken back."""
        async with self.lock:
            front = foreground()
            await self._ask(f"أبعثها لـ{to}؟" if to else SEND_IT)
            if foreground() != front or self.kill.stopped:
                raise Refused("another window came to the front")
            await asyncio.to_thread(self._tap, "return")

    def dictation_sentence(self) -> None:
        self._sentence_presses = self.user_presses

    async def dictate(self, back: int, add: str, window: int) -> bool:
        """Delete the last `back` characters, which this program typed, and type
        `add`. False when the user clicked or typed during the sentence: the
        cursor may be elsewhere, so nothing is deleted or written."""
        if not back and not add:
            return True
        async with self.lock:
            if self.kill.stopped:
                raise Refused("the user stopped everything with Esc twice")
            if foreground() != window:
                raise Refused("another window came to the front")
            if self.user_presses != self._sentence_presses:
                return False
            f = await asyncio.to_thread(self.controls.focused)
            if f and f["password"]:
                raise Refused("this is a password field")
            if back:
                await asyncio.to_thread(self._tap, "delete", back)  # this name is the Backspace key
            if add:
                await self._do("type " + quote(add), targets=[f] if f else [], what=f"كتابة: {add[:120]}")
            return True

    def _tap(self, key_name: str, times: int = 1, shift: bool = False) -> None:
        self._hands_off()
        if shift:
            self.backend.post(OSEvent("key_down", key="shift"))
        try:
            for _ in range(times):
                for kind in ("key_down", "key_up"):
                    self.backend.post(OSEvent(kind, key=key_name))
                time.sleep(0.012)
        finally:
            if shift:
                self.backend.post(OSEvent("key_up", key="shift"))

    async def type_text(self, text: str, into: str = "", enter: bool = False, at: tuple[float, float] | None = None) -> str:
        async with self.lock:
            if into:
                await self._click(into, at=at)
            presses = self.user_presses
            focus = await asyncio.to_thread(self.controls.focused)
            if focus and focus["password"]:
                raise Refused("this is a password field: the user types passwords, never you")
            limit, exe = self.backend.max_type_chars, window_exe(foreground())
            # A line break sends the message in a chat, so there it is shift+enter.
            soft = exe not in EDITORS and exe not in TERMINALS
            if soft and (focus is None or focus["role"] not in ("AXTextArea", "AXTextField")):
                text = re.sub(r"\s*[\r\n]+\s*", " ", text)
            for n, line in enumerate(re.split(r"\r?\n", text) if soft else [text]):
                if n:
                    self._check_running(presses)
                    await asyncio.to_thread(self._tap, "return", 1, True)
                for i in range(0, len(line), limit):
                    self._check_running(presses)
                    await self._do("type " + quote(line[i : i + limit]), targets=[focus] if focus else [], what=f"كتابة: {line[:120]}")
            if enter:
                self._check_running(presses)
                await self._enter()
            return "typed" + (" and pressed enter" if enter else "")

    async def _enter(self) -> None:
        focus = await asyncio.to_thread(self.controls.focused)
        await self._do("press enter", targets=[focus] if focus else [], what=SEND_IT)

    async def press(self, keys: str) -> str:
        async with self.lock:
            focus = await asyncio.to_thread(self.controls.focused)
            await self._do(f"press {keys}", targets=[focus] if focus else [], what=f"ضغط {keys}")
            await asyncio.sleep(0.2)
            return f"pressed {keys}"

    async def drag(self, a: tuple[float, float], b: tuple[float, float]) -> str:
        async with self.lock:
            (x1, y1), (x2, y2) = self.screen_point(a), self.screen_point(b)
            frame, px, py = self._frame_for(x1, y1)
            d = frame.display
            qx, qy = (int(max(0, min(n - 1, v))) for v, n in ((x2 - d.x, d.width_pt), (y2 - d.y, d.height_pt)))
            under = await asyncio.to_thread(self.controls.under, x1, y1)
            await self._do(f"drag {px} {py} {qx} {qy}", frame, [under] if under else [], "سحب بالماوس", glide=(x1, y1))
            await asyncio.sleep(0.15)
            return "dragged"

    async def scroll(self, direction: str, amount: int = 3, at: tuple[float, float] | None = None) -> str:
        async with self.lock:
            x1, y1, x2, y2 = window_rect(foreground())
            frame, px, py = self._frame_for(*(self.screen_point(at) if at else ((x1 + x2) / 2, (y1 + y2) / 2)))
            n = max(1, min(int(amount), 20)) * 120
            dx, dy = {"up": (0, -n), "down": (0, n), "left": (-n, 0), "right": (n, 0)}[direction]
            await self._do(f"scroll {px} {py} {dx} {dy}", frame)
            return f"scrolled {direction}"

    # ---- a place on a map --------------------------------------------------

    def _map_box(self) -> tuple[float, float, float, float] | None:
        """The map in the front window: the smallest thing that is called one."""
        d = pick_display(1)
        tree = self.controls.tree()
        found = [c for c in tree if (_MAP.match(norm(c["title"])) or c["id"] == "map") and not c["off"] and c["w"] >= 100 and c["h"] >= 80
                 and c["id"] != "RootWebArea" and d.x <= c["x"] and c["x"] + c["w"] <= d.x + d.width_pt + 2]
        c = min(found, key=lambda c: c["w"] * c["h"], default=None)
        if c is None:  # not every page names its map: the coasts tell whether it is one
            c = max((c for c in tree if c["id"] == "RootWebArea" and c["w"] >= 100 and c["h"] >= 80), key=lambda c: c["w"] * c["h"], default=None)
        return (c["x"], c["y"], c["x"] + c["w"], c["y"] + c["h"]) if c else None

    @staticmethod
    def _map_picture(box: tuple[float, float, float, float]):
        import numpy as np
        from PIL import ImageGrab

        return np.asarray(ImageGrab.grab(bbox=tuple(int(v) for v in box), all_screens=True).convert("RGB"))

    def _fit_map(self, box: tuple[float, float, float, float]):
        from . import maps

        return maps.fit(self._map_picture(box))

    async def _zoom_map(self, x: float, y: float, steps: int) -> None:
        """Steps in (or out, when negative) with the mouse at a point of the screen."""
        frame, px, py = self._frame_for(x, y)
        for _ in range(abs(steps)):
            await self._do(f"scroll {px} {py} 0 {-120 if steps > 0 else 240}", frame)
            await asyncio.sleep(0.16)

    async def page(self) -> tuple[list[dict], str]:
        """The controls of the front window and the address of its page."""
        hwnd = foreground()
        return await asyncio.to_thread(self.controls.tree, hwnd), await asyncio.to_thread(self.controls.address, hwnd)

    def check(self, presses: int) -> None:
        """Raises when the user stopped everything or took the mouse or keyboard."""
        self._check_running(presses)

    async def click_at(self, c: dict) -> str:
        """Click a control that was found on the page a moment ago."""
        async with self.lock:
            presses, x, y = self.user_presses, c["x"] + c["w"] / 2, c["y"] + c["h"] / 2
            frame, px, py = self._frame_for(x, y)
            self._check_running(presses)
            await self._do(f"click {px} {py}", frame, [c], f"الضغط على «{c['title']}»", glide=(x, y))
            await asyncio.sleep(0.15)
            return f"clicked {c['title']}"

    async def open_beside(self, url: str) -> None:
        """Open a page in a new tab of the browser in front."""
        async with self.lock:
            await self._keys("press ctrl+t", "لسان جديد")
            await asyncio.sleep(0.6)
            await self._address(url)

    async def zoom_map_out(self) -> None:
        async with self.lock:
            box = await asyncio.to_thread(self._map_box)
            if box is None:
                raise Refused("no map is open in the front window")
            frame, px, py = self._frame_for((box[0] + box[2]) / 2, (box[1] + box[3]) / 2)
            for _ in range(6):
                await self._do(f"scroll {px} {py} 0 240", frame)
                await asyncio.sleep(0.25)
            await asyncio.sleep(0.6)

    async def _closer_on_map(self, box: tuple, fit, lat: float, lon: float, x: float, y: float, presses: int):
        """Zoom in on the place: on a map of the whole world one pixel is 40 km.
        It stays under the mouse, and what the mouse is off by a part of a pixel
        is made good after each step."""
        from . import maps

        wide, high = box[2] - box[0], box[3] - box[1]
        still = 0
        while fit.world < 12000 and still < 2:
            self._check_running(presses)
            at = (min(wide - 2, max(1, round(x))), min(high - 2, max(1, round(y))))
            await asyncio.to_thread(self._glide, box[0] + at[0], box[1] + at[1])
            await asyncio.sleep(0.12)
            before = await asyncio.to_thread(self._map_picture, box)
            await self._zoom_map(box[0] + at[0], box[1] + at[1], 1)
            await asyncio.sleep(0.6)
            after = await asyncio.to_thread(self._map_picture, box)
            steps = await asyncio.to_thread(maps.zoomed, before, after, at)
            if steps is None:  # half drawn: once more, then it is no use
                await asyncio.sleep(0.7)
                after = await asyncio.to_thread(self._map_picture, box)
                steps = await asyncio.to_thread(maps.zoomed, before, after, at)
            if steps is None:
                raise Refused("the coasts on this map could not be recognised after zooming in: zoom it out, then try again")
            if not steps:
                still += 1
                continue
            fit = await asyncio.to_thread(maps.closer, after, fit, at, steps)
            x, y = fit.spot(lat, lon)
            x = min((x + k * fit.world for k in (-1, 0, 1)), key=lambda v: abs(v - at[0]))
        return fit, x, y

    async def pin(self, place: str, lat: float, lon: float) -> str:
        """Click a place, given by its coordinates, on the map in front."""
        if not (-85 <= lat <= 85 and -180 <= lon <= 180):
            raise Refused("lat is -85 to 85 and lon is -180 to 180")
        async with self.lock:
            presses = self.user_presses
            box = await asyncio.to_thread(self._map_box)
            if box is None:
                raise Refused("no map is open in the front window; open it first, or click the place yourself")
            # A small map often grows when the mouse comes near.
            self._check_running(presses)
            await asyncio.to_thread(self._glide, (box[0] + box[2]) / 2, (box[1] + box[3]) / 2)
            for _ in range(4):
                await asyncio.sleep(0.35)
                now = await asyncio.to_thread(self._map_box) or box
                same, box = now == box, now
                if same:
                    break
            box = tuple(int(v) for v in box)
            wide, high = box[2] - box[0], box[3] - box[1]
            # The last pin left it zoomed in, where a coast can look like another one.
            await self._zoom_map(box[0] + wide / 2, box[1] + high / 2, -6)
            await asyncio.sleep(0.5)
            for tries in range(4):
                fit = await asyncio.to_thread(self._fit_map, box)
                if fit is None:
                    raise Refused("the coasts on this map could not be recognised: zoom it out with scroll down over it until whole continents show, then try again")
                x, y = fit.spot(lat, lon)
                x = min((x + k * fit.world for k in (-1, 0, 1)), key=lambda v: abs(v - wide / 2))  # the world goes round
                edge = min(30.0, wide / 8, high / 8)
                if edge <= x <= wide - edge and edge <= y <= high - edge:
                    break
                if tries == 3:
                    raise Refused("that place could not be brought into view: zoom the map out, then try again")
                self._check_running(presses)
                far = lambda v, n: max(-0.6 * n, min(0.6 * n, v))  # noqa: E731
                dx, dy = far(wide / 2 - x, wide), far(high / 2 - y, high)
                ax, ay = box[0] + wide / 2 - dx / 2, box[1] + high / 2 - dy / 2
                frame, px, py = self._frame_for(ax, ay)
                await self._do(f"drag {px} {py} {int(px + dx)} {int(py + dy)}", frame, [], "تحريك الخريطة", glide=(ax, ay))
                await asyncio.sleep(0.6)
            fit, x, y = await self._closer_on_map(box, fit, lat, lon, x, y, presses)
            self._check_running(presses)
            sx, sy = box[0] + round(x), box[1] + round(y)
            frame, px, py = self._frame_for(sx, sy)
            await self._do(f"click {px} {py}", frame, [], "وضع الدبوس على الخريطة", glide=(sx, sy))
            await asyncio.sleep(0.2)
            log.info("pin: match %.2f, world %d px, moved %d times", fit.score, fit.world, tries)
            return f"clicked the map at {place} ({lat:.1f}, {lon:.1f})"

    # ---- drawing in Paint --------------------------------------------------

    async def _paint(self, clean: bool = False) -> list[dict]:
        """Paint in front, ready to draw. clean: on an empty paper; a drawing
        that is already there is left alone and a new window is opened."""
        if clean:
            tree = await self._paint()
            if not await asyncio.to_thread(self._used, self._canvas(tree)):
                return tree
            old = {w.hwnd for w in await asyncio.to_thread(front.windows)}
            await asyncio.to_thread(apps.open_target, await asyncio.to_thread(apps.resolve, "paint"))
            for _ in range(40):
                await asyncio.sleep(0.25)
                new = next((w for w in await asyncio.to_thread(front.windows) if w.hwnd not in old and w.exe == "mspaint.exe"), None)
                if new and await asyncio.to_thread(front.bring, new.hwnd):
                    return await self._paint()
            raise Refused("there is a drawing in Paint already and a new window did not open")
        if window_exe(foreground()) != "mspaint.exe":
            t = await asyncio.to_thread(apps.resolve, "paint")
            if t is None:
                raise Refused("Paint is not installed")
            await self._show(t)
        for _ in range(32):
            await asyncio.sleep(0.25)
            if window_exe(foreground()) == "mspaint.exe":
                tree = await asyncio.to_thread(self.controls.tree)
                if any(c["id"] == "image" for c in tree):
                    return tree
        raise Refused("Paint did not come to the front")

    async def draw(self, shapes: list[dict]) -> str:
        if not shapes or len(shapes) > drawing.MAX_SHAPES:
            raise Refused(f"draw takes 1 to {drawing.MAX_SHAPES} shapes")
        try:
            plan = [(drawing.stroke(s), drawing.color_index(s.get("color")), bool(s.get("fill")), s.get("fill_color")) for s in shapes]
        except (KeyError, TypeError, ValueError, IndexError) as exc:
            raise Refused(f"bad shape: {exc}") from None
        async with self.lock:
            tree = await self._paint()
            presses = self.user_presses
            place = drawing.fit(self._canvas(tree))
            pencil, fill, swatches = self._tools(tree)
            await asyncio.to_thread(self._draw_all, plan, place, pencil, fill, swatches, presses)
        return f"drew {len(shapes)} shapes in Paint; look at the screen and fix what is wrong"

    def _used(self, rect: tuple[float, float, float, float]) -> bool:
        """Something is on the paper."""
        from io import BytesIO

        from PIL import Image

        d = pick_display(1)
        f = Screen(int(max(d.width_pt, d.height_pt)) * 2).grab(90)
        k = f.width / f.display.width_pt
        x, y, w, h = rect
        x, y = x - f.display.x, y - f.display.y
        g = Image.open(BytesIO(f.jpeg)).convert("L").crop((int((x + 4) * k), int((y + 4) * k), int((x + w - 4) * k), int((y + h - 4) * k)))
        return sum(g.histogram()[:235]) > 0.0005 * g.width * g.height

    def _canvas(self, tree: list[dict]) -> tuple[float, float, float, float]:
        """The part of Paint's paper that can be seen: x, y, w, h."""
        canvas = next(c for c in tree if c["id"] == "image")
        view = next((c for c in tree if c["id"] == "scrollViewer"), canvas)
        x1, y1 = max(canvas["x"], view["x"]), max(canvas["y"], view["y"])
        return x1, y1, min(canvas["x"] + canvas["w"], view["x"] + view["w"] - 14) - x1, min(canvas["y"] + canvas["h"], view["y"] + view["h"] - 14) - y1

    def _tools(self, tree: list[dict]) -> tuple[dict, dict, list[dict]]:
        tools = [c for c in tree if c["cls"] == "ToggleButton"]
        pencil = next((i for i, c in enumerate(tools) if c["id"] == "PencilTool"), None)
        radios = [i for i, c in enumerate(tree) if c["cls"] == "RadioButton"]
        swatches = [c for c in tree[radios[-1] :] if c["cls"] == "GridViewItem"] if radios else []
        if pencil is None or len(swatches) < len(drawing.PALETTE):
            raise Refused("this version of Paint has a toolbar I do not know, or its window is too narrow")
        return tools[pencil], tools[pencil + 1], swatches

    async def draw_picture(self, subject: str, find: Callable, tell: Callable[[str], None], box: tuple | None = None) -> str:
        """Draws a real picture in Paint: from a reference found on the web, or
        from a part of the screen (box, 0 to 1000)."""
        import cv2
        import numpy as np

        from . import trace

        async with self.lock:
            presses = self.user_presses
            if box:
                image = await asyncio.to_thread(self._crop, box)
            else:
                tell("بدوّر على صورة مرجع…")
                image = await self._reference(subject, find)
            self._check_running(presses)
            tell("بحضّر الرسمة…")
            tree = await self._paint(clean=True)
            x, y, w, h = self._canvas(tree)
            pencil, fill, swatches = self._tools(tree)
            img = cv2.imdecode(np.frombuffer(image, np.uint8), cv2.IMREAD_COLOR)
            plan = await asyncio.to_thread(trace.plan, img, (int(w) - 24, int(h) - 24), own=drawing.RGB)
            left, top = x + (w - plan.size[0]) // 2, y + (h - plan.size[1]) // 2
            tell("برسم…")
            await asyncio.to_thread(self._trace, plan, (left, top), pencil, fill, swatches, presses)
            return f"drew {subject} in Paint from a reference picture; it is finished"

    def _crop(self, box: tuple[float, float, float, float]) -> bytes:
        """A part of the last picture's display, in full quality."""
        from io import BytesIO

        from PIL import Image

        d = self.last_frame.display if self.last_frame is not None else pick_display(1)
        frame = Screen(int(max(d.width_pt, d.height_pt)) * 2).grab(95)
        im = Image.open(BytesIO(frame.jpeg))
        x1, y1, x2, y2 = (max(0.0, min(1000.0, float(v))) / 1000 for v in box)
        if (x2 - x1) * im.width < 40 or (y2 - y1) * im.height < 40:
            raise Refused("that part of the screen is too small to draw from")
        out = BytesIO()
        im.crop((int(x1 * im.width), int(y1 * im.height), int(x2 * im.width), int(y2 * im.height))).save(out, "PNG")
        return out.getvalue()

    async def _reference(self, subject: str, find: Callable) -> bytes:
        """Picture search in the browser, in sight of the user: the best result
        is opened, copied from the screen, and the tab is closed again."""
        from . import trace

        await self._show(apps.Target("site", "pictures", apps.pictures_url(subject)))
        hwnd = foreground()
        for _ in range(40):  # the page names itself after the search
            if subject.split()[0].lower() in window_title(hwnd).lower():
                break
            await asyncio.sleep(0.2)
        else:
            raise Refused("the picture search did not open")
        title = window_title(hwnd)
        await asyncio.sleep(0.9)
        try:
            jpeg, _ = await self.glance(settle=True)
            spot = await find(jpeg, f"These are picture search results. Which one is the best reference for drawing {subject}? Prefer: exactly that, whole and not cut off, "
                                    "seen from the front, strong colours that stand out from a plain background, large, no text on it. Not an advert or a product card.")
            if not spot:
                raise Refused("no good reference picture was found")
            x, y = self.screen_point(((spot["left"] + spot["right"]) / 2, (spot["top"] + spot["bottom"]) / 2))
            small = await asyncio.to_thread(self._crop, tuple(spot[k] for k in ("left", "top", "right", "bottom")))
            page = jpeg
            for _ in range(2):  # a bubble of the browser can swallow the first click
                if owner(foreground()) != hwnd:
                    raise Refused("another window came to the front")
                frame, px, py = self._frame_for(x, y)
                await self._do(f"click {px} {py}", frame, [{"role": "AXImage", "title": "picture", "x": x, "y": y, "w": 1, "h": 1}], "فتح صورة مرجع", glide=(x, y))
                x1, y1, x2, _y = window_rect(hwnd)
                self.backend.post(OSEvent("mouse_move", (x1 + x2) / 2, max(y1, 0) + 14))  # buttons show up on a picture under the pointer
                await asyncio.sleep(1.2)
                jpeg, _changed = await self.glance(settle=True)
                if not trace.opened(page, jpeg):
                    continue
                try:
                    use = await find(jpeg, "One picture of a search is opened large. Find that large picture only: its own edges, no page around it, no buttons, not the "
                                           "small pictures beside it.")
                except Refused:
                    break  # the small picture is there already
                if not use:
                    break
                wide, high = use["right"] - use["left"], use["bottom"] - use["top"]
                more = await asyncio.to_thread(self._crop, (use["left"] - wide * 0.1, use["top"] - high * 0.1, use["right"] + wide * 0.1, use["bottom"] + high * 0.1))
                if clean := await asyncio.to_thread(trace.large_view, small, more):
                    return clean
                tight = await asyncio.to_thread(self._crop, (use["left"] + wide * 0.012, use["top"] + high * 0.012, use["right"] - wide * 0.012, use["bottom"] - high * 0.012))
                return await asyncio.to_thread(trace.tidy, tight)
            log.info("the large view did not open; drawing from the small picture")
            return small
        finally:
            # Only the tab opened above, which is still the one in front.
            if foreground() == hwnd and window_exe(hwnd) in BROWSERS and (window_title(hwnd) == title or subject.split()[0].lower() in window_title(hwnd).lower()):
                self.backend.post(OSEvent("key_down", key="control"))
                try:
                    await asyncio.to_thread(self._tap, "w")
                finally:
                    self.backend.post(OSEvent("key_up", key="control"))

    def _take_color(self, rgb: tuple[int, int, int], swatches: list[dict], presses: int) -> bool:
        """The next strokes are in this colour: Paint's own, one that was mixed
        before and still lies in its row, or one mixed now. False: the nearest
        one of Paint had to do."""
        if rgb in drawing.RGB:
            c = swatches[drawing.RGB.index(rgb)]
            self._press_at(c["x"] + c["w"] / 2, c["y"] + c["h"] / 2)
            return True
        # Mixed colours lie in a row below its own ones, in the same columns.
        half = len(drawing.PALETTE) // 2
        down = swatches[half]["y"] - swatches[0]["y"]
        row = [{**c, "y": c["y"] + down} for c in swatches[half : 2 * half]]
        if c := self._swatch_of(rgb, row):
            self._press_at(c["x"] + c["w"] / 2, c["y"] + c["h"] / 2)
            return True
        last = swatches[2 * half - 1]
        if self._mix_one(rgb, last, presses, 0.14) or self._mix_one(rgb, last, presses, 0.6):
            return True  # a mixed colour is taken up at once
        near = min(range(2 * half), key=lambda i: sum((a - b) ** 2 for a, b in zip(rgb, drawing.RGB[i])))
        self._press_at(swatches[near]["x"] + swatches[near]["w"] / 2, swatches[near]["y"] + swatches[near]["h"] / 2)
        return False

    def _pixels(self, spots: list[tuple[float, float]]) -> list[tuple[int, int, int]]:
        from PIL import ImageGrab

        x1, y1 = int(min(s[0] for s in spots)), int(min(s[1] for s in spots))
        im = ImageGrab.grab(bbox=(x1, y1, int(max(s[0] for s in spots)) + 1, int(max(s[1] for s in spots)) + 1), all_screens=True)
        return [im.getpixel((int(x) - x1, int(y) - y1))[:3] for x, y in spots]

    def _swatch_of(self, rgb: tuple[int, int, int], swatches: list[dict]) -> dict | None:
        seen = self._pixels([(c["x"] + c["w"] / 2, c["y"] + c["h"] / 2) for c in swatches])
        return next((c for c, p in zip(swatches, seen) if max(abs(a - b) for a, b in zip(p, rgb)) <= 3), None)

    def _mix_one(self, rgb: tuple[int, int, int], last: dict, presses: int, wait: float = 0.4) -> bool:
        """Paint's "Edit colors" window. Windows cannot read it while it is
        open, so it is used by its layout, and OK is pressed only when its own
        preview shows the colour."""
        from .windows_ui import scale_of

        self._check_running(presses)
        hwnd = foreground()
        if window_exe(hwnd) != "mspaint.exe":
            raise Refused("Paint is no longer in front")
        k = scale_of(hwnd)
        x1, y1, x2, y2 = window_rect(hwnd)
        cx, cy = (x1 + x2) / 2, (y1 + y2) / 2 + 11 * k
        self._press_at(last["x"] + last["w"] + 28 * k, last["y"] + 12 * k, 0.01)  # the button after the swatches
        time.sleep(wait)
        self._press_at(cx + 100 * k, cy - 239 * k, 0.01)
        self._tap("end")
        self._tap("delete", 9)
        self.backend.post(OSEvent("unicode", text="%02X%02X%02X" % tuple(rgb)))  # the box puts the # itself
        time.sleep(0.09)
        shown = self._pixels([(cx - 18 * k, cy - 127 * k)])[0]
        good = max(abs(a - b) for a, b in zip(shown, rgb)) <= 3
        if good:
            self._press_at(cx - 156 * k, cy + 283 * k, 0.01)
        else:
            self._tap("escape")
        time.sleep(0.15)
        return good

    def _trace(self, plan, origin: tuple[float, float], pencil: dict, fill: dict, swatches: list[dict], presses: int) -> None:
        import cv2
        import numpy as np
        from PIL import ImageGrab

        from . import trace

        ox, oy = int(origin[0]), int(origin[1])
        w, h = plan.size
        tool = None
        lines: list = []  # the outlines of this colour since the last fill round
        paper = None  # what is really on the paper now
        skipped = 0

        poor = 0

        def use(c: dict, name: str) -> None:
            nonlocal tool
            if tool != name:
                self._press_at(c["x"] + c["w"] / 2, c["y"] + c["h"] / 2, 0.01)
                time.sleep(0.04)
                tool = name

        def take(rgb: tuple[int, int, int]) -> None:
            nonlocal poor
            poor += not self._take_color(rgb, swatches, presses)
            time.sleep(0.04)

        def line(pts: list, step: float) -> None:
            pts = [(ox + x, oy + y) for x, y in pts]
            self.backend.post(OSEvent("mouse_move", *pts[0]))
            time.sleep(0.003 if len(pts) > 2 else 0.001)
            self.backend.post(OSEvent("mouse_down", *pts[0], button="left"))
            try:
                for p in pts[1:]:  # without a pause Paint leaves corners out, and a fill runs out there
                    self.backend.post(OSEvent("mouse_drag", *p, button="left"))
                    time.sleep(step)
            finally:
                time.sleep(0.004 if len(pts) > 2 else 0.001)
                self.backend.post(OSEvent("mouse_up", *pts[-1], button="left"))
            time.sleep(0.004 if len(pts) > 2 else 0.001)

        def seen() -> np.ndarray:
            time.sleep(0.07)
            img = ImageGrab.grab(bbox=(ox, oy, ox + w, oy + h), all_screens=True).convert("RGB")
            return np.ascontiguousarray(np.array(img)[:, :, ::-1])

        def pour(at: tuple[int, int]) -> None:
            use(fill, "fill")
            x, y = ox + at[0], oy + at[1]
            self.backend.post(OSEvent("mouse_move", x, y))
            time.sleep(0.002)
            self.backend.post(OSEvent("mouse_down", x, y, button="left"))
            time.sleep(0.003)
            self.backend.post(OSEvent("mouse_up", x, y, button="left"))
            time.sleep(0.008)

        for n, (kind, what, *more) in enumerate(plan.ops):
            self._check_running(presses)
            if n % 20 == 0 and window_exe(foreground()) != "mspaint.exe":
                raise Refused("Paint is no longer in front")
            if kind == "color":
                take((255, 255, 255) if what == trace.WHITE else plan.colors[what])
                lines, paper = [], None
            elif kind == "line":
                use(pencil, "pencil")
                line(what, LINE_STEP)
                lines.append(what)
                paper = None
            else:
                # A bucket runs out through the smallest gap, so what it would
                # fill is measured on the screen before it is used.
                most = more[0] * 1.5 + 60
                if paper is None:
                    self.backend.post(OSEvent("mouse_move", ox - 12, oy - 12))
                    paper = seen()
                if trace.spill(paper, what) > most:
                    use(pencil, "pencil")
                    for q in trace.around(lines, what):
                        line(q, LINE_STEP * 4)
                    self.backend.post(OSEvent("mouse_move", ox - 12, oy - 12))
                    paper = seen()
                    if trace.spill(paper, what) > most:
                        skipped += 1
                        continue
                pour(what)
                cv2.floodFill(paper, None, what, (1, 2, 3), flags=4)  # filled now, whatever the colour
        # What came out wrong is coloured by hand, row by row where a bucket would run out.
        self.backend.post(OSEvent("mouse_move", ox - 12, oy - 12))
        left = trace.holes(seen(), plan.result, white_only=poor > 0)[:30]
        for rgb in dict.fromkeys(o[0] for o in left):
            take(rgb)
            for _c, area, at, rows in (o for o in left if o[0] == rgb):
                self._check_running(presses)
                self.backend.post(OSEvent("mouse_move", ox - 12, oy - 12))
                paper = seen()
                if trace.spill(paper, at) <= area * 1.4 + 40:
                    pour(at)
                    continue
                use(pencil, "pencil")
                for y, x1, x2 in rows.tolist():
                    line([(x1, y), (x2, y)] if x2 > x1 else [(x1, y), (x1, y)], LINE_STEP)
        log.info("drew %d strokes, %d fills left out, %d places coloured afterwards, %d colours only near", len(plan.ops), skipped, len(left), poor)

    def _press_at(self, x: float, y: float, step: float = 0.02) -> None:
        for kind in ("mouse_move", "mouse_down", "mouse_up"):
            self.backend.post(OSEvent(kind, x, y, button="left"))
            time.sleep(step)

    def _draw_all(self, plan, place, pencil, fill, swatches, presses) -> None:
        tool, color = None, None

        def use(c: dict) -> None:
            self._press_at(c["x"] + c["w"] / 2, c["y"] + c["h"] / 2)
            time.sleep(0.09)

        def guard() -> None:
            self._check_running(presses)
            if window_exe(foreground()) != "mspaint.exe":
                raise Refused("Paint is no longer in front")

        for (outline, inside), ink, filled, fill_color in plan:
            guard()
            if color != ink:
                use(swatches[ink])
                color = ink
            if tool != "pencil":
                use(pencil)
                tool = "pencil"
            pts = drawing.dense([drawing.to_screen(p, place) for p in outline])
            self.backend.post(OSEvent("mouse_move", *pts[0]))
            time.sleep(0.015)
            self.backend.post(OSEvent("mouse_down", *pts[0], button="left"))
            try:
                for p in pts[1:]:
                    self._check_running(presses)
                    self.backend.post(OSEvent("mouse_drag", *p, button="left"))
                    time.sleep(0.004)
            finally:
                self.backend.post(OSEvent("mouse_up", button="left"))
            time.sleep(0.03)
            if filled and inside:
                guard()
                shade = drawing.color_index(fill_color) if fill_color else ink
                if color != shade:
                    use(swatches[shade])
                    color = shade
                use(fill)
                tool = "fill"
                self._press_at(*drawing.to_screen(inside, place))
                time.sleep(0.06)

    # ---- sound and video ---------------------------------------------------

    async def _youtube(self, wanted: bool) -> int:
        """The window that shows YouTube: the front one or, when the user named
        YouTube, another one that is brought forward. 0 when there is none."""
        def is_yt(title: str, exe: str) -> bool:
            return exe in BROWSERS and "YouTube" in title

        f = foreground()
        if is_yt(window_title(f), window_exe(f)):
            return f
        if wanted:
            for w in await asyncio.to_thread(front.windows):
                if is_yt(w.title, w.exe) and await asyncio.to_thread(front.bring, w.hwnd):
                    return w.hwnd
        return 0

    async def sound(self, change: str, where: str = "", level: int | None = None, little: bool = False) -> str:
        """change: up, down, mute or set. where: youtube, windows, or "" for
        YouTube's own volume while a video is in front and Windows' otherwise."""
        if change not in ("up", "down", "mute", "set") or (change == "set" and level is None):
            raise Refused("change is up, down, mute, or set with a level from 0 to 100")
        level = None if level is None else max(0, min(100, int(level)))
        async with self.lock:
            hwnd = 0 if where == "windows" else await self._youtube(where == "youtube")
            player = await asyncio.to_thread(self.controls.youtube, hwnd, True) if hwnd else None
            if player is None:
                if where == "youtube":
                    raise Refused("no YouTube video is open in front")
                return await asyncio.to_thread(self._windows_sound, change, level, little)
            if foreground() != hwnd:
                raise Refused("another window came to the front")
            if change == "mute":
                await asyncio.to_thread(self._tap, "m")
                return "YouTube's mute was switched"
            was = player["level"]
            if change == "set" and was is None:
                await asyncio.to_thread(self._tap, "down", 20)
                was = 0
            steps = round((level - was) / 5) if change == "set" else (1 if little else 3) * (1 if change == "up" else -1)
            await asyncio.to_thread(self._tap, "up" if steps > 0 else "down", abs(steps))  # 5% each
            await asyncio.sleep(0.25)
            now = (await asyncio.to_thread(self.controls.youtube, hwnd) or {}).get("level")
        if now is not None and steps and now == was and 0 < was < 100:
            raise Refused("YouTube's volume did not change")
        return f"YouTube's own volume: {was} -> {now}"

    def _windows_sound(self, change: str, level: int | None, little: bool) -> str:
        if change == "mute":
            self._tap("mute")
        elif change == "set":  # 2% each
            self._tap("volumedown", 50)
            self._tap("volumeup", level // 2)
        else:
            self._tap("volume" + change, 2 if little else 5)
        return f"Windows' volume: {change}"

    VIDEO = {"play_pause": ("k", False), "fullscreen": ("f", False), "next": ("n", True), "forward": ("l", False), "back": ("j", False), "captions": ("c", False)}

    async def video(self, action: str) -> str:
        if action not in self.VIDEO:
            raise Refused(f"action is one of {', '.join(self.VIDEO)}")
        async with self.lock:
            hwnd = await self._youtube(True)
            if not hwnd or await asyncio.to_thread(self.controls.youtube, hwnd, True) is None or foreground() != hwnd:
                raise Refused("no YouTube video is open in front")
            await asyncio.to_thread(self._tap, *(lambda k, s: (k, 1, s))(*self.VIDEO[action]))
        return f"{action} sent to YouTube's player"
