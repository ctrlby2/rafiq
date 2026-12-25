"""Whole conversations against a local server that speaks the transcription protocol."""

import asyncio
import base64
import json
import threading
import time

import numpy as np
import pytest
from websockets.asyncio.server import serve

from rafiq import app as app_mod
from rafiq import apps
from rafiq.agent import Agent
from rafiq.app import Assistant
from rafiq.config import Config
from rafiq.control import Refused
from rafiq.talk import Conversation


class FakeCtl:
    no_field = False

    def __init__(self, *a, **k):
        from freefall.safety import KillSwitch

        self.kill, self.calls, self.at, self.request, self.field, self.last_frame = KillSwitch(), [], [], "", "", None

    def start(self): pass
    def close(self): pass
    def takeover(self): pass
    def reset_stop(self): self.kill._stopped.clear()
    def dictation_sentence(self): pass

    def did(self, *what):
        self.calls.append(what)
        self.at.append(time.monotonic())

    async def open(self, name): self.did("open", name); return f"{name} is in front"
    async def search(self, q, where=""): self.did("search", q, where); return "searched"
    async def sound(self, change, where="", level=None, little=False): self.did("sound", change, where, level); return "ok"
    async def video(self, a): self.did("video", a); return "ok"
    async def press(self, k): self.did("press", k); return "ok"
    async def send_now(self, to=""): self.did("send", to) if to else self.did("send")
    async def close_window(self, name=""): self.did("close", name); return "closed"
    def in_chat(self): return any(c[0] == "open" and "ديسكورد" in c[1] for c in self.calls)
    def chat_is(self, name): return ("chat", name) in self.calls
    friends = ("سمير",)

    async def open_chat(self, name):
        if name in self.friends:
            self.did("chat", name)
        return name in self.friends
    def where(self): return "Front window: w (p.exe)"
    async def names(self): return []
    async def glance(self, settle=False): return b"jpeg", 100.0

    async def click(self, target, button, double, at):
        self.did("click", target, at)
        return "clicked"

    async def ready_to_write(self):
        if self.no_field:
            raise Refused("no text field")
        return 7

    async def dictate(self, back, add, window):
        assert window == 7 and back <= len(self.field)
        self.field = self.field[: len(self.field) - back] + add
        self.did("write", self.field)
        return True


class FakeSpeaker:
    talking = False

    def __init__(self, *_): self.played = []
    def play(self, pcm): self.played.append(len(pcm))
    def close(self): pass


class Server:
    def __init__(self, script):
        self.script, self.setup, self.audio, self.headers = script, None, 0, None

    async def handler(self, ws):
        self.headers = ws.request.headers
        self.setup = json.loads(await ws.recv())["setup"]
        if self.script == "bad key":
            await ws.close(1008, "API key not valid")
            return
        await ws.send('{"setupComplete": {}}')

        async def read():
            async for raw in ws:
                self.audio += len(base64.b64decode(json.loads(raw)["realtimeInput"].get("audio", {}).get("data", "")))

        t = asyncio.create_task(read())
        for item in self.script:
            if isinstance(item, (int, float)):
                await asyncio.sleep(item)
            else:
                kind, text = item
                await ws.send(json.dumps({"serverContent": {"interimInputTranscription" if kind == "guess" else "inputTranscription": {"text": text}}}))
        try:
            await asyncio.wait_for(ws.wait_closed(), 20)
        finally:
            t.cancel()


THINKS = 0.05


def model(*turns):
    """An agent whose model gives these answers: ("tool", args) calls or a text."""
    left, asked = list(turns), []

    async def ask(self, contents):
        asked.append(contents)
        t = left.pop(0) if left else "DONE"
        await asyncio.sleep(THINKS)
        parts = [{"text": t}] if isinstance(t, str) else [{"functionCall": {"name": n, "args": a}} for n, a in t]
        return {"candidates": [{"content": {"role": "model", "parts": parts}}]}

    return ask, asked


