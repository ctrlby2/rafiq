import asyncio

import pytest

from rafiq import places
from rafiq.agent import NOT_AGAINST_PEOPLE
from rafiq.control import Refused
from test_control import el
from test_lessons import agent, go


def geoguessr(result=False, played=0, rounds=5):
    t = [el("AXTextArea", "World - GeoGuessr", 0, 81, 1360, 639, id="RootWebArea"), el("AXStaticText", "ROUND", 999, 113, 13, 36), el("AXStaticText", "TOTAL", 1288, 112, 38, 16)]
    t += [el("AXRow", f"{i}{'4,831' if i <= played else ''}", 969 + 51 * i, 103, 48, 56) for i in range(1, rounds + 1)]
    if result:
        return t + [el("AXStaticText", "51 km", 650, 356, 61, 18), el("AXButton", "NEXT", 860, 640, 130, 40)]
    return t + [el("AXStaticText", "02:42", 652, 156, 56, 25), el("AXButton", "PLACE YOUR PIN ON THE MAP", 1110, 671, 218, 33)]


def test_what_the_page_shows():
    s = places.state(geoguessr())
    assert s["kind"] == "round" and s["left"] == 162 and (s["rounds"], s["played"]) == (5, 0)
    s = places.state(geoguessr(True, 2))
    assert s["kind"] == "result" and s["km"] == 51 and s["played"] == 2 and s["next"]["title"] == "NEXT"
    # OpenGuessr keeps "Guess" in the page behind the result; the advertisement has its own button.
    s = places.state([el("AXButton", "Guess", id="confirm-button"), el("AXStaticText", "5,316.8 km"), el("AXButton", "Continue Arrow", 1184, 662, 158, 40, id="next-round"),
                      el("AXTextArea", "Advertisement", 300, 600, 400, 90), el("AXButton", "Continue", 310, 610, 380, 70)])
    assert s["kind"] == "result" and s["km"] == 5316.8 and s["next"]["id"] == "next-round"


@pytest.mark.parametrize("text,km", [("11,168 km", 11168), ("51 km", 51), ("3.5 km", 3.5), ("850 m", 0.85), ("100 miles", 160.9), ("2024 km/h", None), ("ROUND", None)])
def test_distances(text, km):
    got = places._kilometres(text)
    assert got == km if km is None else abs(got - km) < 0.1


@pytest.mark.parametrize("address,title,alone", [
    ("geoguessr.com/game/abc", "World - GeoGuessr", True), ("https://www.geoguessr.com/challenge/abc", "World - Challenge - GeoGuessr", True), ("geoguessr.com/ar/game/abc", "GeoGuessr", True),
    ("geoguessr.com/duels/abc", "GeoGuessr", False), ("geoguessr.com/team-duels/abc", "x GeoGuessr", False), ("geoguessr.com/battle-royale/x", "GeoGuessr", False), ("geoguessr.com/multiplayer", "GeoGuessr", False),
    ("geoguessr.com/live-challenge/x", "GeoGuessr", False), ("", "Duels - GeoGuessr", False), ("openguessr.com", "OpenGuessr", True), ("openguessr.com/competitions", "OpenGuessr", False),
])
def test_only_games_alone(address, title, alone):
    assert (places.rivals([], address, title) == "") == alone


def test_an_opponent_on_the_page():
    assert places.rivals([el("AXStaticText", "Waiting for other players")], "openguessr.com", "OpenGuessr")


@pytest.mark.parametrize("text,n", [("العب", 0), ("كمل اللعبة", 0), ("العب جولة وحدة", 1), ("العب جولتين", 2), ("العب خمس جولات", 5), ("العب 3 جولات", 3), ("خمن", 1), ("العب وضلك كمل", 0)])
def test_how_many_rounds(text, n):
    assert places.rounds_asked(text) == n and places.PLAY.search(places.norm(text))


