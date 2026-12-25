"""Turns a picture into what a hand can draw: closed outlines and one colour each.

The picture is cut into a few flat colours. Every patch becomes an outline and
a point inside it to fill, ordered so that a patch is drawn after the one it
lies on. Pure image work, no Windows calls.
"""

from __future__ import annotations

from dataclasses import dataclass

import cv2
import numpy as np

COLORS = 22

WHITE = -1  # the paper's own colour, to take something away
SLOTS = 10  # so many mixed colours Paint keeps
MIXES = 15  # one takes most of a second

Op = tuple  # ("color", index) | ("line", [(x, y), ...]) | ("fill", (x, y), area), in canvas pixels


@dataclass
class Plan:
    colors: list[tuple[int, int, int]]
    ops: list[Op]
    size: tuple[int, int]  # width, height
    result: np.ndarray  # what the canvas should look like, BGR


def _paper(img: np.ndarray, plain: float = 0.72) -> np.ndarray | None:
    """What belongs to an even background, or None when there is none."""
    h, w = img.shape[:2]
    lab = cv2.cvtColor(img, cv2.COLOR_BGR2LAB).astype(np.float32)
    rim = np.concatenate([lab[:3].reshape(-1, 3), lab[-3:].reshape(-1, 3), lab[:, :3].reshape(-1, 3), lab[:, -3:].reshape(-1, 3)])
    mid = np.median(rim, axis=0)
    if (np.linalg.norm(rim - mid, axis=1) < 14).mean() < plain:
        return None
    near = (np.linalg.norm(lab - mid, axis=2) < 11).astype(np.uint8)
    n, lab_, st, _ = cv2.connectedComponentsWithStats(near, connectivity=4)
    out = np.zeros((h, w), bool)
    for i in range(1, n):  # only what reaches the edge: a white eye is not paper
        x, y, ww, hh, _a = st[i]
        if x == 0 or y == 0 or x + ww == w or y + hh == h:
            out |= lab_ == i
    return out


def _cut_out(img: np.ndarray) -> np.ndarray:
    """The background of a photo: whatever GrabCut finds around the middle."""
    h, w = img.shape[:2]
    k = 360 / max(h, w)
    s = cv2.resize(img, None, fx=k, fy=k, interpolation=cv2.INTER_AREA)
    m = np.zeros(s.shape[:2], np.uint8)
    b, f = np.zeros((1, 65)), np.zeros((1, 65))
    sh, sw = s.shape[:2]
    cv2.grabCut(s, m, (int(sw * 0.04), int(sh * 0.04), int(sw * 0.92), int(sh * 0.92)), b, f, 4, cv2.GC_INIT_WITH_RECT)
    back = ((m == 0) | (m == 2)).astype(np.uint8)
    if not 0.08 < back.mean() < 0.9:  # no clear subject: draw all of it
        return np.zeros((h, w), bool)
    return cv2.resize(back, (w, h), interpolation=cv2.INTER_NEAREST).astype(bool)