def talk(monkeypatch, script, *turns, cfg=None, first=None, key="k" * 30):
    server, said, box, up = Server(script), [], {}, threading.Event()
    ask, asked = model(*turns)
    monkeypatch.setattr(Agent, "_ask", ask)
    monkeypatch.setattr(app_mod, "Controller", FakeCtl)
    monkeypatch.setattr(app_mod, "Speaker", FakeSpeaker)
    monkeypatch.setattr(app_mod, "get_key", lambda: key)
    names = ["Brave", "Discord", "Steam", "Claude", "Notepad"]
    monkeypatch.setattr(apps, "_apps", {apps.key(n): (n, n) for n in names})
    monkeypatch.setattr(apps, "_read_at", time.monotonic())

    def host():
        async def main():
            box["loop"], box["stop"] = asyncio.get_running_loop(), asyncio.Event()
            async with serve(server.handler, "127.0.0.1", 0) as s:
                box["port"] = s.sockets[0].getsockname()[1]
                up.set()
                await box["stop"].wait()

        asyncio.run(main())

    th = threading.Thread(target=host, daemon=True)
    th.start()
    up.wait(5)
    cfg = cfg or Config(consent=1, follow_up_seconds=0.8, write_pause_seconds=0.8, see_screen=False, live_models=[])
    a = Assistant(cfg, speech_url=f"http://127.0.0.1:{box['port']}/v1beta")
    a.say = lambda st, t, hide=None: said.append((st, t))
    a.mic = False
    a.start()
    assert a.ready.wait(10) and not a.failed
    for c in first or []:
        a.count += 1
        a.recent.append((a.count, c))
    asyncio.run_coroutine_threadsafe(a.converse(0), a.loop).result(25)
    a.mic = None
    a.stop()
    box["loop"].call_soon_threadsafe(box["stop"].set)
    th.join(3)
    a.asked = asked
    return a, server, said


def grow(text, gap=0.05):
    w = text.split()
    return [x for i in range(1, len(w) + 1) for x in (("guess", " ".join(w[:i])), gap)]


def test_open_claude_and_write_everything_that_was_said(monkeypatch):
    whole = "يا رفيق افتح لي كلود واكتب لكلود مرحبا كيفك اليوم بدي تساعدني بمشروع جديد"
    a, _, _ = talk(monkeypatch, [*grow(whole), ("final", "يا رفيق، افتح لي كلود واكتب لكلود مرحبا كيفك اليوم؟ بدي تساعدني بمشروع جديد"),
                                 0.4, *grow("عن الطبخ والحلويات"), ("final", "عن الطبخ والحلويات. خلص")])
    assert a.ctl.field == "مرحبا كيفك اليوم؟ بدي تساعدني بمشروع جديد عن الطبخ والحلويات."
    assert [c for c in a.ctl.calls if c[0] == "open"] == [("open", "كلود")] and a.asked == []
    assert sum(c[0] == "write" for c in a.ctl.calls) > 5  # it grew while they talked


def test_a_pause_does_not_end_the_writing(monkeypatch):
    cfg = Config(consent=1, follow_up_seconds=0.5, write_pause_seconds=2.0, see_screen=False, live_models=[])
    a, _, _ = talk(monkeypatch, [("final", "اكتب الجملة الاولى"), 1.2, ("final", "والجملة الثانية"), 1.2, ("final", "وابعثها")], cfg=cfg)
    assert a.ctl.field == "الجملة الاولى والجملة الثانية" and a.ctl.calls[-1] == ("send",)


def test_one_search_in_the_same_tab(monkeypatch):
    s = "ابحث لي داخل اليوتيوب عن ماهر كو سلامة"
    a, _, _ = talk(monkeypatch, [*grow(s), ("final", s + ".")])
    assert a.ctl.calls == [("search", "ماهر كو سلامة", "youtube")] and a.asked == []


def test_a_guess_and_its_final_text_run_once(monkeypatch):
    a, _, _ = talk(monkeypatch, [("guess", "افتح ديسكورد"), 1.0, ("final", "افتح ديسكورد.")])
    assert a.ctl.calls == [("open", "ديسكورد")]


