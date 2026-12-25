"""What is on screen: windows, their controls (UI Automation) and frames."""

from __future__ import annotations

import ctypes
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from ctypes import wintypes
from io import BytesIO

from freefall._win32 import ensure_dpi_aware
from freefall.capture.backends import MSSBackend
from freefall.capture.displays import display_at, pick_display
from freefall.types import Frame
from PIL import ImageDraw

from .text import key, norm

_u32 = ctypes.WinDLL("user32", use_last_error=True)
_k32 = ctypes.WinDLL("kernel32", use_last_error=True)
_u32.GetForegroundWindow.restype = wintypes.HWND
_u32.GetAncestor.restype = wintypes.HWND
_u32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
_k32.OpenProcess.restype = wintypes.HANDLE
_k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
_k32.CloseHandle.argtypes = [wintypes.HANDLE]
_k32.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
_ENUM = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

# Never sent anywhere: these windows are blacked out of every frame.
PRIVATE_EXES = {"1password.exe", "bitwarden.exe", "keepassxc.exe", "keepass.exe", "dashlane.exe", "lastpass.exe",
                "proton pass.exe", "protonpass.exe", "credentialuibroker.exe"}


def foreground() -> int:
    """The window in front. Focusing something inside a browser can make
    Windows name a child window, so the top one is looked up."""
    h = _u32.GetForegroundWindow()
    return _u32.GetAncestor(h, 2) or h or 0


def scale_of(hwnd: int) -> float:
    return (_u32.GetDpiForWindow(wintypes.HWND(hwnd)) or 96) / 96


def owner(hwnd: int) -> int:
    """The program's main window for a small window of its own, such as a bubble."""
    return _u32.GetAncestor(hwnd, 3) or hwnd


def window_title(hwnd: int) -> str:
    buf = ctypes.create_unicode_buffer(512)
    _u32.GetWindowTextW(wintypes.HWND(hwnd), buf, 512)
    return buf.value


def window_path(hwnd: int) -> str:
    """The full path of a window's program, "" when it cannot be read."""
    pid = wintypes.DWORD()
    _u32.GetWindowThreadProcessId(wintypes.HWND(hwnd), ctypes.byref(pid))
    h = _k32.OpenProcess(0x1000, False, pid.value)
    if not h:
        return ""
    try:
        buf, n = ctypes.create_unicode_buffer(1024), wintypes.DWORD(1024)
        ok = _k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n))
        return buf.value if ok else ""
    finally:
        _k32.CloseHandle(h)


def window_exe(hwnd: int) -> str:
    """The lowercase program file name of a window, "" when it cannot be read."""
    return window_path(hwnd).rsplit("\\", 1)[-1].lower()


def window_rect(hwnd: int) -> tuple[int, int, int, int]:
    r = wintypes.RECT()
    _u32.GetWindowRect(wintypes.HWND(hwnd), ctypes.byref(r))
    return r.left, r.top, r.right, r.bottom


def private_rects() -> list[tuple[int, int, int, int]]:
    out: list[tuple[int, int, int, int]] = []

    def each(hwnd, _):
        if _u32.IsWindowVisible(hwnd) and not _u32.IsIconic(hwnd):
            if window_exe(hwnd) in PRIVATE_EXES or window_title(hwnd) == "Credential Manager":
                out.append(window_rect(hwnd))
        return True

    _u32.EnumWindows(_ENUM(each), 0)
    return out


class Screen:
    """One JPEG frame of the display that holds the window in front."""

    def __init__(self, max_edge: int = 1280):
        ensure_dpi_aware()
        self.backend, self.max_edge, self.seq = MSSBackend(), max_edge, 0

    def grab(self, quality: int = 75) -> Frame:
        x1, y1, x2, y2 = window_rect(foreground())
        display = display_at((x1 + x2) / 2, (y1 + y2) / 2) or pick_display(1)
        hidden = private_rects()
        img = self.backend.grab(display, self.max_edge)
        hidden += private_rects()  # a window that opened during the grab
        if hidden:
            k = img.width / display.width_pt
            d = ImageDraw.Draw(img)
            for a, b, c, e in hidden:
                box = [(a - display.x) * k, (b - display.y) * k, (c - display.x) * k, (e - display.y) * k]
                if box[2] > box[0] and box[3] > box[1]:
                    d.rectangle(box, fill="black")
        buf = BytesIO()
        img.save(buf, "JPEG", quality=quality)
        self.seq += 1
        return Frame(buf.getvalue(), img.width, img.height, time.monotonic(), self.seq, display)


