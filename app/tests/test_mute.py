import numpy as np
import pytest

from rafiq import control, hotkey
from rafiq.app import Assistant
from rafiq.config import Config
from rafiq.control import Controller, Refused


class Live:
    def __init__(self, working):
        self.working, self.reason, self.fed = working, None, []

    def finish(self, why): self.reason = why
    def feed(self, chunk): self.fed.append(int(np.abs(chunk).max()))


def assistant():
    a = Assistant(Config(consent=1))
    a.said = []
    a.say = lambda st, t, hide=None: a.said.append((st, t))
    return a


VOICE = (np.sin(np.arange(480) / 4) * 4000).astype(np.int16)


def test_nothing_is_heard_while_it_is_shut():
    a = assistant()
    a._pause(True)
    for _ in range(50):
        a._chunk(VOICE)
    assert not a.recent and not a.seg.cur and a.count == 0
    a.toggle()  # the listening shortcut does not open it by accident
    assert a.live is None and "مسكّر" in a.said[-1][1]


def test_a_game_goes_on_but_hears_only_silence():
    a = assistant()
    a.live = game = Live(True)
    a._chunk(VOICE)
    a._pause(True)
    a._chunk(VOICE)
    a._pause(False)
    a._chunk(VOICE)
    assert game.reason is None and game.fed[0] > 3000 and game.fed[1] == 0 and game.fed[2] > 3000


def test_a_conversation_without_a_task_ends():
    a = assistant()
    a.live = Live(False)
    a._pause(True)
    assert a.live.reason == "paused"


def test_the_shortcut_is_not_a_takeover(monkeypatch):
    c = Controller.__new__(Controller)
    c.user_presses, c.not_a_takeover, down = 0, hotkey.parse(Config().mute_hotkey), [0]
    monkeypatch.setattr(control, "held", lambda: down[0])
    for vk, mods in ((0xA2, 0), (0xA4, 2), (0x44, 3)):  # ctrl, alt, D
        down[0] = mods
        c._on_input("key_down", vk, 0.0)
    assert c.user_presses == 0
    down[0] = 0
    c._on_input("key_down", 0x44, 0.0)  # a plain d is
    c._on_input("mouse_down", None, 0.0)
    assert c.user_presses == 2


def test_nothing_is_typed_while_ctrl_is_held(monkeypatch):
    c, down = Controller.__new__(Controller), [2, 2, 0]
    monkeypatch.setattr(control, "held", lambda: down.pop(0) if len(down) > 1 else down[0])
    c._hands_off()
    assert down == [0]
    now = [0.0]
    monkeypatch.setattr(control, "held", lambda: 2)
    monkeypatch.setattr(control.time, "monotonic", lambda: now.__setitem__(0, now[0] + 0.5) or now[0])
    with pytest.raises(Refused):
        c._hands_off()


def test_both_shortcuts_are_real_and_differ():
    c = Config()
    assert hotkey.parse(c.hotkey) and hotkey.parse(c.mute_hotkey) and c.hotkey != c.mute_hotkey
    assert c.mute_hotkey != "ctrl+shift+d"  # Discord: deafen
