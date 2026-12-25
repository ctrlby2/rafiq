import asyncio

import pytest

from rafiq import control, front
from rafiq.control import Controller, Refused
from rafiq.brain import clean, steady
from rafiq.intents import Intent, match
from rafiq.talk import Page


@pytest.mark.parametrize("said,want", [
    ("علّي الصوت داخل اليوتيوب", Intent("sound", "up", 3, "youtube")), ("علي الصوت باليوتيوب", Intent("sound", "up", 3, "youtube")),
    ("وطي صوت الفيديو", Intent("sound", "down", 3, "youtube")), ("علي الصوت شوي", Intent("sound", "up", 1)),
    ("علي صوت الجهاز", Intent("sound", "up", 3, "windows")), ("خلي الصوت 50 بالمية", Intent("sound", "set", 50)),
    ("خلي صوت اليوتيوب ٣٠", Intent("sound", "set", 30, "youtube")), ("علي الصوت للآخر", Intent("sound", "set", 100)),
    ("اكتم الصوت", Intent("sound", "mute", 1)), ("وقف الفيديو", Intent("video", "play_pause")), ("كبر الشاشة", Intent("video", "fullscreen")),
    ("شغل الفيديو", Intent("video", "play_pause")), ("اكتب", Intent("dictate")), ("اكتب ورايي", Intent("dictate")), ("اكتب لايف", Intent("dictate")),
    ("اكتب اللي بحكيه", Intent("dictate")), ("بلش كتابة", Intent("dictate")),
    ("اكتب مرحبا", None), ("اكتب لي رسالة لمديري", None), ("خلي الصوت حلو", None),
])
def test_phrases(said, want):
    assert match(said) == want


def test_page_only_changes_what_differs():
    p = Page()
    assert p.change("مرحبا") == (0, "مرحبا")
    assert p.change("مرحبا كيف") == (0, " كيف")
    assert p.change("مرحبا، كيفك") == (4, "، كيفك")
    p.end_sentence()
    assert p.change("تمام") == (0, " تمام")
    assert p.change("") == (5, "")


def test_guess_text():
    assert steady("مرحبا كي") == "مرحبا" and steady("مر") == ""
    assert clean("سطر\nثاني") == "سطر ثاني"  # a line break could send a message


class Player:
    def __init__(self, level=40.0, stuck=False):
        self.level, self.stuck, self.keys = level, stuck, []


@pytest.fixture
def ctl(monkeypatch):
    async def no(_):
        return False

    c, c.p = Controller(no), Player()

    def tap(k, times=1, shift=False):
        c.p.keys += [k] * times
        if k in ("up", "down") and not c.p.stuck:
            c.p.level = max(0, min(100, c.p.level + (5 if k == "up" else -5) * times))

    monkeypatch.setattr(c, "_tap", tap)
    monkeypatch.setattr(control, "foreground", lambda: 1)
    monkeypatch.setattr(control, "window_exe", lambda h: "brave.exe")
    monkeypatch.setattr(control, "window_title", lambda h: "A clip - YouTube - Brave")
    monkeypatch.setattr(c.controls, "youtube", lambda h, focus=False: {"level": c.p.level})
    return c


def test_volume_goes_to_youtube_when_a_video_is_in_front(ctl):
    assert "40.0 -> 55.0" in asyncio.run(ctl.sound("up")) and ctl.p.keys == ["up"] * 3
    asyncio.run(ctl.sound("set", level=30))
    assert ctl.p.level == 30


def test_the_computer_volume_on_request_or_without_a_video(ctl, monkeypatch):
    asyncio.run(ctl.sound("up", "windows"))
    assert ctl.p.keys == ["volumeup"] * 5
    ctl.p.keys.clear()
    monkeypatch.setattr(control, "window_title", lambda h: "Discord")
    monkeypatch.setattr(front, "windows", lambda: [])
    asyncio.run(ctl.sound("down"))
    assert ctl.p.keys == ["volumedown"] * 5
    with pytest.raises(Refused):
        asyncio.run(ctl.sound("up", "youtube"))


def test_never_claims_a_volume_that_did_not_change(ctl):
    ctl.p.stuck = True
    with pytest.raises(Refused):
        asyncio.run(ctl.sound("up"))


@pytest.mark.parametrize("field,exe,ok", [
    ({"role": "AXTextField", "id": "", "password": False}, "discord.exe", True),
    ({"role": "AXTextField", "id": "", "password": True}, "discord.exe", False),
    ({"role": "AXTextArea", "id": "RootWebArea", "password": False}, "brave.exe", False),  # a page, not a field: letters are shortcuts
    ({"role": "AXTextField", "id": "", "password": False}, "windowsterminal.exe", False),
])
def test_where_dictation_may_write(ctl, monkeypatch, field, exe, ok):
    monkeypatch.setattr(control, "window_exe", lambda h: exe)
    monkeypatch.setattr(ctl.controls, "focused", lambda: field)
    if ok:
        assert asyncio.run(ctl.can_dictate()) == 1
    else:
        with pytest.raises(Refused):
            asyncio.run(ctl.can_dictate())


def test_nothing_is_deleted_after_the_user_clicks(ctl, monkeypatch):
    monkeypatch.setattr(ctl.controls, "focused", lambda: {"role": "AXTextField", "id": "", "password": False, "title": ""})
    asyncio.run(ctl.can_dictate())
    ctl.user_presses += 1
    assert asyncio.run(ctl.dictate(4, "x", 1)) is False and ctl.p.keys == []
    with pytest.raises(Refused):
        asyncio.run(ctl.dictate(1, "", 2))
