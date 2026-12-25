"""Start with Windows, for this user only. Off until the user turns it on."""

from __future__ import annotations

import sys
import winreg
from pathlib import Path

from . import APP_ID

_RUN = r"Software\Microsoft\Windows\CurrentVersion\Run"


def command() -> str:
    exe = Path(sys.executable).with_name("pythonw.exe")
    return f'"{exe}" -m rafiq run'


def enabled() -> bool:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN) as k:
            return winreg.QueryValueEx(k, APP_ID)[0] == command()
    except OSError:
        return False


def set_enabled(on: bool) -> None:
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN, 0, winreg.KEY_SET_VALUE) as k:
        if on:
            winreg.SetValueEx(k, APP_ID, 0, winreg.REG_SZ, command())
        else:
            try:
                winreg.DeleteValue(k, APP_ID)
            except FileNotFoundError:
                pass