class Game:
    """A place game with a street to walk in; the model's answers are scripted."""

    def __init__(self, monkeypatch, looks, rounds=5, title="World - GeoGuessr", address="geoguessr.com/game/x", left=162):
        self.a, self.ctl, _ = agent(monkeypatch)
        self.a.cfg.see_screen, self.looks, self.played, self.result, self.rounds, self.asked, self.address = True, list(looks), 0, False, rounds, [], address
        self.left, self.n, c = left, 0, self.ctl
        c.user_presses, c.where = 0, lambda: f"Front window: {title} (brave.exe)"
        for name in ("page", "drag", "press", "scroll", "pin", "click_at", "glance", "zoom_map_out"):
            setattr(c, name, getattr(self, name))
        c.check = self.check
        self.a.examine = self.examine

        monkeypatch.setattr(places.asyncio, "sleep", lambda s, real=asyncio.sleep: real(0))

    def check(self, presses):
        if self.ctl.user_presses != presses:
            raise Refused("the user took over")

    async def page(self):
        t = geoguessr(self.result, self.played, self.rounds)
        for c in t:
            if c["title"] == "02:42":
                c["title"] = f"{self.left // 60:02}:{self.left % 60:02}"
        return t, self.address

    async def drag(self, a, b): self.ctl.did("drag")
    async def press(self, k): self.ctl.did("press", k)
    async def scroll(self, *a): self.ctl.did("scroll")
    async def zoom_map_out(self): self.ctl.did("map out")
    async def pin(self, place, lat, lon): self.ctl.did("pin", place)

    async def glance(self, settle=False):
        self.n += 1
        return b"%d" % self.n, 50.0

    async def click_at(self, c):
        self.ctl.did("click", c["title"])
        self.result = not self.result
        self.played += self.result

    async def examine(self, system, pictures, ask, props, need):
        self.asked.append((system, len(pictures), ask))
        if "keep" in props:
            return {"keep": True, "true_place": "Peru", "lesson": "In a place game, painted walls and mototaxis mean Peru", "about": "peru"}
        step = self.looks.pop(0) if len(self.looks) > 1 else self.looks[0]
        return {"writing": "Turnpike Rd", "clues": "brick", "answer": "Ennis", "lat": 52.8, "lon": -9.0, "sure": 50, "x": 700, "y": 400, **step}

    def pins(self): return sum(c[0] == "pin" for c in self.ctl.calls)


def test_it_plays_all_the_rounds_and_looks_round_first(monkeypatch):
    g = Game(monkeypatch, [{"next": "zoom"}, {"next": "walk"}, {"next": "guess", "sure": 90}])
    said = go(g.a, "العب")[0]
    assert g.pins() == 5 and "5 جولات" in said and "خلصت اللعبة" in said
    first = g.ctl.calls[:[c[0] for c in g.ctl.calls].index("pin")]
    assert ("press", "=") in first and ("press", "up") in first and sum(c[0] == "drag" for c in first) >= 3
    system, pictures, ask = g.asked[1]
    assert "Turnpike Rd" in ask and "Hangul" in system and g.asked[0][1] == 4  # it keeps what it read, knows the guide, and saw all four sides
    assert "Go North" not in str(g.asked)  # names hidden in the page are not used


def test_it_does_not_guess_from_one_look(monkeypatch):
    g = Game(monkeypatch, [{"next": "guess", "sure": 55}])
    go(g.a, "العب جولة وحدة")
    assert g.pins() == 1 and sum(c == ("press", "up") for c in g.ctl.calls) >= 10


def test_the_clock_is_respected(monkeypatch):
    g = Game(monkeypatch, [{"next": "walk"}], left=20)
    t = [0.0]

    def clock():
        t[0] += 1.0
        return t[0]

    monkeypatch.setattr(places.time, "monotonic", clock)
    go(g.a, "العب جولة وحدة")
    assert g.pins() == 1 and len([a for a in g.asked if "keep" not in a[0]]) <= 3


def test_the_last_round_of_a_challenge_is_left(monkeypatch):
    g = Game(monkeypatch, [{"next": "guess", "sure": 90}], title="World - Challenge - GeoGuessr", address="geoguessr.com/challenge/x")
    assert "الأخيرة إلك" in go(g.a, "العب")[0] and g.pins() == 4


def test_never_against_people(monkeypatch):
    g = Game(monkeypatch, [{"next": "guess", "sure": 90}], title="Duels - GeoGuessr", address="geoguessr.com/duels/x")
    assert go(g.a, "العب") == [NOT_AGAINST_PEOPLE] and not g.ctl.calls


def test_it_stops_when_the_user_takes_the_mouse(monkeypatch):
    g = Game(monkeypatch, [{"next": "walk"}])
    real = g.press

    async def press(k):
        g.ctl.user_presses += 1
        await real(k)

    g.ctl.press = press
    with pytest.raises(Refused):
        go(g.a, "العب")
    assert not g.pins()


