"""A global shortcut that starts and ends listening without the name."""

from __future__ import annotations

import ctypes
import logging
import threading
from ctypes import wintypes
from typing import Callable

log = logging.getLogger("rafiq")
_MODS = {"alt": 1, "ctrl": 2, "shift": 4, "win": 8}
_KEYS = {"space": 0x20, **{f"f{n}": 0x6F + n for n in range(1, 13)}}


def parse(text: str) -> tuple[int, int] | None:
    *mods, last = [p.strip() for p in text.lower().split("+")]
    vk = _KEYS.get(last) or (ord(last.upper()) if len(last) == 1 and last.isascii() and last.isalnum() else 0)
    if not vk or not mods or any(m not in _MODS for m in mods):
        return None
    return sum(_MODS[m] for m in set(mods)), vk


# Left, right and either one, as the keyboard hook names them.
MODIFIERS = {0x10: 4, 0xA0: 4, 0xA1: 4, 0x11: 2, 0xA2: 2, 0xA3: 2, 0x12: 1, 0xA4: 1, 0xA5: 1, 0x5B: 8, 0x5C: 8}


def held() -> int:
    """The modifier keys that are down now, as in parse()."""
    down = ctypes.windll.user32.GetAsyncKeyState
    return sum(m for vk, m in ((0x12, 1), (0x11, 2), (0x10, 4), (0x5B, 8)) if down(vk) & 0x8000)


class Hotkey:
    def __init__(self, text: str, pressed: Callable[[], None]):
        self.keys, self.pressed, self.text, self.tid = parse(text), pressed, text, 0
        if self.keys:
            threading.Thread(target=self._loop, name="hotkey", daemon=True).start()

    def _loop(self) -> None:
        u = ctypes.WinDLL("user32", use_last_error=True)
        self.tid = ctypes.windll.kernel32.GetCurrentThreadId()
        if not u.RegisterHotKey(None, 1, self.keys[0] | 0x4000, self.keys[1]):  # NOREPEAT
            log.warning("the shortcut %s is taken by another program", self.text)
            return
        m = wintypes.MSG()
        while u.GetMessageW(ctypes.byref(m), None, 0, 0) > 0:
            if m.message == 0x312:
                self.pressed()
        u.UnregisterHotKey(None, 1)

    def close(self) -> None:
        if self.tid:
            ctypes.windll.user32.PostThreadMessageW(self.tid, 0x12, 0, 0)
