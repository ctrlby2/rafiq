"""Where a place is on a map that is on the screen.

Models know the coordinates of a place well and point at it on a picture badly
(some 2500 km off on a world map). So the program does the pointing: it lays
the coastlines of the world over the picture and works out the spot. It fits
any north-up web map (Web Mercator: Google, Bing, OpenStreetMap...) that shows
enough coast. world.png: land from Natural Earth 1:110m, public domain."""

from __future__ import annotations

import math
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import cv2
import numpy as np


@dataclass
class Fit:
    world: float  # width of the whole world in pixels of the picture
    left: float  # where longitude -180 and the top of the world are
    top: float
    score: float

    def spot(self, lat: float, lon: float) -> tuple[float, float]:
        x = self.left + (lon + 180) / 360 * self.world
        lat = math.radians(max(-85.0, min(85.0, lat)))
        return x, self.top + (1 - math.log(math.tan(math.pi / 4 + lat / 2)) / math.pi) / 2 * self.world

    def place(self, x: float, y: float) -> tuple[float, float]:
        lon = ((x - self.left) / self.world * 360) % 360 - 180
        return math.degrees(2 * math.atan(math.exp(math.pi * (1 - 2 * (y - self.top) / self.world))) - math.pi / 2), lon


@lru_cache(1)
def _land() -> np.ndarray:
    from PIL import Image

    return np.asarray(Image.open(Path(__file__).with_name("world.png")).convert("L"), dtype=np.uint8)


def _dry(rgb: np.ndarray) -> np.ndarray | None:
    """Land 255, sea 0: the sea is the most common bluish colour."""
    c = rgb.astype(np.int16)
    blue = (c[..., 2] > c[..., 0] + 14) & (c[..., 2] >= c[..., 1])
    if blue.mean() < 0.04:
        return None
    q = (rgb[blue] >> 3).astype(np.int32)
    codes, n = np.unique(q[:, 0] << 10 | q[:, 1] << 5 | q[:, 2], return_counts=True)
    top = int(codes[n.argmax()])
    sea = np.array([(top >> 10) * 8 + 4, (top >> 5 & 31) * 8 + 4, (top & 31) * 8 + 4])
    wet = (np.abs(c - sea).max(axis=2) < 22).astype(np.uint8) * 255
    k = max(3, round(min(rgb.shape[:2]) / 60) | 1)  # names and lines written on the sea
    wet = cv2.morphologyEx(wet, cv2.MORPH_CLOSE, np.ones((k, k), np.uint8))
    return 255 - wet


