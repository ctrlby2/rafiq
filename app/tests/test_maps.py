import asyncio
import json
import math

import cv2
import httpx
import numpy as np
import pytest

from rafiq import control, maps
from rafiq.agent import Agent
from rafiq.control import Refused
from test_control import FakeControls, ctl, el, run  # noqa: F401
from test_lessons import agent, go


def picture(world: int, west: float, north: float, w: int, h: int, land=(230, 240, 220), sea=(144, 192, 249)) -> tuple[np.ndarray, maps.Fit]:
    m = cv2.resize(maps._land(), (world, world), interpolation=cv2.INTER_AREA) > 127
    f = maps.Fit(world, 0, 0, 1)
    x, y = (int(v) for v in f.spot(north, west))
    m = np.concatenate([m, m], axis=1)[y:y + h, x:x + w]
    im = np.where(m[..., None], np.array(land), np.array(sea)).astype(np.uint8)
    cv2.putText(im, "Indian Ocean", (w // 3, h // 2), cv2.FONT_HERSHEY_SIMPLEX, 0.4, (60, 90, 160), 1)
    return im, maps.Fit(world, -x, -y, 1)


@pytest.mark.parametrize("world,west,north,w,h", [(512, -130, 75, 410, 280), (512, 40, 75, 300, 280), (1024, -20, 72, 700, 500), (2048, 20, 60, 900, 600)])
def test_the_coasts_tell_where_things_are(world, west, north, w, h):
    im, true = picture(world, west, north, w, h)
    f = maps.fit(im)
    assert f and abs(f.world / world - 1) < 0.02
    for lat, lon in ((37, 128), (31.9, 35.9), (-1, 37)):
        (x, y), (a, b) = f.spot(lat, lon), true.spot(lat, lon)
        dx = (x - a + world / 2) % world - world / 2
        assert math.hypot(dx, y - b) < 4 + world / 250
    lat, lon = f.place(*f.spot(31.9, 35.9))
    assert abs(lat - 31.9) < 0.01 and abs(lon - 35.9) < 0.01


def test_no_map_no_match():
    rng = np.random.default_rng(1)
    noise = cv2.resize(rng.integers(0, 255, (12, 16, 3), dtype=np.uint8), (400, 300), interpolation=cv2.INTER_CUBIC)
    assert maps.fit(noise) is None and maps.fit(np.full((300, 400, 3), 200, np.uint8)) is None


class WebMap:
    """A small web map in a page: the wheel zooms about the mouse, a drag moves it."""

    def __init__(self, ctl, monkeypatch, w=480, h=300, world=1024, least=1024, zooms=True, lat=10.0, lon=0.0):
        self.w, self.h, self.world, self.least, self.zooms, self.clicked, self.lines = w, h, world, least, zooms, None, []
        x, y = maps.Fit(world, 0, 0, 1).spot(lat, lon)
        self.left, self.top = w / 2 - x, h / 2 - y
        ctl.controls = FakeControls([el("AXButton", "Map settings", 5, 5, 20, 20), el("AXGroup", "Map", 0, 81, 1360, 639), el("AXGroup", "Map", 860, 300, w, h)])
        monkeypatch.setattr(ctl, "_glide", lambda x, y: None)
        monkeypatch.setattr(ctl, "_map_picture", lambda box: self.picture())
        monkeypatch.setattr(ctl, "_do", self.do)
        monkeypatch.setattr(control.asyncio, "sleep", lambda s, real=asyncio.sleep: real(0))
        rng = np.random.default_rng(3)  # forests, borders and the like, that lie still on the ground
        self.ground = cv2.resize(rng.integers(-14, 14, (256, 256), dtype=np.int16).astype(np.float32), (2048, 2048), interpolation=cv2.INTER_CUBIC)

    def fit(self): return maps.Fit(self.world, self.left, self.top, 1)

    def picture(self):
        k = 2048 / self.world
        xs, ys = ((np.arange(self.w) - self.left + 0.5) * k - 0.5) % 2048, np.clip((np.arange(self.h) - self.top + 0.5) * k - 0.5, 0, 2047)
        at = [m.astype(np.float32) for m in np.meshgrid(xs, ys)]
        land, ground = cv2.remap(maps._land(), *at, cv2.INTER_LINEAR) > 127, cv2.remap(self.ground, *at, cv2.INTER_LINEAR)
        im = np.where(land[..., None], np.array((200, 235, 215)) + ground[..., None], np.array((115, 210, 232))).clip(0, 255).astype(np.uint8)
        cv2.putText(im, "Some Ocean", (self.w // 3, self.h // 2), cv2.FONT_HERSHEY_SIMPLEX, 0.4, (60, 90, 160), 1)  # writing does not grow
        return im

    async def do(self, line, frame=None, targets=(), what="", glide=None):
        verb, *n = line.split()
        n = [int(v) for v in n]
        self.lines.append(line)
        if verb == "scroll" and self.zooms:
            k = 2.0 if n[3] < 0 else 0.5
            if self.world * k >= self.least:
                x, y = n[0] - 860, n[1] - 300
                self.world, self.left, self.top = int(self.world * k), x - k * (x - self.left), y - k * (y - self.top)
        elif verb == "drag":
            self.left, self.top = self.left + n[2] - n[0], self.top + n[3] - n[1]
        elif verb == "click":
            self.clicked = self.fit().place(n[0] - 860, n[1] - 300)


def km(a, b):
    (p, q), (r, s) = ([math.radians(v) for v in t] for t in (a, b))
    return 6371 * 2 * math.asin(math.sqrt(math.sin((r - p) / 2) ** 2 + math.cos(p) * math.cos(r) * math.sin((s - q) / 2) ** 2))


PLACES = [(37.57, 126.98), (31.95, 35.93), (22.13, 113.56), (46.9, -110.4), (27.47, 89.64), (25.32, 51.53), (52.4, 0.3), (-33.9, 18.4), (-12.05, -77.04), (64.1, -21.9),
          (-41.3, 174.8), (55.75, 37.6), (1.3, 103.8), (-1.29, 36.8), (61.2, -149.9), (19.4, -99.1), (-34.6, -58.4), (40.4, -3.7), (59.9, 10.75), (35.7, 139.7)]


@pytest.mark.parametrize("lat,lon", PLACES)
def test_the_pin_is_close(ctl, monkeypatch, lat, lon):
    """One pixel of a map of the world is 40 km: it zooms in on the place first."""
    m = WebMap(ctl, monkeypatch)
    run(ctl.pin("there", lat, lon))
    assert km(m.clicked, (lat, lon)) < 8 and m.world >= 12000


def test_a_map_left_zoomed_in_far_away(ctl, monkeypatch):
    m = WebMap(ctl, monkeypatch, world=16384, lat=48.0, lon=2.0)
    run(ctl.pin("Seoul", 37.5, 127))
    assert km(m.clicked, (37.5, 127)) < 8


def test_a_map_that_cannot_zoom(ctl, monkeypatch):
    m = WebMap(ctl, monkeypatch, w=410, h=280, world=512, least=512, zooms=False)
    run(ctl.pin("Seoul", 37.5, 127))
    assert km(m.clicked, (37.5, 127)) < 50 and m.world == 512


def test_what_cannot_be_pinned(ctl, monkeypatch):
    WebMap(ctl, monkeypatch)
    with pytest.raises(Refused):
        run(ctl.pin("nowhere", 120, 0))
    ctl.controls = FakeControls([])
    with pytest.raises(Refused):
        run(ctl.pin("Seoul", 37.5, 127))


def test_it_looks_closely_before_it_guesses(monkeypatch):
    guess = ("click", {"target": 'Button "GUESS"', "x": 9, "y": 9})
    a, ctl, asked = agent(monkeypatch, [guess], [("decide", {"question": "where?"})], [("pin_on_map", {"place": "Paris", "lat": 48, "lon": 2})],
                          [("pin_on_map", {"place": "Seoul", "lat": 37.5, "lon": 127, "last": True})], [guess], [guess], "DONE")
    a.cfg.see_screen = True

    async def pin(place, lat, lon):
        ctl.did("pin", place)
        return "clicked the map"

    async def think(q):
        a.spot = (37.57, 126.98)
        return "Answer: Seoul"

    ctl.pin, a._think = pin, think
    go(a, "العب جولة")
    did = [c[:2] for c in ctl.calls]
    assert did == [("pin", "Seoul"), ("click", 'Button "GUESS"')]  # not before deciding, not in Paris, and once for each decision


def test_the_closer_look_sends_the_views_and_gives_numbers(monkeypatch):
    a, ctl, _ = agent(monkeypatch, "DONE")
    a.cfg.see_screen = True
    sent = []

    def answer(req):
        sent.append(json.loads(req.content))
        out = {"clues": "Korean signs", "answer": "Seoul", "is_place": True, "lat": 37.57, "lon": 126.98}
        return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": json.dumps(out)}]}}]})

    async def go_():
        a.http = httpx.AsyncClient(transport=httpx.MockTransport(answer))
        return await a._think("which country?")

    said = asyncio.run(go_())
    assert "lat 37.57, lon 126.98" in said and a.spot == (37.57, 126.98)
    assert "inlineData" in sent[0]["contents"][0]["parts"][0] and len(a.pictures) == 1
