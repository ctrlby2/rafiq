"""Open apps and websites by their Arabic or English name."""

from __future__ import annotations

import difflib
import json
import os
import re
import subprocess
import threading
import time
import urllib.parse
from dataclasses import dataclass

from .games import installed_games
from .text import key, norm, skeleton

SITES = {
    "https://www.youtube.com": "يوتيوب يوتوب اليوتيوب youtube",
    "https://www.google.com": "جوجل قوقل غوغل google",
    "https://mail.google.com": "جيميل جي_ميل ايميل بريد gmail",
    "https://www.facebook.com": "فيسبوك فيس_بوك فيس facebook",
    "https://www.instagram.com": "انستجرام انستغرام انستا instagram",
    "https://www.tiktok.com": "تيكتوك تيك_توك tiktok",
    "https://x.com": "تويتر اكس twitter",
    "https://web.whatsapp.com": "واتساب واتس_اب واتس whatsapp",
    "https://chatgpt.com": "شات_جي_بي_تي شات_جيبيتي chatgpt",
    "https://claude.ai": "كلود claude",
    "https://gemini.google.com": "جيميناي جيمناي gemini",
    "https://github.com": "جيتهاب جيت_هاب github",
    "https://www.netflix.com": "نتفليكس نتفلكس netflix",
    "https://openguessr.com": "اوبن_جسر اوبن_قسر اوبن_جيسر اوبن_غسر اوبن_جيسير openguessr",
    "https://maps.google.com": "خرائط خرايط خرائط_جوجل maps",
    "https://translate.google.com": "ترجمه مترجم ترجمه_جوجل translate",
    "https://drive.google.com": "درايف جوجل_درايف drive",
    "https://www.linkedin.com": "لينكدان لينكد_ان linkedin",
}
# Arabic names -> the Start menu name.
APP_ALIASES = {
    "Paint": "رسام رسم بينت بينتر paint",
    "Notepad": "مفكره نوتباد نوت_باد notepad",
    "Calculator": "حاسبه اله_حاسبه كالكوليتر calculator",
    "File Explorer": "ملفات مستكشف_ملفات مستكشف جهاز_كمبيوتر explorer files",
    "Google Chrome": "كروم جوجل_كروم chrome",
    "Microsoft Edge": "ايدج edge",
    "Brave": "بريف brave",
    "Settings": "اعدادات ضبط settings",
    "Word": "وورد ورد word",
    "Excel": "اكسل اكسيل excel",
    "PowerPoint": "باوربوينت بوربوينت باور_بوينت powerpoint",
    "Outlook": "اوتلوك outlook",
    "Camera": "كاميرا camera",
    "Photos": "صور photos",
    "Snipping Tool": "اداه_قص قص snipping",
    "Task Manager": "مدير_مهام",
    "Discord": "ديسكورد دسكورد discord",
    "Steam": "ستيم steam",
    "Spotify": "سبوتيفاي spotify",
    "Telegram": "تلجرام تليجرام تيليجرام telegram",
    "Visual Studio Code": "في_اس_كود فيجوال_ستوديو_كود vscode vs_code",
    "Blender 5.3": "بلندر blender",
    "Microsoft Teams": "تيمز teams",
    "Clock": "ساعه منبه clock",
    "Microsoft Store": "متجر ستور store",
}


def _table(src: dict[str, str]) -> dict[str, str]:
    return {key(a.replace("_", " ")): target for target, names in src.items() for a in names.split()}


_SITE = _table(SITES)
_ALIAS = _table(APP_ALIASES)
DOMAIN = re.compile(r"^(?:https?://)?((?:[a-z0-9-]+\.)+[a-z]{2,})(?:[/?#]\S*)?$", re.I)


@dataclass(frozen=True)
class Target:
    kind: str  # app | site | game
    name: str
    value: str  # AppUserModelID or URL
    folder: str = ""  # where a game is installed: its window is known by it


_apps: dict[str, tuple[str, str]] = {}
_games: dict[str, tuple[str, str, str]] = {}
_read_at = 0.0
_lock = threading.Lock()


def installed(refresh: bool = False) -> dict[str, tuple[str, str]]:
    """key(name) -> (name, AppID) for every Start menu entry."""
    global _apps, _games, _read_at
    with _lock:
        if _apps and not refresh:
            return _apps
        script = "[Console]::OutputEncoding=[Text.Encoding]::UTF8; Get-StartApps | Select-Object Name,AppID | ConvertTo-Json -Compress"
        out = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
            capture_output=True,
            timeout=30,
            creationflags=subprocess.CREATE_NO_WINDOW,
        ).stdout.decode("utf-8", "replace")
        rows = json.loads(out or "[]")
        rows = [rows] if isinstance(rows, dict) else rows
        # Documentation shortcuts carry a URL as their id: they are not apps.
        _apps = {key(r["Name"]): (r["Name"], r["AppID"]) for r in rows if "://" not in r["AppID"]}
        _games = {key(g[0]): g for g in installed_games()}
        _read_at = time.monotonic()
        return _apps


def games() -> dict[str, tuple[str, str, str]]:
    installed()
    return _games


def resolve(name: str) -> Target | None:
    """The app, game or site a spoken name means, or None. Exact names and
    aliases first, then a close spelling; a weak match is never a guess."""
    t = _resolve(name)
    if t is None and time.monotonic() - _read_at > 60:
        installed(refresh=True)  # installed since the list was read?
        t = _resolve(name)
    return t