ROLES = {50000: "AXButton", 50031: "AXButton", 50005: "AXLink", 50002: "AXCheckBox", 50013: "AXRadioButton", 50004: "AXTextField",
         50030: "AXTextArea", 50003: "AXComboBox", 50019: "AXTab", 50011: "AXMenuItem", 50007: "AXRow", 50024: "AXRow",
         50029: "AXRow", 50020: "AXStaticText", 50006: "AXImage", 50015: "AXSlider"}
TEXT_ROLES = {"AXTextField", "AXTextArea", "AXSearchField", "AXComboBox"}
_SEARCHY = re.compile(r"^(?:search|بحث|ابحث|البحث|إبحث)\b", re.I)
BROWSERS = {"chrome.exe", "msedge.exe", "brave.exe", "opera.exe", "vivaldi.exe", "firefox.exe"}
_PROPS = (30001, 30003, 30005, 30010, 30011, 30012, 30019, 30022)


def page_ready(controls: list[dict]) -> bool:
    """A web page (a document) with something inside it is in the list."""
    doc = next((i for i, c in enumerate(controls) if c["role"] == "AXTextArea" and c["w"] > 200 and c["h"] > 200), None)
    return doc is not None and sum(bool(c["role"]) for c in controls[doc + 1 :]) >= 3