def test_it_learns_only_from_a_miss(monkeypatch):
    g = Game(monkeypatch, [{"next": "guess", "sure": 90}])
    go(g.a, "العب جولة وحدة")
    assert not g.a.lessons.items  # 51 km
    monkeypatch.setattr(places, "_kilometres", lambda t: 4000.0 if t == "51 km" else None)
    g = Game(monkeypatch, [{"next": "guess", "sure": 90}])
    go(g.a, "العب جولة وحدة")
    assert len(g.a.lessons.items) == 1


def test_the_guide_is_whole():
    g = places.guide()
    assert all(k in g for k in ("Jordan", "Poland", "Kenya", "Peru", "Japan", "New Zealand", "PLATES", "DRIVING ON THE LEFT")) and len(g) < 20000


class Room(Game):
    """A private OpenGuessr room, with the steps the real page goes through."""

    def __init__(self, monkeypatch, looks=({"next": "guess", "sure": 90},), names=("Rafiq AI", "Ali"), rounds=3, stage="create", path="/multiplayer/host"):
        super().__init__(monkeypatch, looks)
        self.stage, self.path, self.names, self.total, self.round, self.wait, self.typed = stage, path, list(names), rounds, 0, 0, []
        self.ctl.where = lambda: f"Front window: {'Host' if 'multiplayer' in self.path else 'OpenGuessr - Free GeoGuessr Alternative'} - Brave (brave.exe)"
        self.ctl.type_text, self.ctl.open_beside = self.type_text, self.open_beside
        self.told = []
        say = self.a.say
        self.a.say = lambda k, t: (self.told.append(t), say(k, t))

    async def type_text(self, t, **k): self.typed.append(t)

    async def open_beside(self, url):
        self.ctl.did("open", url)
        self.path, self.stage, self.names = "/multiplayer/host", "create", ["Rafiq AI", "Ali"]

    async def page(self):
        b, t = lambda s, **k: el("AXButton", s, 600, 600, 120, 40, **k), lambda s: el("AXStaticText", s, 20, 500, 100, 20)
        self.wait += 1
        out = {"create": [b("Create room")], "join": [b("Join")], "name": [t("Pick a name"), el("AXTextField", "GuestCat", 20, 520, 200, 30), el("AXButton", "Confirm", 300, 540, 80, 30)],
               "lobby": [t("Join with code"), t("9K4-KBS"), b("Start")], "round": [b("Guess", id="confirm-button"), t("00:53")], "locked": [b("Locked in", id="confirm-button"), t("Waiting for Ali.")],
               "result": [b("Locked in", id="confirm-button"), t("51 km"), b("Continue Arrow", id="next-round")], "starting": [t("Starting... 3"), b("Locked in", id="confirm-button")],
               "won": [t("Rafiq AI won!"), b("Locked in", id="confirm-button")]}[self.stage]
        if self.stage not in ("create", "join", "name"):
            out = out + [x for n in self.names for x in (t("Server:"), t(f"{n} joined."))]
        if self.stage in ("lobby", "locked", "starting") and self.wait > 3:  # the friend starts, hands in; the clock counts down
            self.path, self.wait = "/", 0
            self.round += self.stage != "locked"
            self.ctl.user_presses += self.stage == "lobby"  # the user pressed Start
            self.stage = "result" if self.stage == "locked" else "round"
        return out, "openguessr.com" + self.path

    async def click_at(self, c):
        self.ctl.did("click", c["title"])
        self.wait = 0
        self.stage = {"Create room": "name", "Join": "name", "Confirm": "lobby", "Guess": "locked", "Continue Arrow": "won" if self.round == self.total else "starting"}.get(c["title"], self.stage)


@pytest.mark.parametrize("stage,path", [("create", "/multiplayer/host"), ("join", "/multiplayer/join")])
def test_a_private_room_with_friends(monkeypatch, stage, path):
    g = Room(monkeypatch, stage=stage, path=path)
    said = go(g.a, "العب مع صاحبي")[0]
    assert g.typed == [places.NAME] and g.pins() == 3 and "3 جولات" in said and "الفائز أنا" in said
    assert any("9K4-KBS" in t for t in g.told) and "بستنى الباقي…" in g.told


def test_play_with_a_friend_opens_the_room(monkeypatch):
    g = Room(monkeypatch, stage="starting", names=(), path="/")
    go(g.a, "العب مع صاحبي")
    assert ("open", places.HOST) in g.ctl.calls


def test_a_random_match_is_still_refused(monkeypatch):
    # The same address and page as a private room, but the room was never seen.
    g = Room(monkeypatch, stage="round", path="/")
    assert go(g.a, "العب") == [NOT_AGAINST_PEOPLE] and not g.ctl.calls
    g.a.room = ({"Rafiq AI", "Omar"}, places.time.monotonic())  # another room was
    assert go(g.a, "العب") == [NOT_AGAINST_PEOPLE] and not g.ctl.calls


