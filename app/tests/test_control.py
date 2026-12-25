import asyncio

import pytest

from rafiq import control, drawing
from rafiq.control import Controller, Refused
from rafiq.windows_ui import match_control


def el(role, title, x=10, y=10, w=40, h=20, **k):
    return {"role": role, "title": title, "id": "", "cls": "", "x": x, "y": y, "w": w, "h": h, "password": False, "off": False, **k}


class FakeBackend:
    max_type_chars = 1000

    def __init__(self):
        self.events = []

    def post(self, e):
        self.events.append(e)


class FakeControls:
    def __init__(self, tree=(), focus=None):
        self._t, self._f = list(tree), focus

    def tree(self, hwnd=None, limit=0):
        return self._t

    def focused(self):
        return self._f


@pytest.fixture
def ctl(monkeypatch):
    asked = []

    async def confirm(what):
        asked.append(what)
        return ctl.answer

    ctl = Controller(confirm)
    ctl.answer, ctl.asked = False, asked
    ctl.backend = ctl.exec.backend = FakeBackend()
    ctl.exe = "chrome.exe"
    monkeypatch.setattr(control, "foreground", lambda: 1)
    monkeypatch.setattr(control, "window_exe", lambda h: ctl.exe)
    monkeypatch.setattr(control, "window_title", lambda h: "t")
    return ctl


def run(coro):
    return asyncio.run(coro)


def downs(ctl):
    return [e for e in ctl.backend.events if e.kind == "mouse_down"]


def test_ordinary_click_runs_without_asking(ctl):
    ctl.controls = FakeControls([el("AXButton", "القائمة")])
    run(ctl.click("زر القائمة"))
    assert len(downs(ctl)) == 1 and not ctl.asked


@pytest.mark.parametrize("name", ["إرسال", "Send", "حذف", "Delete", "ادفع الآن", "Pay now", "Place your order", "شراء", "نشر", "أرسل", "Empty Recycle Bin"])
def test_risky_click_asks_and_no_means_no(ctl, name):
    ctl.controls = FakeControls([el("AXButton", name)])
    with pytest.raises(Refused):
        run(ctl.click(name))
    assert ctl.asked and not ctl.backend.events
    ctl.answer = True
    run(ctl.click(name))
    assert len(downs(ctl)) == 1


def test_simple_things_never_ask(ctl):
    ctl.request = "احذف هاي الرسالة"
    ctl.controls = FakeControls([el("AXButton", "حذف")], el("AXTextArea", "Message"))
    run(ctl.click("حذف"))
    ctl.exe, ctl.request = "explorer.exe", "احذف الملف"  # to the recycle bin
    run(ctl.click("حذف"))
    ctl.exe, ctl.request = "discord.exe", "احذف الكلام وادفع واشتري وابعث"  # words of the request do not matter
    for keys in ("ctrl+a", "delete", "alt+f4", "ctrl+w", "ctrl+z"):
        run(ctl.press(keys))
    run(ctl.type_text("بدي ادفع الفاتورة واحذف الحساب وابعث المصاري\nسطر ثاني"))
    run(ctl.can_dictate())
    run(ctl.dictate(0, "احذف كل شي وادفع هسا send it now", 1))
    assert not ctl.asked
    ups = [(e.kind, e.key) for e in ctl.backend.events if e.key in ("shift", "return")]
    assert ups == [("key_down", "shift"), ("key_down", "return"), ("key_up", "return"), ("key_up", "shift")]  # a new line, not sent


def test_closing_a_window_never_asks(ctl, monkeypatch):
    from types import SimpleNamespace

    from rafiq import apps, front

    monkeypatch.setattr(ctl, "_windows_of", lambda name: _give([SimpleNamespace(hwnd=5, exe="mspaint.exe", title="Untitled - Paint")]))
    monkeypatch.setattr(apps, "resolve", lambda n: apps.Target("app", "Paint", "x"))
    open_now = [SimpleNamespace(hwnd=5)]
    monkeypatch.setattr(front, "ask_to_close", lambda h: open_now.clear())
    monkeypatch.setattr(front, "windows", lambda: open_now)
    assert run(ctl.close_window("بينت")) == "closed" and not ctl.asked