def test_the_first_step_starts_before_the_sentence_ends(monkeypatch):
    a, _, _ = talk(monkeypatch, [*grow("افتح الديسكورد وبعدين افتح بريف وابحث عن سعر الذهب اليوم", 0.15), ("final", "افتح الديسكورد وبعدين افتح بريف وابحث عن سعر الذهب اليوم.")])
    assert a.ctl.calls == [("open", "الديسكورد"), ("open", "بريف"), ("search", "سعر الذهب اليوم", "")]
    assert a.ctl.at[2] - a.ctl.at[0] > 0.5


def test_the_model_cannot_wander(monkeypatch):
    click = ("click", {"target": "الفيديو الثاني", "x": 500, "y": 300})
    a, _, _ = talk(monkeypatch, [("final", "اكبس على الفيديو الثاني")], [click],
                   [("sound", {"change": "mute", "where": "windows"}), ("video", {"action": "next"})], [("press", {"keys": "ctrl+t"})], "DONE")
    assert a.ctl.calls == [("click", "الفيديو الثاني", (500.0, 300.0))]


def test_talk_with_a_friend_changes_nothing(monkeypatch):
    a, _, said = talk(monkeypatch, [("final", "والله مبارح رحنا على المطعم مع الشباب"), 0.5, ("final", "وكان الاكل طيب كثير")], "IGNORE", "IGNORE", "IGNORE")
    assert a.ctl.calls == [] and not any(st == "error" for st, _ in said)


def test_more_words_change_the_request_before_anything_is_done(monkeypatch):
    monkeypatch.setitem(globals(), "THINKS", 0.3)  # as a real model does
    a, _, _ = talk(monkeypatch, [("final", "اكبس على الفيديو الاول"), 0.38, ("guess", "لا"), 0.3, ("final", "لا الثاني")],
                   [("click", {"target": "الاول", "x": 1, "y": 1})], [("click", {"target": "الثاني", "x": 2, "y": 2})], "DONE")
    assert a.ctl.calls == [("click", "الثاني", (2.0, 2.0))]


def test_stop_word_ends_a_running_task(monkeypatch):
    steps = [[("click", {"target": str(i), "x": i, "y": i})] for i in range(60)]
    monkeypatch.setattr("rafiq.agent.MAX_ROUNDS", 60)
    a, _, said = talk(monkeypatch, [("final", "اكبس على كل الازرار"), 1.0, ("final", "وقف")], *steps)
    assert 0 < len(a.ctl.calls) < 40 and ("sleep", "وقفت") in said


def test_nothing_said_before_the_connection_is_lost(monkeypatch):
    chunks = [np.zeros(480, np.int16)] * 120
    _, s, _ = talk(monkeypatch, [0.5, ("final", "افتح بريف")], first=chunks)
    assert s.audio >= 110 * 960 and s.headers["x-goog-api-key"] == "k" * 30
    assert s.setup["model"] == "models/gemini-transcribe-live-1"


def test_no_place_to_write_is_explained(monkeypatch):
    monkeypatch.setattr(FakeCtl, "no_field", True)
    a, _, said = talk(monkeypatch, [("final", "اكتب مرحبا كيفك")])
    assert any("ما لقيت مكان" in t for _, t in said) and a.ctl.field == ""


def test_bad_key_is_explained_without_leaking_it(monkeypatch):
    k = "AIza" + "SECRET" * 5
    _, _, said = talk(monkeypatch, "bad key", key=k)
    assert any(st == "error" and "المفتاح" in t for st, t in said) and not any("SECRET" in t for _, t in said)


def test_typed_request_takes_the_same_way(monkeypatch):
    ask, _ = model("DONE")
    monkeypatch.setattr(Agent, "_ask", ask)
    ctl = FakeCtl()

    async def go():
        cfg = Config(consent=1, see_screen=False, live_models=[])
        await Conversation(cfg, "k", ctl, Agent(cfg, "k", ctl, lambda *a: None), lambda *a: None, lambda g: None).run_text("ابحث باليوتيوب عن فيروز")

    asyncio.run(go())
    assert ctl.calls == [("search", "فيروز", "youtube")]