def test_the_next_game_in_the_same_room(monkeypatch):
    g = Room(monkeypatch, stage="round", path="/")
    g.a.room, g.round = ({"Rafiq AI", "Ali"}, places.time.monotonic()), 1
    assert "3 جولات" in go(g.a, "العب")[0]


def test_rafiq_plays_under_its_own_name_only(monkeypatch):
    g = Room(monkeypatch, stage="lobby", names=("GuestCat", "Ali"))
    assert "اسمي" in go(g.a, "العب")[0] and not g.pins()


def test_a_room_the_user_opened(monkeypatch):
    g = Room(monkeypatch, stage="name")
    assert "3 جولات" in go(g.a, "العب")[0] and g.typed == [places.NAME]


def test_a_public_room_is_not_entered(monkeypatch):
    g = Room(monkeypatch, stage="name", path="/multiplayer/join")  # no code was handed in here
    assert "الكود" in go(g.a, "العب")[0] and not g.pins()


def test_someone_else_in_place_of_the_friend(monkeypatch):
    g = Room(monkeypatch)
    real = g.click_at

    async def click_at(c):
        await real(c)
        if c["title"] == "Continue Arrow":
            g.names = ["Rafiq AI", "Stranger"]

    g.ctl.click_at = click_at
    assert "ضد ناس" in go(g.a, "العب مع صاحبي")[0] and g.pins() == 1


def looks(g): return [a for a in g.asked if "walked twice" in a[2]]


def test_it_does_not_walk_for_ever(monkeypatch):
    """It walked four times, stayed unsure and never read a sign."""
    g = Game(monkeypatch, [{"next": "walk", "sure": 40}])
    told = []
    g.a.say = lambda kind, text: told.append(text)
    go(g.a, "العب جولة وحدة")
    did = "".join("w" if "بمشي" in t else "z" if "يافطة" in t else "l" for t in told if "…" in t)
    assert did == "lwwlwwz" + did[7:] and "www" not in did and len(looks(g)) >= 2
    assert ("press", "=") in g.ctl.calls


@pytest.mark.parametrize("answer", [
    {"keep": True, "lesson": "In a place game, wheat plains and straight gravel roads mean North Dakota; the pin was put in Canada."},
    {"keep": False, "lesson": ""},
])
def test_a_far_round_always_teaches(monkeypatch, answer):
    g = Game(monkeypatch, [{"next": "guess", "sure": 90, "clues": "wheat plains, gravel road, wooden poles"}])
    monkeypatch.setattr(places, "_kilometres", lambda t: 920.0 if t == "51 km" else None)
    real = g.examine

    async def examine(system, pictures, ask, props, need):
        return {"true_place": "North Dakota, USA", "about": "plains", **answer} if "keep" in props else await real(system, pictures, ask, props, need)

    g.a.examine = examine
    go(g.a, "العب جولة وحدة")
    kept = [i["text"] for i in g.a.lessons.items]
    assert len(kept) == 1 and "North Dakota" in kept[0] and " pin" not in kept[0]
    assert g.a.lessons.fitting("جيو جسر geoguessr place game") == kept  # and it is there in the next game


@pytest.mark.parametrize("said,rounds", [("يلا يا رفيقي حلو كثير", 5), ("كمل", 5), ("love u", 5), ("خمن هسا", 5), ("خلص بكفي", 1), ("افتح يوتيوب", 1)])
def test_talk_during_a_game(monkeypatch, said, rounds):
    g = Game(monkeypatch, [{"next": "guess", "sure": 90}])
    real, first = g.pin, []

    async def pin(*a):
        if not first:
            first.append(1)
            g.a.tell(said)
        await real(*a)

    g.ctl.pin = pin
    go(g.a, "العب")
    assert g.pins() == rounds and bool(g.a.more) == (said == "افتح يوتيوب")


def test_the_country_is_not_enough(monkeypatch):
    """One look and "Macau, sure" is what made 100 to 500 km: sure means within 50 km."""
    for sure, least, most in ((90, 1, 1), (70, 4, 4), (30, 6, 8)):
        g = Game(monkeypatch, [{"next": "guess", "sure": sure}])
        go(g.a, "العب جولة وحدة")
        n = len([a for a in g.asked if "What is the place" in a[2] or "last look" in a[2]])
        assert least <= n <= most, (sure, n)
    assert "50 km" in places.ASK