class Controls:
    """UI Automation on its own thread (COM objects stay on it)."""

    def __init__(self):
        self._pool = ThreadPoolExecutor(1, thread_name_prefix="uia", initializer=self._init)

    def _init(self):
        sys.coinit_flags = 0  # multithreaded apartment
        import comtypes
        import comtypes.client

        try:
            comtypes.CoInitializeEx(0)
        except OSError:
            pass
        comtypes.client.GetModule("UIAutomationCore.dll")
        from comtypes.gen import UIAutomationClient as U

        self.uia = comtypes.CoCreateInstance(U.CUIAutomation8._reg_clsid_, interface=U.IUIAutomation2, clsctx=1)
        self.uia.ConnectionTimeout = self.uia.TransactionTimeout = 2500
        self.req = self.uia.CreateCacheRequest()
        for p in _PROPS:
            self.req.AddProperty(p)
        self.everything = self.uia.CreateTrueCondition()

    @staticmethod
    def _dict(e) -> dict:
        r = e.CachedBoundingRectangle
        role = ROLES.get(e.CachedControlType, "")
        name = (e.CachedName or "").strip()
        aid = e.CachedAutomationId or ""
        if role in ("AXTextField", "AXComboBox") and _SEARCHY.match(name):
            role = "AXSearchField"
        return {"role": role, "title": name[:200], "id": aid, "cls": e.CachedClassName or "", "x": r.left, "y": r.top,
                "w": r.right - r.left, "h": r.bottom - r.top, "password": bool(e.CachedIsPassword), "off": bool(e.CachedIsOffscreen)}

    def _tree(self, hwnd: int, limit: int) -> list[dict]:
        found = self.uia.ElementFromHandle(hwnd).FindAllBuildCache(4, self.everything, self.req)
        return [self._dict(found.GetElement(i)) for i in range(min(found.Length, limit))]

    def _focused(self) -> dict | None:
        return self._dict(self.uia.GetFocusedElementBuildCache(self.req))

    def _run(self, fn, *a, default, timeout=6.0):
        try:
            return self._pool.submit(fn, *a).result(timeout)
        except Exception:  # a hung or elevated window: the caller falls back to the picture
            return default

    def tree(self, hwnd: int | None = None, limit: int = 1500) -> list[dict]:
        hwnd = hwnd or foreground()
        out = self._run(self._tree, hwnd, limit, default=[])
        # Browsers build a page's controls only once something asks for them.
        for _ in range(6):
            if window_exe(hwnd) not in BROWSERS or page_ready(out):
                break
            time.sleep(0.35)
            out = self._run(self._tree, hwnd, limit, default=out)
        return out

    def _select_tab(self, hwnd: int, needle: str) -> bool:
        from comtypes.gen import UIAutomationClient as U

        found = self.uia.ElementFromHandle(hwnd).FindAll(4, self.uia.CreatePropertyCondition(30003, 50019))
        for i in range(found.Length):
            e = found.GetElement(i)
            # Tabs of the browser, not of the page inside it.
            if (e.CurrentClassName or "").endswith("Tab") and needle in (e.CurrentName or ""):
                e.GetCurrentPattern(10018).QueryInterface(U.IUIAutomationLegacyIAccessiblePattern).DoDefaultAction()
                return True
        return False

    def select_tab(self, hwnd: int, needle: str) -> bool:
        """Switch a browser window to an open tab whose title has `needle`."""
        return self._run(self._select_tab, hwnd, needle, default=False)

    def _focus_search(self, hwnd: int) -> bool:
        root = self.uia.ElementFromHandle(hwnd)
        for kind in (50003, 50004):  # YouTube's search box is a combo box
            found = root.FindAll(4, self.uia.CreatePropertyCondition(30003, kind))
            for i in range(found.Length):
                e = found.GetElement(i)
                r = e.CurrentBoundingRectangle
                if re.search("(?i)search-?_?box", e.CurrentClassName or "") and r.right > r.left:
                    e.SetFocus()
                    time.sleep(0.15)
                    return bool(self.uia.CompareElements(e, self.uia.GetFocusedElement()))
        return False

    def focus_search(self, hwnd: int) -> bool:
        """Put the cursor in the page's own search box."""
        for n in range(5):
            if self._run(self._focus_search, hwnd, default=False):
                return True
            time.sleep(0.3)
        return False

    def _youtube(self, hwnd: int, focus: bool) -> dict | None:
        root = self.uia.ElementFromHandle(hwnd)
        for aid in ("movie_player", "shorts-player"):
            player = root.FindFirst(4, self.uia.CreatePropertyCondition(30011, aid))
            if not player:
                continue
            r = player.CurrentBoundingRectangle
            if r.right - r.left < 50 or r.bottom - r.top < 50:
                continue
            level = None
            found = player.FindAll(4, self.uia.CreatePropertyCondition(30003, 50015))  # sliders
            for i in range(found.Length):
                e = found.GetElement(i)
                if "volume" in (e.CurrentClassName or ""):
                    level = float(e.GetCurrentPropertyValue(30047))
            if focus:
                player.SetFocus()
            return {"level": level}
        return None

    def youtube(self, hwnd: int, focus: bool = False) -> dict | None:
        """YouTube's player in a browser window and its own volume (0 to 100),
        found by the page's ids, so any page language works. focus: the next
        keys go to the player."""
        for n in range(8):  # the page lists its controls a little after it opens
            if got := self._run(self._youtube, hwnd, focus, default=None):
                return got
            if n < 7:
                time.sleep(0.4)
        return None

    def _address(self, hwnd: int) -> str:
        from comtypes.gen import UIAutomationClient as U

        found = self.uia.ElementFromHandle(hwnd).FindAll(4, self.uia.CreatePropertyCondition(30003, 50004))
        for i in range(found.Length):
            e = found.GetElement(i)
            if (e.CurrentClassName or "").endswith("OmniboxViewViews"):
                return e.GetCurrentPattern(10002).QueryInterface(U.IUIAutomationValuePattern).CurrentValue or ""
        return ""

    def address(self, hwnd: int) -> str:
        """What the address bar of a Chromium browser says, or ""."""
        return self._run(self._address, hwnd, default="", timeout=2.0)

    def _under(self, x: float, y: float) -> dict | None:
        from comtypes.gen import UIAutomationClient as U

        return self._dict(self.uia.ElementFromPointBuildCache(U.tagPOINT(int(x), int(y)), self.req))

    def under(self, x: float, y: float) -> dict | None:
        """The control at a point of the screen."""
        return self._run(self._under, x, y, default=None, timeout=1.5)

    def focused(self) -> dict | None:
        return self._run(self._focused, default=None, timeout=3.0)


