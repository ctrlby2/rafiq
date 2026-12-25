"""Turn simple shapes into mouse strokes. Pure geometry, no Windows calls."""

from __future__ import annotations

import math

SPACE = (1000.0, 560.0)  # the canvas the model draws on
MAX_SHAPES = 80
# Paint's palette in its on-screen order, the same in every display language.
PALETTE = ["black", "gray", "darkred", "red", "orange", "yellow", "green", "turquoise", "indigo", "purple",
           "white", "lightgray", "brown", "rose", "gold", "lightyellow", "lime", "lightturquoise", "bluegray", "lavender"]
# The same colours as numbers.
RGB = [(0, 0, 0), (127, 127, 127), (136, 0, 21), (237, 28, 36), (255, 127, 39), (255, 242, 0), (34, 177, 76), (0, 162, 232), (63, 72, 204), (163, 73, 164),
       (255, 255, 255), (195, 195, 195), (185, 122, 87), (255, 174, 201), (255, 201, 14), (239, 228, 176), (181, 230, 29), (153, 217, 234), (112, 146, 190), (200, 191, 231)]
_ALIASES = {"blue": "indigo", "darkblue": "indigo", "pink": "rose", "lightblue": "lightturquoise", "skyblue": "lightturquoise",
            "cyan": "turquoise", "lightgreen": "lime", "violet": "purple", "grey": "gray", "lightgrey": "lightgray", "beige": "lightyellow"}

Point = tuple[float, float]


def color_index(name: str | None) -> int:
    n = (name or "black").lower().replace(" ", "").replace("-", "").replace("_", "")
    n = _ALIASES.get(n, n)
    return PALETTE.index(n) if n in PALETTE else 0


def _num(s: dict, *names: str) -> list[float]:
    out = [float(s[n]) for n in names]
    if not all(math.isfinite(v) for v in out):
        raise ValueError("shape numbers must be finite")
    return out


def _points(s: dict) -> list[Point]:
    raw = s.get("points") or []
    if raw and not isinstance(raw[0], (list, tuple)):  # a flat x, y, x, y list
        raw = list(zip(raw[::2], raw[1::2]))
    pts = [(float(p[0]), float(p[1])) for p in raw][:200]
    if len(pts) < 2 or not all(math.isfinite(v) for p in pts for v in p):
        raise ValueError("points needs at least two [x, y] pairs")
    return pts


def _smooth(p: list[Point], per: int = 10) -> list[Point]:
    """Catmull-Rom through every point."""
    if len(p) < 3:
        return p
    out = [p[0]]
    for i in range(len(p) - 1):
        a, b, c, d = p[max(i - 1, 0)], p[i], p[i + 1], p[min(i + 2, len(p) - 1)]
        for n in range(1, per + 1):
            t = n / per
            out.append(tuple(0.5 * (2 * b[k] + (c[k] - a[k]) * t + (2 * a[k] - 5 * b[k] + 4 * c[k] - d[k]) * t * t
                                    + (3 * b[k] - a[k] - 3 * c[k] + d[k]) * t**3) for k in (0, 1)))
    return out


def stroke(s: dict) -> tuple[list[Point], Point | None]:
    """(the outline, a point inside it when it is closed)."""
    kind = str(s.get("shape", "")).lower()
    if kind in ("circle", "ellipse"):
        if kind == "circle":
            x, y, rx = _num(s, "x", "y", "r")
            ry = rx
        else:
            x, y, rx, ry = _num(s, "x", "y", "rx", "ry")
        pts = [(x + rx * math.cos(a), y + ry * math.sin(a)) for a in (2 * math.pi * i / 64 for i in range(66))]
        return pts, (x, y)
    if kind in ("rect", "rectangle"):
        x, y, w, h = _num(s, "x", "y", "w", "h")
        return [(x, y), (x + w, y), (x + w, y + h), (x, y + h), (x, y)], (x + w / 2, y + h / 2)
    pts = _points(s)
    if kind == "polygon":
        inside = (sum(p[0] for p in pts) / len(pts), sum(p[1] for p in pts) / len(pts))
        return [*pts, pts[0]], inside
    if kind == "curve":
        return _smooth(pts), None
    if kind in ("line", "polyline"):
        return pts, None
    raise ValueError(f"unknown shape {kind!r}")


def fit(rect: tuple[float, float, float, float], margin: float = 8) -> tuple[float, float, float]:
    """(scale, left, top) placing SPACE inside a screen rectangle x, y, w, h."""
    x, y, w, h = rect
    k = min((w - 2 * margin) / SPACE[0], (h - 2 * margin) / SPACE[1])
    if k <= 0.05:
        raise ValueError("the canvas is too small to draw on")
    return k, x + (w - SPACE[0] * k) / 2, y + (h - SPACE[1] * k) / 2


def to_screen(p: Point, place: tuple[float, float, float]) -> Point:
    k, left, top = place
    x, y = min(max(p[0], 0), SPACE[0]), min(max(p[1], 0), SPACE[1])
    return left + x * k, top + y * k


def dense(pts: list[Point], step: float = 9) -> list[Point]:
    """Screen points no further than `step` pixels apart."""
    out = [pts[0]]
    for a, b in zip(pts, pts[1:]):
        n = max(1, math.ceil(math.dist(a, b) / step))
        out += [(a[0] + (b[0] - a[0]) * i / n, a[1] + (b[1] - a[1]) * i / n) for i in range(1, n + 1)]
    return out