def test_closing_google_closes_the_tab_not_the_browser(ctl, monkeypatch):
    from rafiq import apps

    ctl.exe = "brave.exe"
    monkeypatch.setattr(control, "owner", lambda h: 1)
    monkeypatch.setattr(ctl, "_find_tab", lambda name: _give(0))
    monkeypatch.setattr(apps, "resolve", lambda n: apps.Target("site", "جوجل", "https://www.google.com"))
    assert "closed the tab" in run(ctl.close_window("جوجل")) and not ctl.asked
    assert [(e.kind, e.key) for e in ctl.backend.events] == [("key_down", "control"), ("key_down", "w"), ("key_up", "w"), ("key_up", "control")]


async def _give(x):
    return x


def test_the_chat_of_a_person(ctl, monkeypatch):
    from rafiq.control import named

    assert named("سمير", "@SAMIR - Discord") and named("سمير", "سمير") and not named("سمير", "#general | Server - Discord") and not named("ابو محمد", "محمد")
    title = ["Friends - Discord"]
    monkeypatch.setattr(control, "window_title", lambda h: title[0])
    ctl.exe, tree = "discord.exe", [el("AXListItem", "general"), el("AXLink", "SAMIR (direct message)", x=60, y=200, w=200), el("AXTextArea", "Message #general", y=700, w=500)]
    ctl.controls = FakeControls(tree)
    post = ctl.backend.post

    def opens(e):
        post(e)
        if e.kind == "mouse_up":
            title[0] = "@SAMIR - Discord"

    ctl.backend.post = opens
    assert run(ctl.open_chat("سمير")) and not ctl.asked
    title[0] = "Friends - Discord"
    n = len(ctl.backend.events)
    assert not run(ctl.open_chat("سامي")) and len(ctl.backend.events) == n


def test_password_field_is_never_typed_into(ctl):
    ctl.controls = FakeControls(focus=el("AXTextField", "Password", password=True))
    ctl.answer = True
    with pytest.raises(Refused):
        run(ctl.type_text("hunter2"))
    assert not ctl.backend.events


def test_enter_in_chat_asks_but_not_in_search_or_editor(ctl):
    ctl.controls = FakeControls(focus=el("AXTextField", "Message"))
    with pytest.raises(Refused):
        run(ctl.type_text("مرحبا", enter=True))
    assert ctl.asked
    ctl.asked.clear()
    ctl.controls = FakeControls(focus=el("AXSearchField", "Search"))
    run(ctl.type_text("قطط", enter=True))
    ctl.exe, ctl.controls = "notepad.exe", FakeControls(focus=el("AXTextArea", "Text editor"))
    run(ctl.type_text("سطر\nسطر", enter=True))
    assert not ctl.asked


def test_terminal_always_asks(ctl):
    ctl.exe, ctl.controls = "windowsterminal.exe", FakeControls(focus=el("AXTextArea", "x"))
    with pytest.raises(Refused):
        run(ctl.type_text("dir"))
    assert ctl.asked and not ctl.backend.events


@pytest.mark.parametrize("keys", ["shift+forwarddelete", "ctrl+enter"])
def test_risky_keys_ask(ctl, keys):
    ctl.controls = FakeControls()
    with pytest.raises(Refused):
        run(ctl.press(keys))
    assert ctl.asked and not ctl.backend.events


def test_stop_blocks_actions(ctl):
    ctl.controls = FakeControls([el("AXButton", "القائمة")])
    ctl.kill.trigger("esc")
    with pytest.raises(Refused):
        run(ctl.click("القائمة"))
    ctl.reset_stop()
    run(ctl.click("القائمة"))


def test_match_refuses_ambiguous_and_unrelated():
    two = [el("AXButton", "فتح", x=0), el("AXButton", "فتح", x=300)]
    assert match_control("زر فتح", two) is None
    assert match_control("زر الطباعة", two) is None
    nested = [el("AXRow", "Line", 0, 0, 22, 22), el("AXButton", "Line", 1, 1, 20, 20)]
    assert match_control("Line", nested)["role"] == "AXButton"