@pytest.mark.parametrize("keys,ok", [("ctrl+alt+r", True), ("ctrl+shift+space", True), ("r", False), ("ctrl+", False), ("alt+f9", True)])
def test_shortcut(keys, ok):
    from rafiq.hotkey import parse

    assert (parse(keys) is not None) == ok


def test_a_first_step_for_the_model_does_not_hold_up_the_writing(monkeypatch):
    s = "اكبس على اول محادثة واكتب مرحبا كيفك اليوم شو الاخبار"
    a, _, _ = talk(monkeypatch, [*grow(s, 0.12), ("final", s + ".")], [("click", {"target": "محادثة", "x": 3, "y": 3, "last": True})])
    assert a.ctl.calls[0] == ("click", "محادثة", (3.0, 3.0)) and a.ctl.field == "مرحبا كيفك اليوم شو الاخبار."


def test_talking_to_claude_is_writing(monkeypatch):
    s = "طيب قول لكلود يعمل لي موقع عن القطط ويكون لونه ازرق"
    a, _, _ = talk(monkeypatch, [*grow(s), ("final", s)])
    assert a.ctl.field == "يعمل لي موقع عن القطط ويكون لونه ازرق" and sum(c[0] == "write" for c in a.ctl.calls) > 4 and a.asked == []


D = "افتح لي ديسكورد وابعث لصديقي سمير"


def written(a):
    """Everything that was ever in the field, also for a moment."""
    return [c[1] for c in a.ctl.calls if c[0] == "write"]


@pytest.mark.parametrize("live,final", [
    (D + " مرحبا كيفك اليوم", D + " مرحبا كيفك اليوم"),
    (D + " مرحبا كيفك اليوم", "افتح لي ديسكورد، وابعث لصديقي سمير، مرحبا كيفك اليوم"),
    ("افتح لي ديسكورد وابعث لسمير انه مرحبا كيفك اليوم",) * 2,
])
def test_the_name_of_the_person_is_never_written(monkeypatch, live, final):
    a, _, _ = talk(monkeypatch, [*grow(live), ("final", final)])
    assert a.ctl.field == "مرحبا كيفك اليوم" and a.asked == []
    assert not any(w in t for t in written(a) for w in ("سمير", "صديقي", "ابعث", "انه"))
    assert [c[0] for c in a.ctl.calls if c[0] != "write"] == ["open", "chat", "send"] and a.ctl.calls[-1] == ("send", "سمير")


def test_first_the_person_then_the_message(monkeypatch):
    a, _, _ = talk(monkeypatch, [*grow(D), ("final", D + "."), 0.6, *grow("وينك يا زلمة"), ("final", "وينك يا زلمة")])
    assert a.ctl.field == "وينك يا زلمة" and ("chat", "سمير") in a.ctl.calls


def test_an_unknown_person_gets_nothing_written_anywhere(monkeypatch):
    monkeypatch.setattr(FakeCtl, "friends", ())
    a, _, said = talk(monkeypatch, [*grow(D + " مرحبا كيفك"), ("final", D + " مرحبا كيفك"), 0.5, ("final", "بدي اشوفك بكرا الساعة خمسة")], "DONE")
    assert a.ctl.field == "" and any("ما لقيت محادثة سمير" in t for _, t in said) and len(a.asked) == 1


@pytest.mark.parametrize("again", ["اكتب لك كلود شو رايك", "اكتب لكلود شو رايك", "اكتب شو رايك", "واكتب له شو رايك"])
def test_the_command_is_never_written(monkeypatch, again):
    a, _, _ = talk(monkeypatch, [*grow("اكتب لك كلود مرحبا كيفك"), ("final", "اكتب لك كلود مرحبا كيفك."), 0.2, *grow(again), ("final", again)])
    assert a.ctl.field == "مرحبا كيفك. شو رايك" and not any("كتب" in t or "كلود" in t for t in written(a))