def _subject(img: np.ndarray, box: tuple[int, int]) -> tuple[np.ndarray, np.ndarray]:
    """The picture cut to its subject and sized to fit the box, and its paper."""
    k = 700 / max(img.shape[:2])
    img = cv2.resize(img, None, fx=k, fy=k, interpolation=cv2.INTER_CUBIC if k > 1 else cv2.INTER_AREA)
    paper = _paper(img)
    if paper is None:
        paper = _cut_out(img)
    solid = cv2.morphologyEx((~paper).astype(np.uint8), cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
    n, lb, st, _ = cv2.connectedComponentsWithStats(solid)
    big = [i for i in range(1, n) if st[i][4] > 0.01 * solid.sum()]  # not dust or a small caption
    x1, y1, x2, y2 = 0, 0, img.shape[1], img.shape[0]
    if big and paper.any():
        x1, y1 = max(0, min(st[i][0] for i in big) - 4), max(0, min(st[i][1] for i in big) - 4)
        x2, y2 = min(x2, max(st[i][0] + st[i][2] for i in big) + 4), min(y2, max(st[i][1] + st[i][3] for i in big) + 4)
    img, paper = img[y1:y2, x1:x2], paper[y1:y2, x1:x2]
    k = min(box[0] / img.shape[1], box[1] / img.shape[0])
    size = (max(8, int(img.shape[1] * k)), max(8, int(img.shape[0] * k)))
    soft = cv2.GaussianBlur(cv2.resize(paper.astype(np.float32), size, interpolation=cv2.INTER_CUBIC), (0, 0), 1.0)
    return cv2.resize(img, size, interpolation=cv2.INTER_CUBIC if k > 1 else cv2.INTER_AREA), soft > 0.5


def _flat(img: np.ndarray, paper: np.ndarray, colors: int) -> tuple[np.ndarray, np.ndarray]:
    """(the colour number of each pixel, 255 for paper; the colours in LAB)."""
    img = cv2.addWeighted(img, 1.35, cv2.GaussianBlur(img, (0, 0), 2.2), -0.35, 0)  # a picture that was made larger is soft
    for _ in range(2):  # even areas, sharp edges
        img = cv2.bilateralFilter(img, 7, 26, 5)
    lab = cv2.cvtColor(img, cv2.COLOR_BGR2LAB).astype(np.float32)
    # Colours are taken from even places only. A blurred edge between two
    # colours then falls to one of them and leaves no third colour in between.
    k3 = np.ones((3, 3), np.uint8)
    edge = np.linalg.norm(cv2.dilate(lab, k3) - cv2.erode(lab, k3), axis=2)
    even = ~paper & (edge < 9)
    if even.sum() < 0.1 * max(1, (~paper).sum()):
        even = ~paper
    body = lab[even] if even.any() else lab.reshape(-1, 3)
    rng = np.random.default_rng(1)
    # Small strong colours count too: blue eyes or a red tie say more about a
    # subject than one more shade of its largest area.
    _, bins, size = np.unique((body // 10).astype(np.int32), axis=0, return_inverse=True, return_counts=True)
    odds = 1 / np.sqrt(size[bins.ravel()])
    sample = body[rng.choice(len(body), min(len(body), 24000), replace=False, p=odds / odds.sum())]
    cv2.setRNGSeed(1)
    n = min(colors * 2, len(np.unique(sample.round(), axis=0)))
    _, _who, mid = cv2.kmeans(sample, n, None, (3, 30, 0.4), 3, cv2.KMEANS_PP_CENTERS)
    every = body[rng.choice(len(body), min(len(body), 24000), replace=False)]
    many = np.bincount(np.stack([np.linalg.norm(every - c, axis=1) for c in mid]).argmin(0), minlength=n) / len(every)
    keep: list[np.ndarray] = [mid[many.argmax()]]
    far = np.linalg.norm(mid - keep[0], axis=1)
    while len(keep) < colors:
        score = np.where((many > 0.0015) & (far > 11), np.sqrt(many) * far, 0)
        i = int(score.argmax())
        if not score[i]:
            break
        keep.append(mid[i])
        far = np.minimum(far, np.linalg.norm(mid - mid[i], axis=1))
    mid = np.array(keep, np.float32)
    blurred = ~even | (edge >= 9)
    ids = _crisp(lab, paper, blurred, mid)
    # A detail too small to have an even place, like a green eye, is still far
    # from every colour so far.
    deep = cv2.erode((~paper).astype(np.uint8), np.ones((5, 5), np.uint8)) > 0
    for _ in range(4):
        off = np.linalg.norm(lab - mid[ids], axis=2)
        miss = cv2.morphologyEx(((off > 26) & deep).astype(np.uint8), cv2.MORPH_OPEN, np.ones((2, 2), np.uint8)) > 0
        if miss.sum() < 14:
            break
        px = lab[miss]
        bins, where, size = np.unique((px // 24).astype(np.int32), axis=0, return_inverse=True, return_counts=True)
        if size.max() < 10:
            break
        mid = np.vstack([mid, np.median(px[where.ravel() == size.argmax()], axis=0)[None]]).astype(np.float32)
        ids = _crisp(lab, paper, blurred, mid)
    ids[paper] = 255
    return ids, mid


def _crisp(lab: np.ndarray, paper: np.ndarray, blurred: np.ndarray, mid: np.ndarray) -> np.ndarray:
    """The colour number of each pixel. On a blurred border a pixel is a mix of
    the colours beside it: it gets one of those, never a third one. A thin line
    that is no such mix, like a lash or a sign on a button, keeps its own."""
    white = np.array([255, 128, 128], np.float32)
    far = np.stack([np.linalg.norm(lab - c, axis=2) for c in mid])
    ids = far.argmin(0).astype(np.uint8)
    calm = ids.copy()
    calm[blurred | paper] = 254
    k = np.ones((17, 17), np.uint8)
    ys, xs = np.nonzero(blurred & ~paper)
    if not len(ys):
        return ids
    here = np.stack([cv2.dilate((calm == c).astype(np.uint8), k)[ys, xs] > 0 for c in range(len(mid))] + [cv2.dilate(paper.astype(np.uint8), k)[ys, xs] > 0])
    px, own = lab[ys, xs], far[:, ys, xs]
    near = np.where(here[:-1], own, 1e6)
    pick, mixed = near.argmin(0), np.zeros(len(ys), bool)
    ends = np.vstack([mid, white[None]])
    for a in range(len(ends)):
        for b in range(a + 1, len(ends)):
            both = np.nonzero(here[a] & here[b] & ~mixed)[0]
            if not len(both):
                continue
            way = ends[b] - ends[a]
            t = np.clip((px[both] - ends[a]) @ way / max(float(way @ way), 1e-6), 0, 1)
            mixed[both] = np.linalg.norm(px[both] - ends[a] - t[:, None] * way, axis=1) < 12
    take = near.min(0) < 1e6
    take &= mixed | (near.min(0) < own.min(0) + 6)
    ids[ys[take], xs[take]] = pick[take]
    return ids


def plan(img: np.ndarray, box: tuple[int, int], colors: int = COLORS, limit: int = 480, own: list[tuple[int, int, int]] = (), mixes: int = MIXES) -> Plan:
    """How to draw a BGR picture inside a box of canvas pixels. `own` are the
    colours that Paint has already; every other one has to be mixed, and Paint
    keeps only the last ten, so at most about `mixes` are asked for."""
    img, paper = _subject(img, box)
    ids, mid = _flat(img, paper, colors)
    ready = _lab(own) if own else np.zeros((0, 3), np.float32)
    for c in range(len(mid)):
        if len(ready) and (d := np.linalg.norm(ready - mid[c], axis=1)).min() < 7:
            mid[c] = ready[d.argmin()]
    has = [bool(len(ready)) and np.linalg.norm(ready - m, axis=1).min() < 0.5 for m in mid]
    _dust(ids, mid)
    while True:
        batches = _order(ids, len(mid), limit)
        kept: list[int] = []
        asked = 0
        for c, _g in batches:
            if not has[c] and c not in kept:
                asked, kept = asked + 1, [*kept, c][-SLOTS:]
        if not own or asked <= mixes:
            break
        # Too many: the colour that will be missed least goes to its nearest one.
        many = np.bincount(ids[ids != 255], minlength=len(mid))
        apart = np.linalg.norm(mid[:, None] - mid[None], axis=2)
        apart[:, many == 0] = apart[many == 0] = 1e9
        np.fill_diagonal(apart, 1e9)
        loss = np.where((many > 0) & ~np.array(has), np.sqrt(many) * apart.min(1), np.inf)
        for c in np.argsort(loss)[: max(1, (asked - mixes) // 6)]:
            if np.isfinite(loss[c]) and many[apart[c].argmin()]:
                ids[ids == c] = apart[c].argmin()
        _dust(ids, mid)

    h, w = ids.shape
    bgr = cv2.cvtColor(mid.clip(0, 255).astype(np.uint8)[None], cv2.COLOR_LAB2BGR)[0]
    for c in range(len(mid)):
        if has[c]:
            bgr[c] = own[int(np.linalg.norm(ready - mid[c], axis=1).argmin())][::-1]
    # Drawn here first, with Paint's rules, to find where the bucket has to go.
    out = np.full((h, w, 3), 255, np.uint8)
    ops: list[Op] = []
    for c, group in batches:
        ink = tuple(int(v) for v in bgr[c])
        ops.append(("color", c))
        for line, _b, _i in group:
            cv2.polylines(out, [line.astype(np.int32)], True, ink, 1)
            pts = [(int(a), int(b)) for a, b in line[:, 0]]
            ops.append(("line", [*pts, pts[0]]))
        for _l, (x, y, ww, hh), inner in group:
            for _try in range(40):
                left = (inner & (out[y : y + hh, x : x + ww] != ink).any(axis=2)).astype(np.uint8)
                if left.sum() < 4:
                    break
                far = cv2.distanceTransform(np.pad(left, 1), cv2.DIST_L1, 3)[1:-1, 1:-1]
                if far.max() < 1.9:
                    break
                sy, sx = np.unravel_index(far.argmax(), far.shape)
                at = (int(x + sx), int(y + sy))
                area = cv2.floodFill(out, None, at, ink, flags=4)[0]
                ops.append(("fill", at, area))
    ops += _touch_up(out, ids, mid, bgr, [c for c in range(len(mid)) if has[c]] + kept if own else list(range(len(mid))))
    return Plan([(int(b[2]), int(b[1]), int(b[0])) for b in bgr], ops, (w, h), out)


def _lab(rgb: list[tuple[int, int, int]]) -> np.ndarray:
    return cv2.cvtColor(np.array([[c[::-1] for c in rgb]], np.uint8), cv2.COLOR_BGR2LAB)[0].astype(np.float32)


def _dust(ids: np.ndarray, mid: np.ndarray) -> None:
    """Small faint patches go to what is around them."""
    h, w = ids.shape
    white = np.array([255, 128, 128], np.float32)
    for _ in range(2):
        for c in range(len(mid)):
            n, lb, st, _c = cv2.connectedComponentsWithStats((ids == c).astype(np.uint8), connectivity=4)
            for i in range(1, n):
                x, y, ww, hh, a = st[i]
                if a > 700:
                    continue
                y1, y2, x1, x2 = max(0, y - 1), min(h, y + hh + 1), max(0, x - 1), min(w, x + ww + 1)
                m = (lb[y1:y2, x1:x2] == i).astype(np.uint8)
                ring = (cv2.dilate(m, np.ones((3, 3), np.uint8)) > 0) & (m == 0)
                near = np.bincount(ids[y1:y2, x1:x2][ring], minlength=256)
                o = int(near.argmax())
                if not near[o]:
                    continue
                contrast = float(np.linalg.norm(mid[c] - (white if o == 255 else mid[o])))
                if a < 9 or a * contrast < 900:
                    ids[y1:y2, x1:x2][m > 0] = o


def _order(ids: np.ndarray, colors: int, limit: int) -> list[tuple[int, list]]:
    """The patches as (colour, [(outline, box, inside)]), so that each comes
    after the ones it lies on and a colour is taken up as rarely as possible."""
    found = []
    for c in range(colors):
        n, lb, st, _c = cv2.connectedComponentsWithStats((ids == c).astype(np.uint8), connectivity=4)
        found += [(int(st[i][4]), c, lb, i, st[i]) for i in range(1, n) if st[i][4] >= 9]
    found.sort(key=lambda f: -f[0])
    shapes = []
    for _a, c, lb, i, (x, y, ww, hh, _n) in found[: limit - 10]:
        mask = np.zeros((hh + 2, ww + 2), np.uint8)
        mask[1:-1, 1:-1] = lb[y : y + hh, x : x + ww] == i
        cs, _h = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
        line = max(cs, key=len)
        full = np.zeros_like(mask)
        cv2.drawContours(full, [line], -1, 1, -1)
        shapes.append((int(full.sum()), c, cv2.approxPolyDP(line, 0.75, True) + (x - 1, y - 1), (x, y, ww, hh), full[1:-1, 1:-1] > 0))
    shapes.sort(key=lambda o: -o[0])  # what surrounds comes before what lies in it
    top = np.full(ids.shape, -1, np.int32)
    wait: list[tuple[int, set]] = []
    for k, (_f, c, _l, (x, y, ww, hh), inner) in enumerate(shapes):
        part = top[y : y + hh, x : x + ww]
        wait.append((c, {int(v) for v in np.unique(part[inner])} - {-1}))
        part[inner] = k

    # The whole shape in its main colour comes first, so a gap between two
    # patches never shows the white paper.
    out: list[tuple[int, list]] = []
    body = (ids != 255).astype(np.uint8)
    if body.any():
        under = []
        n, lb, st, _c = cv2.connectedComponentsWithStats(body, connectivity=4)
        for i in sorted(range(1, n), key=lambda i: -st[i][4])[:10]:
            x, y, ww, hh, a = (int(v) for v in st[i])
            if a < 150:
                continue
            inner = lb[y : y + hh, x : x + ww] == i
            cs, _h = cv2.findContours(np.pad(inner.astype(np.uint8), 1), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
            under.append((cv2.approxPolyDP(max(cs, key=len), 0.6, True) + (x - 1, y - 1), (x, y, ww, hh), inner))
        if under:
            out.append((int(np.bincount(ids[ids != 255], minlength=colors).argmax()), under))

    left, done = set(range(len(shapes))), set()
    while left:
        free: dict[int, list[int]] = {}
        for k in left:
            if wait[k][1] <= done:
                free.setdefault(wait[k][0], []).append(k)
        rest = np.bincount([wait[k][0] for k in left], minlength=colors)
        if out and out[-1][0] in free:
            c = out[-1][0]
        else:  # a colour that is finished with this, or else the one with the most to do
            c = max(free, key=lambda c: (len(free[c]) == rest[c], len(free[c])))
        group = [(shapes[k][2], shapes[k][3], shapes[k][4]) for k in sorted(free[c])]
        if out and out[-1][0] == c:
            out[-1][1].extend(group)
        else:
            out.append((c, group))
        done |= set(free[c])
        left -= done
    return out


def _touch_up(out: np.ndarray, ids: np.ndarray, mid: np.ndarray, bgr: np.ndarray, at_hand: list[int], most: int = 450) -> list[Op]:
    """Pencil strokes for what outlines and fills left wrong: the inside of a
    thin line, dots on a border. What stands out most comes first."""
    swap = np.arange(256, dtype=np.uint8)  # no colour is mixed for a few dots
    for c in range(len(mid)):
        if at_hand and c not in at_hand:
            swap[c] = min(at_hand, key=lambda o: float(np.linalg.norm(mid[c] - mid[o])))
    exact = np.full_like(out, 255)
    exact[ids != 255] = bgr[ids[ids != 255]]
    same = (out == exact).all(axis=2)
    ids = swap[ids]
    want = np.full_like(out, 255)
    body = ids != 255
    want[body] = bgr[ids[body]]
    now, new, best = (cv2.cvtColor(v, cv2.COLOR_BGR2LAB).astype(np.float32) for v in (out, want, exact))
    off = np.linalg.norm(now - best, axis=2) - np.linalg.norm(new - best, axis=2)  # what a stroke would win
    off[same] = 0
    todo = []
    for c in np.unique(ids[off > 14]):
        part = ((off > 14) & (ids == c)).astype(np.uint8)
        n, lb, st, _ = cv2.connectedComponentsWithStats(part, connectivity=8)
        weight = np.bincount(lb.ravel(), weights=np.where(part > 0, off, 0).ravel(), minlength=n)
        for i in range(1, n):
            if weight[i] < 60:
                continue
            x, y, w, h, _a = (int(v) for v in st[i])
            m = lb[y : y + h, x : x + w] == i
            runs = min((_runs(m), [[(b, a) for a, b in r] for r in _runs(m.T)]), key=len)
            todo.append((weight[i] / len(runs), int(c), [[(x + a, y + b) for a, b in r] for r in runs]))
    todo.sort(key=lambda t: -t[0])
    ops: dict[int, list[Op]] = {}
    for _w, c, runs in todo:
        most -= len(runs)
        if most < 0:
            break
        for a, b in runs:
            cv2.line(out, a, b, (255, 255, 255) if c == 255 else tuple(int(v) for v in bgr[c]), 1)
            ops.setdefault(c, []).append(("line", [a, b]))
    return [o for c, lines in ops.items() for o in (("color", c if c != 255 else WHITE), *lines)]


def _runs(m: np.ndarray) -> list[list[tuple[int, int]]]:
    """The rows of a patch as (x, y) from and to."""
    step = np.diff(np.pad(m.astype(np.int8), ((0, 0), (1, 1))), axis=1)
    a, b = np.argwhere(step == 1), np.argwhere(step == -1)
    return [[(int(p[1]), int(p[0])), (int(q[1]) - 1, int(p[0]))] for p, q in zip(a, b)]


def spill(canvas: np.ndarray, at: tuple[int, int]) -> int:
    """How many pixels a bucket would fill here."""
    mask = np.zeros((canvas.shape[0] + 2, canvas.shape[1] + 2), np.uint8)
    return cv2.floodFill(canvas, mask, at, 0, flags=4 | cv2.FLOODFILL_MASK_ONLY)[0]


def around(lines: list[list[tuple[int, int]]], at: tuple[int, int]) -> list[list[tuple[int, int]]]:
    """The outlines that a point lies in."""
    return [q for q in lines if cv2.pointPolygonTest(np.array(q, np.int32).reshape(-1, 1, 2), (float(at[0]), float(at[1])), False) >= 0]


def _button(img: np.ndarray, box: tuple[int, int, int, int] | None = None) -> tuple[int, int, int, int] | None:
    """(x, y, width, height) of the search page's button on an opened picture: an even,
    nearly black square with a small white sign in it, on the lower right of the
    picture, whose own place (left, top, right, bottom) is `box` when that is known. At first its name stands to the left of the sign."""
    h, w = img.shape[:2]
    dark, light = (img.max(axis=2) < 60).astype(np.uint8), (img.min(axis=2) > 170).astype(np.uint8)
    td, tl = cv2.integral(dark), cv2.integral(light)

    def share(t: np.ndarray, x1: int, y1: int, x2: int, y2: int) -> float:
        return float(t[y2, x2] - t[y1, x2] - t[y2, x1] + t[y1, x1]) / max(1, (x2 - x1) * (y2 - y1))

    best, out = 0.0, None
    for d in range(30, min(97, h // 2, w // 2), 2):
        e, q = d // 7, d // 4
        for y in range(max(0, box[3] - d - 30 if box else h // 3), min(h - d, box[3] if box else h) + 1, 2):
            for x in range(max(0, box[0] + (box[2] - box[0]) // 4 if box else w // 4), min(w - d, box[2] if box else w) + 1, 2):
                sign = share(tl, x + q, y + q, x + d - q, y + d - q)
                if not 0.04 < sign < 0.5:
                    continue
                edges = [share(td, x + e, y + 1, x + d - e, y + e), share(td, x + e, y + d - e, x + d - e, y + d - 1),
                         share(td, x + 1, y + e, x + e, y + d - e), share(td, x + d - e, y + e, x + d - 1, y + d - e)]
                if min(edges) > 0.95 and sum(edges) * d > best:
                    best, out = sum(edges) * d, (x, y, d)
    if not out:
        return None
    x, y, d = out
    e, q, left = d // 7, d // 4, x
    while left >= 4 and x - left < 5 * d and min(share(td, left - 4, y + 1, left, y + e), share(td, left - 4, y + d - e, left, y + d - 1)) > 0.8:
        left -= 4
    if x - left < d or share(tl, left, y + q, x, y + d - q) < 0.03:  # no name there
        left = x
    x2, y1, y2 = x + d, y, y + d  # its edges, when the square found lies inside them
    while x2 < w and x2 < x + d * 3 // 2 and share(td, x2, y + e, x2 + 1, y + d - e) > 0.9:
        x2 += 1
    while y2 < h and y2 < y + d * 3 // 2 and share(td, x + e, y2, x + d - e, y2 + 1) > 0.9:
        y2 += 1
    while y1 > 0 and y1 > y - d // 2 and share(td, x + e, y1 - 1, x + d - e, y1) > 0.9:
        y1 -= 1
    return left, y1, x2 - left, y2 - y1


def _without_button(b: np.ndarray, over: np.ndarray | None = None, good: np.ndarray | None = None, box: tuple[int, int, int, int] | None = None) -> np.ndarray:
    if not (spot := _button(b, box)):
        return b
    x, y, wide, high = spot
    hide = np.zeros(b.shape[:2], bool)
    hide[max(0, y - 4) : y + high + 4, max(0, x - 6) : x + wide + 4] = True
    if over is not None:
        b[hide & good] = over[hide & good]
        hide &= ~good
    rim = np.concatenate([b[:3].reshape(-1, 3), b[:, :3].reshape(-1, 3)])
    if np.median(rim, axis=0).min() > 150:
        b[hide] = np.median(rim, axis=0)
        return b
    return cv2.inpaint(b, hide.astype(np.uint8), 5, cv2.INPAINT_TELEA)


def tidy(large: bytes) -> bytes:
    """An opened picture without the search page's button."""
    return cv2.imencode(".png", _without_button(cv2.imdecode(np.frombuffer(large, np.uint8), cv2.IMREAD_COLOR)))[1].tobytes()


def opened(before: bytes, after: bytes) -> bool:
    """The large view lies over the page and changes most of it."""
    a, b = (cv2.resize(cv2.imdecode(np.frombuffer(x, np.uint8), cv2.IMREAD_GRAYSCALE), (64, 36), interpolation=cv2.INTER_AREA).astype(int) for x in (before, after))
    return float((np.abs(a - b) > 8).mean()) > 0.4


def _trim(img: np.ndarray) -> np.ndarray:
    """Takes away strips of the page around a picture that was cut out loosely."""
    for _ in range(4):
        img = np.rot90(img)
        first, n = np.median(img[0], axis=0), 0
        while n < img.shape[0] * 0.35 and (np.abs(img[n].astype(int) - first).max(axis=1) < 14).mean() > 0.8:
            n += 1
        n += 1  # the blurred border
        if n + 1 < img.shape[0] and np.abs(np.median(img[n + 1], axis=0) - first).max() > 40:
            img = img[n:]  # another surface begins: a picture's own margin has no such border
    return np.ascontiguousarray(img)


def _by_details(a: np.ndarray, b: np.ndarray) -> np.ndarray | None:
    """Where the small picture lies in the large one, from details that both
    show. Labels, buttons and strips of the page do not disturb this."""
    k = max(2.0, 400 / max(a.shape[:2]))
    find = cv2.SIFT_create(contrastThreshold=0.02)
    ka, da = find.detectAndCompute(cv2.cvtColor(cv2.resize(a, None, fx=k, fy=k, interpolation=cv2.INTER_CUBIC), cv2.COLOR_BGR2GRAY), None)
    kb, db = find.detectAndCompute(cv2.cvtColor(b, cv2.COLOR_BGR2GRAY), None)
    if da is None or db is None or min(len(ka), len(kb)) < 15:
        return None
    pairs = [m[0] for m in cv2.BFMatcher().knnMatch(da, db, k=2) if len(m) == 2 and m[0].distance < 0.8 * m[1].distance]
    if len(pairs) < 15:
        return None
    cv2.setRNGSeed(1)
    move, sure = cv2.estimateAffinePartial2D(np.float32([ka[m.queryIdx].pt for m in pairs]) / k, np.float32([kb[m.trainIdx].pt for m in pairs]), ransacReprojThreshold=4)
    if move is None or int(sure.sum()) < 15 or not 0.6 < move[0, 0] < 12 or abs(move[0, 1]) > 0.05 * move[0, 0]:
        return None
    return np.float32([[move[0, 0], 0, move[0, 2]], [0, move[0, 0], move[1, 2]]])


def _by_look(a: np.ndarray, b: np.ndarray) -> np.ndarray | None:
    """The same for a flat picture with few details."""
    k = 160 / b.shape[0]
    gb = cv2.cvtColor(cv2.resize(b, None, fx=k, fy=k, interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2GRAY)
    ah, aw = a.shape[:2]
    ey, ex = ah // 10, aw // 10  # round corners
    ga = cv2.cvtColor(a, cv2.COLOR_BGR2GRAY)[ey : ah - ey, ex : aw - ex]
    best, z, at = 0.0, 0.0, (0, 0)
    for h in range(60, 161, 2):
        t = cv2.resize(ga, None, fx=h / ga.shape[0], fy=h / ga.shape[0], interpolation=cv2.INTER_AREA)
        if t.shape[0] <= gb.shape[0] and t.shape[1] <= gb.shape[1]:
            _, v, _, spot = cv2.minMaxLoc(cv2.matchTemplate(gb, t, cv2.TM_CCOEFF_NORMED))
            if v > best:
                best, z, at = v, h / ga.shape[0] / k, spot
    if best <= 0.7:
        return None
    return np.float32([[z, 0, at[0] / k - ex * z], [0, z, at[1] / k - ey * z]])


def large_view(small: bytes, large: bytes) -> bytes | None:
    """The opened picture, without the button that the search page puts on its
    lower right corner; None when it is not the picture that was clicked. A
    result list shows a smaller copy without buttons, sometimes cut a little."""
    a, b = (cv2.imdecode(np.frombuffer(x, np.uint8), cv2.IMREAD_COLOR) for x in (small, large))
    a = _trim(a)
    bh, bw = b.shape[:2]
    ah, aw = a.shape[:2]
    move = _by_details(a, b)
    if move is None:
        move = _by_look(a, b)
    if move is None:
        return None
    z = float(move[0, 0])
    over = cv2.warpAffine(a, move, (bw, bh), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)
    good = np.zeros((ah, aw), np.uint8)
    c = max(6, min(ah, aw) // 9)  # its corners are round
    cv2.rectangle(good, (c, 2), (aw - c - 1, ah - 3), 1, -1)
    cv2.rectangle(good, (2, c), (aw - 3, ah - c - 1), 1, -1)
    for cx, cy in ((c, c), (aw - c - 1, c), (c, ah - c - 1), (aw - c - 1, ah - c - 1)):
        cv2.circle(good, (cx, cy), c - 2, 1, -1)
    good = cv2.warpAffine(good, move, (bw, bh), flags=cv2.INTER_NEAREST) > 0
    x1, y1 = max(0, int(move[0, 2])), max(0, int(move[1, 2]))
    x2, y2 = min(bw, int(move[0, 2] + aw * z)), min(bh, int(move[1, 2] + ah * z))
    b = _without_button(b, over, good, (x1, y1, x2, y2))
    px, py = (x2 - x1) // 20, (y2 - y1) // 20
    b = b[max(0, y1 - py) : y2 + py, max(0, x1 - px) : x2 + px]  # only what the small picture shows: no arrows or edges of the page
    return cv2.imencode(".png", b)[1].tobytes()


def holes(canvas: np.ndarray, want: np.ndarray, white_only: bool = True) -> list[tuple[tuple[int, int, int], int, tuple[int, int], np.ndarray]]:
    """Patches that stayed white, or that have a wrong colour: (their colour in the plan, area, a point well
    inside, the rows to draw as (y, x1, x2)), the largest first."""
    miss = ((canvas.min(axis=2) > 250) & (want.min(axis=2) < 244)).astype(np.uint8)
    if not white_only:
        miss = (np.abs(canvas.astype(np.int16) - want).max(axis=2) > 12).astype(np.uint8)
    out = []
    for bgr in np.unique(want[miss > 0].reshape(-1, 3), axis=0):
        part = (miss > 0) & (want == bgr).all(axis=2)
        n, lb, st, _ = cv2.connectedComponentsWithStats(part.astype(np.uint8), connectivity=4)
        for i in range(1, n):
            x, y, ww, hh, a = (int(v) for v in st[i])
            if a < 25:
                continue
            m = np.pad((lb[y : y + hh, x : x + ww] == i).astype(np.uint8), 1)
            far = cv2.distanceTransform(m, cv2.DIST_L1, 3)
            if far.max() < 1.9:  # a thin line between two patches
                continue
            sy, sx = np.unravel_index(far.argmax(), far.shape)
            step = np.diff(m.astype(np.int8), axis=1)
            starts, ends = np.argwhere(step == 1), np.argwhere(step == -1)
            rows = np.stack([starts[:, 0] + y - 1, starts[:, 1] + x, ends[:, 1] + x - 1], axis=1)
            out.append((tuple(int(v) for v in bgr[::-1]), a, (int(x + sx - 1), int(y + sy - 1)), rows))
    return sorted(out, key=lambda o: -o[1])
