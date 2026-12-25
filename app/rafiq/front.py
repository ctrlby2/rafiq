"""Find a program's window and put it in front of the user.

Windows does not let a background program raise another one's window, so an app
that was "opened" could stay hidden behind the others. bring() deals with that
and reports what is really in front.
"""

from __future__ import annotations

import ctypes
import re
import time
from ctypes import wintypes
from dataclasses import dataclass

from .text import key
from .windows_ui import _ENUM, BROWSERS, _u32, foreground, window_path, window_rect, window_title

_dwm = ctypes.WinDLL("dwmapi")
_shlwapi = ctypes.WinDLL("shlwapi")
for _f in ("IsIconic", "IsWindowVisible", "SetForegroundWindow", "IsWindow"):
    getattr(_u32, _f).argtypes = [wintypes.HWND]
_u32.ShowWindowAsync.argtypes = [wintypes.HWND, ctypes.c_int]
_u32.SwitchToThisWindow.argtypes = [wintypes.HWND, wintypes.BOOL]
_u32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
_u32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
_u32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
_u32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
_u32.GetAncestor.restype = wintypes.HWND

SHELL = {"progman", "workerw", "shell_traywnd", "shell_secondarytraywnd"}
# The program's file name, where it is not the Start menu name.
EXES = {"google chrome": "chrome.exe", "microsoft edge": "msedge.exe", "visual studio code": "code.exe", "word": "winword.exe",
        "powerpoint": "powerpnt.exe", "microsoft teams": "ms-teams.exe", "outlook": "olk.exe", "outlook classic": "outlook.exe",
        "task manager": "taskmgr.exe", "terminal": "windowsterminal.exe"}


@dataclass(frozen=True)
class Window:
    hwnd: int
    title: str
    path: str  # lowercase full path of its program
    big: bool  # large enough to be the program itself, not a splash screen

    @property
    def exe(self) -> str:
        return self.path.rsplit("\\", 1)[-1]


def class_name(hwnd: int) -> str:
    buf = ctypes.create_unicode_buffer(128)
    _u32.GetClassNameW(hwnd, buf, 128)
    return buf.value.lower()


def windows() -> list[Window]:
    """The windows a user can switch to, the front one first."""
    out: list[Window] = []

    def each(hwnd, _):
        if not _u32.IsWindowVisible(hwnd) or _u32.GetWindowLongW(hwnd, -20) & 0x80:  # TOOLWINDOW
            return True
        title, cloaked = window_title(hwnd), wintypes.DWORD()
        _dwm.DwmGetWindowAttribute(wintypes.HWND(hwnd), 14, ctypes.byref(cloaked), 4)
        if title and not cloaked.value and class_name(hwnd) not in SHELL:
            x1, y1, x2, y2 = window_rect(hwnd)
            big = bool(_u32.IsIconic(hwnd)) or (x2 - x1 >= 480 and y2 - y1 >= 320)
            out.append(Window(hwnd, title, window_path(hwnd).lower(), big))
        return True

    _u32.EnumWindows(_ENUM(each), 0)
    return out


def belongs(w: Window, name: str, folder: str = "") -> bool:
    """Is this a window of the program called `name` (or, for a game, one
    whose program is inside `folder`)?"""
    if folder:
        return w.path.startswith(folder.lower().rstrip("\\") + "\\")
    k = key(name)
    if k == "steam":  # steam.exe only shows the start-up picture
        return w.exe == "steamwebhelper.exe"
    if w.exe == EXES.get(k, k.replace(" ", "") + ".exe"):
        return True
    if w.exe in BROWSERS:  # a tab about Steam is not Steam
        return False
    # "notes.txt - Notepad", "General | Microsoft Teams", "Calculator"
    return key(re.split(r"\s[-–—|]\s", w.title)[-1]) == k


def is_front(hwnd: int) -> bool:
    """The window, or a dialog it owns, is the one in front."""
    f = foreground()
    return bool(f) and (f == hwnd or _u32.GetAncestor(f, 3) == hwnd)


class _MouseInput(ctypes.Structure):
    _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("data", wintypes.DWORD), ("flags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("extra", ctypes.c_size_t)]


class _Input(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("mi", _MouseInput)]


def _may_raise() -> None:
    """Windows lets the program that sent the last input change the front
    window. This input moves and presses nothing."""
    _u32.SendInput(1, ctypes.byref(_Input()), ctypes.sizeof(_Input))


def bring(hwnd: int) -> bool:
    """Put a window in front, restored if it was minimised. False when Windows
    did not allow it."""
    for attempt in range(5):
        if not _u32.IsWindow(hwnd):
            return False
        if _u32.IsIconic(hwnd):
            _u32.ShowWindowAsync(hwnd, 9)
            time.sleep(0.15)
        if is_front(hwnd) and not _u32.IsIconic(hwnd):
            return True
        _may_raise()
        if attempt < 3:
            _u32.SetForegroundWindow(hwnd)
        else:
            _u32.SwitchToThisWindow(hwnd, True)
        for _ in range(8):
            time.sleep(0.04)
            if is_front(hwnd) and not _u32.IsIconic(hwnd):
                return True
    return False


def minimize(hwnd: int) -> None:
    _u32.ShowWindowAsync(hwnd, 6)


def ask_to_close(hwnd: int) -> None:
    """What the X button does: the program may still ask about unsaved work."""
    _u32.PostMessageW(hwnd, 0x10, 0, 0)


def default_browser() -> str:
    """The file name of the program that opens web links."""
    buf, n = ctypes.create_unicode_buffer(1024), wintypes.DWORD(1024)
    if _shlwapi.AssocQueryStringW(0, 2, "https", "open", buf, ctypes.byref(n)):
        return ""
    return buf.value.rsplit("\\", 1)[-1].lower()