_KIND = {"زر": {"AXButton", "AXMenuItem", "AXLink"}, "button": {"AXButton", "AXMenuItem", "AXLink"}, "رابط": {"AXLink"}, "link": {"AXLink"},
         "خانه": TEXT_ROLES, "حقل": TEXT_ROLES, "مربع": TEXT_ROLES, "field": TEXT_ROLES, "box": TEXT_ROLES, "bar": TEXT_ROLES,
         "شريط": TEXT_ROLES, "قايمه": {"AXMenuItem"}, "menu": {"AXMenuItem"}, "تبويب": {"AXTab"}, "tab": {"AXTab"}}
_SKIP = {"the", "a", "an", "on", "in", "of", "to", "علي", "في", "تبع", "تاع", "icon", "ايقونه"}


def usable(c: dict) -> bool:
    return bool(c["role"]) and c["w"] > 0 and c["h"] > 0 and not c["off"]


def match_control(target: str, controls: list[dict]) -> dict | None:
    """The control a description names, or None when nothing, or more than
    one different place, fits equally well. A wrong click is worse than
    asking the vision model."""
    # "No, skip to menu" is a button, though "menu" also names a kind of control.
    same = [c for c in controls if usable(c) and c["title"].strip() == target.strip() and c["role"] not in ("AXStaticText", "AXImage")]
    if len(same) == 1:
        return same[0]
    toks = [t for t in key(target).split() if t not in _SKIP]
    if not toks:
        return None
    # A kind of control comes first in Arabic (زر الحفظ) and last in English
    # (save button). Anywhere else, or alone, the word is part of the name.
    roles, want = None, toks
    if len(toks) > 1 and toks[0] in _KIND:
        roles, want = _KIND[toks[0]], toks[1:]
    elif len(toks) > 1 and toks[-1] in _KIND:
        roles, want = _KIND[toks[-1]], toks[:-1]
    best: list[tuple[float, dict]] = []
    for c in controls:
        if not usable(c) or not c["title"]:
            continue
        have = key(c["title"]).split()
        if not have:
            continue
        if not all(w in have for w in want):
            continue
        score = 0.6 + 0.4 * len(want) / max(len(have), len(want))
        if score < 0.72:  # "search" is not "Address and search bar"
            continue
        if roles is not None:
            score *= 1.2 if c["role"] in roles else 0.6
        elif c["role"] in ("AXStaticText", "AXImage"):
            score *= 0.8
        best.append((score, c))
    if not best:
        return None
    top = max(s for s, _ in best)
    if top < 0.65:
        return None
    ties = [c for s, c in best if s >= top - 0.01]
    # "CLOSE" on the page, not the browser's own "Close": the same letters win.
    if exact := [c for c in ties if c["title"].strip() == target.strip()]:
        ties = exact
    # The same button is often reported twice (a row and the button inside it).
    first = min(ties, key=lambda c: c["w"] * c["h"])
    cx, cy = first["x"] + first["w"] / 2, first["y"] + first["h"] / 2
    if any(not (c["x"] <= cx <= c["x"] + c["w"] and c["y"] <= cy <= c["y"] + c["h"]) for c in ties):
        return None
    return first


def control_at(x: float, y: float, controls: list[dict]) -> dict | None:
    inside = [c for c in controls if usable(c) and c["x"] <= x < c["x"] + c["w"] and c["y"] <= y < c["y"] + c["h"]]
    named = [c for c in inside if c["title"]]
    return min(named or inside, key=lambda c: c["w"] * c["h"], default=None)


def summary(controls: list[dict], limit: int = 90) -> list[str]:
    """Names on screen, once each, for the model to choose from."""
    names = {"AXButton": "button", "AXLink": "link", "AXTextField": "field", "AXSearchField": "search field", "AXTextArea": "text area",
             "AXComboBox": "combo box", "AXTab": "tab", "AXMenuItem": "menu", "AXRow": "item", "AXCheckBox": "checkbox",
             "AXRadioButton": "option", "AXStaticText": "text", "AXSlider": "slider"}
    out: list[str] = []
    seen: set[str] = set()
    for c in controls:
        if not usable(c) or not c["title"] or c["role"] not in names or c["password"]:
            continue
        n = norm(c["title"])
        if n in seen:
            continue
        seen.add(n)
        out.append(f"{names[c['role']]}: {c['title'][:80]}")
        if len(out) >= limit:
            break
    return out
