"""Installed Steam and Epic games: they are not in the Start menu list."""

from __future__ import annotations

import json
import os
import re
import winreg
from pathlib import Path

_PAIR = re.compile(r'"([^"]+)"\s+"((?:[^"\\]|\\.)*)"')
_NOT_GAMES = re.compile(r"(?i)redistributable|steamworks|steam linux|proton|steamvr|dedicated server|\bsdk\b")


def steam_root() -> Path | None:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as k:
            return Path(winreg.QueryValueEx(k, "SteamPath")[0])
    except OSError:
        return None


def _pairs(path: Path) -> list[tuple[str, str]]:
    try:
        return [(k.lower(), v.replace("\\\\", "\\")) for k, v in _PAIR.findall(path.read_text(encoding="utf-8", errors="replace"))]
    except OSError:
        return []


def steam_games(root: Path | None) -> list[tuple[str, str, str]]:
    """(name, link that starts it, its folder)"""
    if root is None:
        return []
    libs = {str(Path(v)).lower(): Path(v) for k, v in _pairs(root / "steamapps" / "libraryfolders.vdf") if k == "path"}
    libs.setdefault(str(root).lower(), root)
    out = []
    for lib in libs.values():
        try:
            files = sorted((lib / "steamapps").glob("appmanifest_*.acf"))
        except OSError:
            continue
        for f in files:
            d: dict[str, str] = {}
            for k, v in _pairs(f):
                d.setdefault(k, v)
            if d.get("appid", "").isdigit() and d.get("name") and d.get("installdir") and not _NOT_GAMES.search(d["name"]):
                out.append((d["name"], f"steam://rungameid/{d['appid']}", str(lib / "steamapps" / "common" / d["installdir"])))
    return out


def epic_games(folder: Path) -> list[tuple[str, str, str]]:
    out = []
    for f in sorted(folder.glob("*.item")) if folder.is_dir() else []:
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
            app, name, where = d["AppName"], d["DisplayName"], d["InstallLocation"]
        except (OSError, ValueError, KeyError):
            continue
        if re.fullmatch(r"[\w.-]+", app) and "games" in d.get("AppCategories", ["games"]):
            out.append((name, f"com.epicgames.launcher://apps/{app}?action=launch&silent=true", str(Path(where))))
    return out


def installed_games() -> list[tuple[str, str, str]]:
    epic = Path(os.environ.get("ProgramData", r"C:\ProgramData")) / "Epic" / "EpicGamesLauncher" / "Data" / "Manifests"
    return steam_games(steam_root()) + epic_games(epic)