def _match(dry: np.ndarray, world: int, near: tuple[float, float] | None = None, reach: int = 0) -> tuple[float, float, float]:
    """Where the picture lies on a world this wide: score, left, top. near: only
    look around this left and top."""
    h, w = dry.shape
    if near is None:
        land = cv2.resize(_land(), (world, world), interpolation=cv2.INTER_AREA)
        wide = np.concatenate([land] * (2 + w // world), axis=1)[:, :world + w]  # it goes round
        pad = h // 2
        wide = cv2.copyMakeBorder(wide, pad, pad, 0, 0, cv2.BORDER_REPLICATE)
        x0, y0 = 0, pad
    else:
        # Only the part of the world that is needed, as finely as the picture is.
        k, n = _land().shape[0] / world, _land().shape[0]
        x0, y0 = round(-near[0]) - reach, round(near[1]) + reach
        xs = ((np.arange(w + 2 * reach) + x0 + 0.5) * k - 0.5) % n
        ys = np.clip((np.arange(h + 2 * reach) - y0 + 0.5) * k - 0.5, 0, n - 1)
        soft = max(0.4, 0.5 * k)
        land = cv2.GaussianBlur(_land(), (0, 0), soft) if k > 1 else _land()
        wide = cv2.remap(land, *(m.astype(np.float32) for m in np.meshgrid(xs, ys)), cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
        x0 = -x0
    r = cv2.matchTemplate(wide, dry, cv2.TM_CCOEFF_NORMED)
    _, best, _, (x, y) = cv2.minMaxLoc(r)

    def part(a: float, b: float, c: float) -> float:  # the top of a curve through three points
        return 0.0 if a + c - 2 * b >= -1e-9 else max(-0.5, min(0.5, (a - c) / (2 * (a + c - 2 * b))))

    dx = part(r[y, x - 1], best, r[y, x + 1]) if 0 < x < r.shape[1] - 1 else 0.0
    dy = part(r[y - 1, x], best, r[y + 1, x]) if 0 < y < r.shape[0] - 1 else 0.0
    return float(best), (x0 if near is not None else 0) - x - dx, y0 - y - dy


def refine(dry: np.ndarray, about: Fit, reach: int = 8) -> Fit:
    """The same fit to a part of a pixel, at the full size of the picture."""
    s, x, y = _match(cv2.GaussianBlur(dry, (0, 0), 0.8), round(about.world), (about.left, about.top), reach)
    return Fit(round(about.world), x, y, s)


def fit(rgb: np.ndarray, sure: float = 0.66) -> Fit | None:
    """The world under the picture of a map, or None when it does not match."""
    dry = _dry(rgb)
    if dry is None or min(dry.shape) < 40:
        return None
    big, best = max(dry.shape), None
    # Web maps have fixed steps: the world is 256, 512, 1024... pixels wide.
    steps = [Fit(256 * 2 ** z, 0, 0, 0) for z in range(8) if 0.8 * big <= 256 * 2 ** z <= 9 * big]
    for f in steps:
        k = min(1.0, (150 if f.world <= 2048 else 260) / big)
        small = cv2.resize(dry, None, fx=k, fy=k, interpolation=cv2.INTER_AREA)
        s, x, y = _match(small, round(f.world * k))
        good = refine(dry, Fit(f.world, x * f.world / round(f.world * k), y * f.world / round(f.world * k), s), max(6, round(2.5 / k)))
        if best is None or good.score > best.score:
            best = good
    if best and best.score >= max(sure, 0.8):
        return best
    best = None  # another kind of map: any size
    for size, worlds in ((90, [2 ** (i / 16) for i in range(-3, 49)]), (260, None)):
        k = min(1.0, size / big)
        small = cv2.resize(dry, None, fx=k, fy=k, interpolation=cv2.INTER_AREA)
        if worlds is None:
            worlds = [best.world / big * 2 ** (i / 160) for i in range(-10, 11)]
        found = []
        for r in worlds:
            n = round(r * big * k)
            if n >= 60:
                s, x, y = _match(small, n)
                found.append(Fit(n / k, x / k, y / k, s))
        best = max(found, key=lambda f: f.score, default=None)
        if best is None:
            return None
    step = 256 * 2 ** round(math.log2(best.world / 256))
    if abs(best.world / step - 1) < 0.03:
        k = step / best.world
        good = refine(dry, Fit(step, best.left * k, best.top * k, 0), 24)
        best = good if good.score >= best.score - 0.05 else best
    return best if best.score >= sure else None


def zoomed(before: np.ndarray, after: np.ndarray, at: tuple[float, float]) -> int | None:
    """How many steps a map was zoomed in with the mouse at a point: each step
    doubles it about that point. None: the pictures do not fit together."""
    h, w = after.shape[:2]
    x, y = at
    soft = lambda im: cv2.GaussianBlur(im, (0, 0), 2.0).astype(np.float32)  # noqa: E731
    now, best = soft(after), (0.0, None)
    for n in range(4):
        k = 2.0 ** n
        was = soft(cv2.warpAffine(before, np.float32([[k, 0, x - k * x], [0, k, y - k * y]]), (w, h), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE))
        a, b = was - was.mean(axis=(0, 1)), now - now.mean(axis=(0, 1))
        score = float((a * b).sum() / (math.sqrt(float((a * a).sum() * (b * b).sum())) + 1e-6))
        if score > best[0] + (0.02 if n else 0):
            best = (score, n)
    return best[1] if best[0] > 0.35 else None


def closer(rgb: np.ndarray, before: Fit, at: tuple[float, float], steps: int = 1) -> Fit:
    """The fit after zooming in. The point under the mouse stays where it is;
    coasts in sight correct the place, as long as the coastline is fine enough."""
    k, (x, y) = 2 ** steps, at
    new = Fit(before.world * k, x - k * (x - before.left), y - k * (y - before.top), before.score)
    if new.world > 4096:
        return new
    dry = _dry(rgb)
    if dry is None or not 0.1 < float((dry > 127).mean()) < 0.9:
        return new  # inland: nothing to compare with
    seen = refine(dry, new, 5)
    return seen if seen.score >= 0.86 else new