def _by_sound(name: str) -> Target | None:
    """An Arabic spelling of an English name: ماينكرافت -> Minecraft."""
    if not re.search("[\u0621-\u064a]", name):
        return None
    want = skeleton(name)
    if len(want) < 3:
        return None
    pool = [(skeleton(v[0]), Target("app", *v)) for v in installed().values()] + [(skeleton(g[0]), Target("game", *g)) for g in games().values()]
    exact = [t for s, t in pool if s == want]
    if len(exact) == 1:
        return exact[0]
    # "كاونتر سترايك" for "Counter-Strike 2"
    longer = [t for s, t in pool if s.startswith(want)] if len(want) >= 4 and not exact else []
    return longer[0] if len(longer) == 1 else None


LEARNED: dict[str, str] = {}  # names it learned, see lessons.py


def _resolve(name: str) -> Target | None:
    if (known := LEARNED.get(key(name))) and key(known) != key(name):
        name = known
    if norm(name) in ("البينه", "البينات", "البنت"):  # how "البينت" is often heard
        name = "paint"
    if m := DOMAIN.match(name.strip()):
        url = name.strip()
        return Target("site", m[1], url if "://" in url else "https://" + url)
    k = key(re.sub(r"^\s*(?:برنامج|تطبيق|موقع|صفحة|لعبة|البرنامج|التطبيق|الموقع|اللعبة)\s+", "", norm(name).replace("صفحه", "صفحة").replace("لعبه", "لعبة")))
    spoken = re.sub(r"^\s*(?:ال)?(?:برنامج|تطبيق|لعبه)\s+", "", norm(name))
    if not k:
        return None
    apps = installed()
    if k in apps:
        return Target("app", *apps[k])
    if k in games():
        return Target("game", *games()[k])
    if k in _ALIAS:
        want = key(_ALIAS[k])
        if want in apps:
            return Target("app", *apps[want])
        near = next((v for a, v in apps.items() if a.startswith(want.split()[0])), None)
        if near:
            return Target("app", *near)
    if k in _SITE:
        # The program itself when it is installed: Claude, WhatsApp, ChatGPT.
        own = key(tab_name(_SITE[k]))
        if own in apps and own != "youtube":
            return Target("app", *apps[own])
        return Target("site", name.strip(), _SITE[k])
    if len(k) >= 4:
        pool = {**{a: ("alias", t) for a, t in _ALIAS.items()}, **{a: ("site", u) for a, u in _SITE.items()}, **{a: ("app", v) for a, v in apps.items()}}
        hit = difflib.get_close_matches(k, pool, n=1, cutoff=0.82)
        if hit:
            kind, v = pool[hit[0]]
            if kind == "app":
                return Target("app", *v)
            if kind == "site":
                return Target("site", hit[0], v)
            return _resolve(v)
        starts = [Target("app", *v) for a, v in apps.items() if a.startswith(k)] + [Target("game", *g) for a, g in games().items() if a.startswith(k)]
        if len(starts) == 1:
            return starts[0]
        if hit := difflib.get_close_matches(k, games(), n=1, cutoff=0.82):
            return Target("game", *games()[hit[0]])
    if t := _by_sound(spoken):
        return t
    # "افتحلي يوتيوب" is often heard as "افتح ليوتيوب".
    if k.startswith("ل") and len(k) > 4:
        return _resolve(k[1:])
    return None


# How a site calls itself in a tab's title.
TAB = {"youtube.com": "YouTube", "openguessr.com": "OpenGuessr", "mail.google.com": "Gmail", "facebook.com": "Facebook", "instagram.com": "Instagram", "tiktok.com": "TikTok",
       "x.com": " / X", "web.whatsapp.com": "WhatsApp", "chatgpt.com": "ChatGPT", "claude.ai": "Claude", "gemini.google.com": "Gemini",
       "github.com": "GitHub", "netflix.com": "Netflix", "maps.google.com": "Google Maps", "drive.google.com": "Google Drive", "linkedin.com": "LinkedIn"}


def tab_name(url: str) -> str:
    host = (urllib.parse.urlsplit(url).hostname or "").removeprefix("www.")
    return TAB.get(host, host)


def open_target(t: Target) -> None:
    if t.kind == "site":
        open_url(t.value)
    elif t.kind == "game":
        if not t.value.startswith(("steam://rungameid/", "com.epicgames.launcher://apps/")):
            raise ValueError("not a game link")
        os.startfile(t.value)
    elif t.name == "Steam":
        os.startfile("steam://open/main")  # its .exe does nothing visible when it waits next to the clock
    else:
        os.startfile("shell:AppsFolder\\" + t.value)


def open_url(url: str) -> None:
    """Only web links: a file, script or app-protocol link is refused."""
    parts = urllib.parse.urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError("only http and https links can be opened")
    os.startfile(url)


def pictures_url(subject: str) -> str:
    q = urllib.parse.quote_plus(subject + " png")
    return f"https://www.bing.com/images/search?q={q}&adlt=strict"


def search_url(query: str, where: str = "google") -> str:
    q = urllib.parse.quote_plus(query)
    if where == "youtube":
        return f"https://www.youtube.com/results?search_query={q}"
    return f"https://www.google.com/search?q={q}"