@pytest.mark.parametrize("stop", ["وقف", "وقف كتابة", "يا رفيق وقف", "خلص"])
def test_stop_alone_is_not_written(monkeypatch, stop):
    a, _, _ = talk(monkeypatch, [("final", "اكتب مرحبا كيفك"), 0.3, *grow(stop), 0.6, ("final", stop + "."), 0.3, ("final", "والله الجو حلو")], "IGNORE")
    assert a.ctl.field == "مرحبا كيفك" and not any(w in t for t in written(a) for w in ("وقف", "خلص", "الجو"))


def test_stop_acts_before_the_final_text(monkeypatch):
    a, _, said = talk(monkeypatch, [*grow("اكتب مرحبا كيفك اليوم وقف"), 1.5, ("final", "اكتب مرحبا كيفك اليوم، وقف."), 0.2])
    assert a.ctl.field == "مرحبا كيفك اليوم" and ("sleep", "وقفت") in said and a.asked == []


def test_a_sentence_with_the_word_stop_is_text(monkeypatch):
    s = "اكتب السيارة وقف محركها على الطريق"
    a, _, _ = talk(monkeypatch, [*grow(s), ("final", s), 0.2, ("final", "والموضوع خلص")])
    assert a.ctl.field == "السيارة وقف محركها على الطريق والموضوع خلص"


def test_what_is_dictated_after_a_broken_writing_is_not_a_request(monkeypatch):
    n = []
    real = FakeCtl.dictate

    async def breaks(self, back, add, window):
        n.append(1)
        if len(n) == 3:
            raise Refused("another window came to the front")
        return await real(self, back, add, window)

    monkeypatch.setattr(FakeCtl, "dictate", breaks)
    s = "اكتب لكلود مرحبا بدي تعمل لي موقع كبير عن السيارات"
    a, _, _ = talk(monkeypatch, [*grow(s), ("final", s), 0.4, ("final", "ويكون لونه احمر وفيه صور")], [("type_text", {"text": "x"})])
    assert a.asked == [] and len(n) == 3
    n.clear()
    a, _, _ = talk(monkeypatch, [*grow(s), ("final", s), 0.4, ("final", "افتح ديسكورد")])
    assert a.asked == [] and a.ctl.calls[-1] == ("open", "ديسكورد")


def test_the_last_word_and_sentence_are_deleted_by_voice(monkeypatch):
    a, _, _ = talk(monkeypatch, [("final", "اكتب مرحبا كيفك"), 0.2, ("final", "شو الاخبار"), 0.2, *grow("احذف اخر كلمة"), ("final", "احذف آخر كلمة.")])
    assert a.ctl.field == "مرحبا كيفك شو" and not any("احذف" in t for t in written(a))
    a, _, _ = talk(monkeypatch, [("final", "اكتب مرحبا كيفك"), 0.2, ("final", "شو الاخبار"), 0.2, ("final", "امسح كل شي"), 0.2, ("final", "صباح الخير")])
    assert a.ctl.field == "صباح الخير" and a.asked == []


def test_a_late_final_text_is_not_a_second_request(monkeypatch):
    s = "اكبس على الفيديو الثاني"
    a, _, _ = talk(monkeypatch, [*grow(s), 3.0, ("final", s + "؟")], [("click", {"target": "الثاني", "x": 2, "y": 2, "last": True})])
    assert len(a.asked) == 1 and len(a.ctl.calls) == 1


@pytest.mark.parametrize("parts,calls", [
    (["اكتب", "لك كلود مرحبا كيفك"], [("open", "كلود")]),
    (["افتح لي ديسكورد وابعث لصديقي", "سمير مرحبا كيفك"], [("open", "ديسكورد"), ("chat", "سمير"), ("send", "سمير")]),
    (["افتح لي ديسكورد", "ابعث لسمير", "انه مرحبا كيفك"], [("open", "ديسكورد"), ("chat", "سمير"), ("send", "سمير")]),
])
@pytest.mark.parametrize("pause", [0.6, 2.6])
def test_a_pause_inside_the_command(monkeypatch, parts, calls, pause):
    cfg = Config(consent=1, follow_up_seconds=3.5, write_pause_seconds=3.5, see_screen=False, live_models=[])
    monkeypatch.setattr(Conversation, "_in_front", lambda self, name: _no())
    script = [x for p in parts for x in (*grow(p), ("final", p + "."), pause)]
    a, _, _ = talk(monkeypatch, script, "DONE", "DONE", cfg=cfg)
    if parts[0].endswith("لصديقي") and pause > 2:
        assert not any("سمير" in t or "صديقي" in t for t in written(a))  # too long: it asks instead of guessing
        return
    assert a.ctl.field == "مرحبا كيفك." and [c for c in a.ctl.calls if c[0] != "write"] == calls and a.asked == []


