import asyncio

import pytest

from rafiq import apps, control, front, games
from rafiq.front import Window, belongs
from rafiq.intents import match
from rafiq.text import skeleton


@pytest.mark.parametrize("said,kind,text", [
    ("انقلني على الديسكورد", "open", "الديسكورد"), ("روح عالبريف", "open", "بريف"), ("ارجع للديسكورد", "open", "ديسكورد"),
    ("ورجيني ستيم", "open", "ستيم"), ("اطلع من الديسكورد وافتح لي بريف", "open", "بريف"), ("اطلع من الديسكورد، افتحلي بريف", "open", "بريف"),
    ("اطلع من الديسكورد", "minimize", "الديسكورد"), ("سكر الديسكورد", "close", "الديسكورد"), ("افتح لي ستيم", "open", "ستيم"),
])
def test_switching_phrases(said, kind, text):
    it = match(said)
    assert (it.kind, it.text) == (kind, text)


def test_older_phrases_keep_their_meaning():
    assert match("اطلع فوق").kind == "scroll" and match("سكر الصوت").text == "mute" and match("نزل الصوت").text == "down"
    assert match("افتح يوتيوب وابحث عن فيروز") is None


@pytest.mark.parametrize("ar,en", [("ديسكورد", "Discord"), ("بريف", "Brave"), ("ماينكرافت", "Minecraft"), ("فالورانت", "VALORANT"),
                                   ("روبلوكس", "Roblox"), ("فورتنايت", "Fortnite")])
def test_arabic_and_english_sound_alike(ar, en):
    assert skeleton(ar) == skeleton(en)


def test_window_owner():
    w = lambda title, path: Window(1, title, path, True)
    assert belongs(w("#general - x", r"c:\u\discord\discord.exe"), "Discord")
    assert belongs(w("Steam", r"c:\steam\bin\steamwebhelper.exe"), "Steam")
    assert belongs(w("a.txt - Notepad", r"c:\w\notepad.exe"), "Notepad")
    assert not belongs(w("Steam", r"c:\b\brave.exe"), "Steam")
    assert not belongs(w("Discord - Brave", r"c:\b\brave.exe"), "Discord")
    assert belongs(w("cs", r"d:\lib\steamapps\common\cs2\bin\cs2.exe"), "Counter-Strike 2", r"D:\lib\steamapps\common\CS2")


def test_steam_library(tmp_path):
    lib = tmp_path / "lib2"
    for d in (tmp_path / "steamapps", lib / "steamapps"):
        d.mkdir(parents=True)
    esc = str(lib).replace("\\", "\\\\")
    (tmp_path / "steamapps/libraryfolders.vdf").write_text(f'"x" {{ "0" {{ "path"\t\t"{esc}" }} }}')
    (lib / "steamapps/appmanifest_730.acf").write_text('"AppState"{\n"appid"\t"730"\n"name"\t"Counter-Strike 2"\n"installdir"\t"CS2"\n}')
    (lib / "steamapps/appmanifest_228980.acf").write_text('"appid" "228980"\n"name" "Steamworks Common Redistributables"\n"installdir" "S"')
    assert games.steam_games(tmp_path) == [("Counter-Strike 2", "steam://rungameid/730", str(lib / "steamapps" / "common" / "CS2"))]


def test_game_by_its_arabic_name(monkeypatch):
    apps.installed()
    monkeypatch.setattr(apps, "_games", {"counter-strike 2": ("Counter-Strike 2", "steam://rungameid/730", "D:\\cs")})
    for said in ("لعبة كاونتر سترايك", "Counter-Strike"):
        t = apps.resolve(said)
        assert (t.kind, t.name) == ("game", "Counter-Strike 2")


class Desk:
    """A desktop where each program has the given windows."""

    def __init__(self, monkeypatch, opened, after=(), allowed=True):
        self.wins, self.after, self.launched, self.raised, self.allowed = list(opened), list(after), [], [], allowed
        monkeypatch.setattr(front, "windows", lambda: list(self.wins))
        monkeypatch.setattr(front, "bring", self.bring)
        monkeypatch.setattr(front, "is_front", lambda h: self.allowed)
        monkeypatch.setattr(apps, "open_target", self.launch)

    def bring(self, h):
        self.raised.append(h)
        return self.allowed

    def launch(self, t):
        self.launched.append(t.name)
        self.wins += self.after


@pytest.fixture
def ctl():
    async def no(_):
        return False

    return control.Controller(no)


DISCORD = apps.Target("app", "Discord", "x")


def test_a_running_app_is_raised_not_started_again(monkeypatch, ctl):
    d = Desk(monkeypatch, [Window(9, "Brave", r"c:\brave.exe", True), Window(5, "Friends", r"c:\discord.exe", True)])
    assert asyncio.run(ctl._show(DISCORD)) == 5
    assert d.raised == [5] and d.launched == []


def test_the_splash_screen_is_not_the_app(monkeypatch, ctl):
    d = Desk(monkeypatch, [], [Window(1, "Discord Updater", r"c:\discord.exe", False), Window(2, "Friends", r"c:\discord.exe", True)])
    assert asyncio.run(ctl._show(DISCORD)) == 2 and d.raised == [2]


def test_never_says_open_when_it_is_hidden(monkeypatch, ctl):
    Desk(monkeypatch, [Window(5, "Friends", r"c:\discord.exe", True)], allowed=False)
    clock = iter(range(0, 10_000, 5))
    monkeypatch.setattr(control.time, "monotonic", lambda: next(clock))
    with pytest.raises(control.NotShown):
        asyncio.run(ctl._show(DISCORD))


def test_closing_needs_no_yes(monkeypatch, ctl):
    Desk(monkeypatch, [Window(5, "Friends", r"c:\discord.exe", True)])
    monkeypatch.setattr(apps, "resolve", lambda n: DISCORD)
    sent = []
    monkeypatch.setattr(front, "ask_to_close", lambda h: (sent.append(h), monkeypatch.setattr(front, "windows", lambda: [])))
    assert asyncio.run(ctl.close_window("ديسكورد")) == "closed" and sent == [5]