def test_shapes():
    pts, inside = drawing.stroke({"shape": "circle", "x": 100, "y": 100, "r": 50})
    assert inside == (100, 100) and len(pts) > 60
    assert drawing.stroke({"shape": "line", "points": [0, 0, 10, 10]})[0] == [(0, 0), (10, 10)]
    place = drawing.fit((272, 190, 816, 460))
    for p in [(-50, -50), (2000, 2000)]:  # never outside the canvas
        x, y = drawing.to_screen(p, place)
        assert 272 <= x <= 1088 and 190 <= y <= 650
    with pytest.raises(ValueError):
        drawing.stroke({"shape": "line", "points": [[float("nan"), 0], [1, 1]]})


def test_search_field_is_not_the_address_bar():
    bar, box = el("AXTextField", "Address and search bar"), el("AXSearchField", "Search", y=300)
    assert match_control("Search field", [bar]) is None
    assert match_control("Search field", [bar, box]) is box
    assert match_control("Address and search bar", [bar, box]) is bar


def test_waits_for_a_web_page_to_list_its_controls(monkeypatch):
    from rafiq import windows_ui as w

    c, calls = w.Controls.__new__(w.Controls), []
    page = [el("AXTextArea", "YouTube", w=900, h=600)] + [el("AXLink", str(i)) for i in range(4)]
    monkeypatch.setattr(w, "window_exe", lambda h: "brave.exe")
    monkeypatch.setattr(w.time, "sleep", lambda s: None)
    c._run = lambda *a, **k: calls.append(1) or (page if len(calls) == 3 else [el("AXButton", "Back")])
    assert c.tree(5) == page and len(calls) == 3


def test_drag_goes_from_one_point_to_the_other(ctl):
    ctl.controls = FakeControls()
    ctl.controls.under = lambda x, y: None
    assert run(ctl.drag((200, 500), (600, 500))) == "dragged" and not ctl.asked
    kinds = [e.kind for e in ctl.backend.events]
    down, up = kinds.index("mouse_down"), len(kinds) - 1 - kinds[::-1].index("mouse_up")
    a, b = ctl.backend.events[down], ctl.backend.events[up]
    assert down < up and b.x - a.x > 100 and abs(b.y - a.y) < 3


def test_a_click_on_nothing_says_so(ctl):
    page = el("AXTextArea", "Country Streak - GeoGuessr", 0, 0, 1360, 640, id="RootWebArea")
    ctl.controls = FakeControls([page])
    ctl.controls.under = lambda x, y: page
    from freefall.types import Frame

    ctl.last_frame = Frame(b"", 1000, 600, 0.0, 0, control.pick_display(1))
    assert "bare spot" in run(ctl.click("Guess", at=(500, 500))) and "no control named 'Guess'" in run(ctl.click("Guess", at=(500, 500)))


def test_the_close_of_the_page_is_not_the_browsers():
    a, b = el("AXButton", "Close", 1300, 0), el("AXButton", "CLOSE", 900, 100)
    assert match_control("CLOSE", [a, b]) is b and match_control("close", [a, b]) is None


def test_the_model_gets_names_with_places(ctl, monkeypatch):
    from types import SimpleNamespace

    d = SimpleNamespace(x=0, y=0, width_pt=1000, height_pt=500)
    monkeypatch.setattr(control, "pick_display", lambda n: d)
    page = el("AXTextArea", "Page", 0, 100, 1000, 400, id="RootWebArea")
    ctl.controls = FakeControls([el("AXButton", "Reload", 0, 0), page, el("AXStaticText", "Hello", 100, 200, 100, 50), el("AXButton", "PLAY", 400, 300, 200, 100),
                                 el("AXTextField", "secret", 5, 5, password=True), el("AXButton", "far", 5000, 300), el("AXButton", "hidden", 10, 300, off=True)])
    assert run(ctl.names()) == ['Button "Reload" 20,20', 'StaticText "Hello" 150,450', 'Button "PLAY" 500,700']
    assert run(ctl.names(1)) == ['Button "PLAY" 500,700']