def test_a_lone_stop_is_heard_on_this_computer(monkeypatch):
    """The service gives no text for it."""
    ctl, heard = FakeCtl(), []

    async def listen(pcm):
        heard.append(len(pcm))
        return "وفكف"

    async def go():
        cfg = Config(consent=1, see_screen=False, live_models=[], write_pause_seconds=9)
        c = Conversation(cfg, "k", ctl, Agent(cfg, "k", ctl, lambda *a: None), lambda *a: None, lambda g: None, listen=listen)
        quiet, voice = np.zeros(480, np.int16), (np.sin(np.arange(480) / 4) * 4000).astype(np.int16)
        think = asyncio.create_task(c._think())

        def say(n, chunk):
            for _ in range(n):
                c.feed(chunk)

        say(20, voice)  # nothing runs yet: not looked at
        say(30, quiet)
        await asyncio.sleep(0.1)
        assert not heard
        c._heard("اكتب مرحبا كيفك", True)
        await asyncio.sleep(1.2)
        assert c.page and ctl.field == "مرحبا كيفك"
        c._heard("شو", False)
        c._heard("شو الاخبار", False)
        say(120, voice)  # a sentence is not looked at
        say(30, quiet)
        assert not c.listening
        say(20, voice)
        say(20, quiet)
        await asyncio.sleep(0.3)
        assert heard and c.page is None and ctl.field == "مرحبا كيفك شو الاخبار"
        c._heard("شو الاخبار وقف", True)  # the late text of the same words
        assert not c.finals
        think.cancel()

    asyncio.run(go())


async def _no():
    return False


@pytest.mark.parametrize("stopped", [False, True])
def test_a_long_task_outlives_the_hearing_service(monkeypatch, stopped):
    """The service ends its connections after some minutes; a game went on longer."""
    ctl, state = FakeCtl(), {}

    async def listen(pcm):
        return "وقف"

    async def run(self, text, did, talking, quiet):
        state["began"] = True
        try:
            await asyncio.sleep(2.0)
            state["ended"] = True
            return "خلصت"
        except asyncio.CancelledError:
            state["cancelled"] = True
            raise

    monkeypatch.setattr(Agent, "run", run)

    async def handler(ws):
        await ws.recv()
        await ws.send('{"setupComplete": {}}')
        await ws.send(json.dumps({"serverContent": {"inputTranscription": {"text": "العب هاي اللعبة"}}}))
        while "began" not in state:
            await asyncio.sleep(0.05)
        await ws.close()

    async def go():
        async with serve(handler, "127.0.0.1", 0) as s:
            cfg = Config(consent=1, see_screen=False, live_models=[])
            c = Conversation(cfg, "k", ctl, Agent(cfg, "k", ctl, lambda *a: None), lambda *a: None, lambda g: None, listen=listen,
                             base_url=f"http://127.0.0.1:{s.sockets[0].getsockname()[1]}/v1beta")
            t = asyncio.create_task(c.run())
            while "began" not in state:
                await asyncio.sleep(0.05)
            await asyncio.sleep(0.6)
            if stopped:
                quiet, voice = np.zeros(480, np.int16), (np.sin(np.arange(480) / 4) * 4000).astype(np.int16)
                for chunk in [quiet] * 20 + [voice] * 20 + [quiet] * 30:
                    c.feed(chunk)
            await asyncio.wait_for(t, 8)

    asyncio.run(go())
    assert ("cancelled" in state) == stopped and ("ended" in state) != stopped
