import cv2
import numpy as np

from rafiq import drawing, trace


def face():
    img = np.full((300, 400, 3), 255, np.uint8)
    cv2.circle(img, (200, 150), 110, (0, 200, 255), -1)
    cv2.circle(img, (160, 120), 22, (255, 255, 255), -1)  # white eyes are part of it, not paper
    cv2.circle(img, (240, 120), 22, (255, 255, 255), -1)
    cv2.circle(img, (160, 120), 9, (20, 20, 20), -1)
    cv2.circle(img, (240, 120), 9, (20, 20, 20), -1)
    cv2.ellipse(img, (200, 190), (50, 25), 0, 0, 180, (40, 40, 200), -1)
    return img


def replay(p):
    """Paint: a one pixel pencil and a bucket that fills what touches."""
    out, ink = np.full((p.size[1], p.size[0], 3), 255, np.uint8), None
    for kind, what, *_ in p.ops:
        if kind == "color":
            ink = p.colors[what][::-1] if what != trace.WHITE else (255, 255, 255)
        elif kind == "line":
            cv2.polylines(out, [np.array(what, np.int32).reshape(-1, 1, 2)], False, ink, 1)
        else:
            cv2.floodFill(out, None, what, ink, flags=4)
    return out


def test_the_strokes_give_the_picture():
    p = trace.plan(face(), (600, 420))
    assert p.size[0] <= 600 and p.size[1] <= 420 and max(p.size) > 400
    out = replay(p)
    assert (out == p.result).all()
    want, _ = trace._subject(face(), (600, 420))
    assert np.abs(out.astype(int) - want.astype(int)).mean() < 4
    assert len(p.colors) <= 6 and all(0 <= x < p.size[0] and 0 <= y < p.size[1] for k, w, *_ in p.ops if k == "line" for x, y in w)


def test_lines_are_closed_and_colours_change_rarely():
    p = trace.plan(face(), (600, 420))
    assert all(w[0] == w[-1] for k, w, *_ in p.ops if k == "line" and len(w) > 2)
    assert sum(k == "color" for k, *_ in p.ops) <= 12


def test_a_busy_photo_stays_drawable():
    rng = np.random.default_rng(0)
    img = cv2.resize(rng.integers(0, 255, (40, 60, 3), np.uint8), (640, 420), interpolation=cv2.INTER_CUBIC)
    p = trace.plan(img, (800, 420))
    assert sum(k == "line" for k, *_ in p.ops) <= 940 and sum(len(o[1]) > 2 for o in p.ops if o[0] == "line") <= 480


def test_paint_colours_match_their_names():
    assert len(drawing.RGB) == len(drawing.PALETTE)


def test_a_fill_that_would_run_out_is_seen():
    img = np.full((60, 60, 3), 255, np.uint8)
    cv2.rectangle(img, (10, 10), (30, 30), (0, 0, 0), 1)
    assert trace.spill(img, (20, 20)) == 19 * 19
    img[10, 20] = 255  # a gap in the line
    assert trace.spill(img, (20, 20)) > 2000 and (img[20, 20] == 255).all()
    square = [(10, 10), (30, 10), (30, 30), (10, 30), (10, 10)]
    assert trace.around([square, [(40, 40), (50, 40), (50, 50)]], (20, 20)) == [square]


def test_the_opened_picture_is_the_clicked_one():
    big = cv2.copyMakeBorder(cv2.resize(face(), (900, 675)), 0, 0, 200, 200, cv2.BORDER_CONSTANT, value=(255, 255, 255))
    other = cv2.rotate(big, cv2.ROTATE_180)
    code = lambda x: cv2.imencode(".png", x)[1].tobytes()  # noqa: E731
    small = cv2.resize(big, (260, 135))
    assert trace.large_view(code(small), code(other)) is None
    for left in (1200, 1040):  # the search page's own button, without and with its name
        marked = big.copy()
        cv2.rectangle(marked, (left, 580), (1275, 655), (0, 0, 0), -1)
        cv2.rectangle(marked, (1225, 600), (1250, 625), (255, 255, 255), 4)
        if left < 1200:
            cv2.putText(marked, "Visual", (1060, 630), cv2.FONT_HERSHEY_SIMPLEX, 1.3, (255, 255, 255), 3)
        out = cv2.imdecode(np.frombuffer(trace.large_view(code(small), code(marked)), np.uint8), cv2.IMREAD_COLOR)
        assert abs(out.shape[0] / out.shape[1] - 675 / 1300) < 0.06
        out = cv2.resize(out, (1300, 675))
        assert np.abs(out.astype(int) - big).max(axis=2)[575:660, left - 5 : 1280].mean() < 14  # with the button: over 200
        alone = cv2.imdecode(np.frombuffer(trace.tidy(code(marked)), np.uint8), cv2.IMREAD_COLOR)
        assert (alone[590:650, left + 5 : 1270].min(axis=2) > 240).all()


def test_the_large_view_is_noticed():
    page = np.full((360, 640, 3), 200, np.uint8)
    bubble = page.copy()
    bubble[40:140, 200:400] = 30
    dimmed = (page * 0.4).astype(np.uint8)
    dimmed[60:200, 60:350] = 255
    code = lambda x: cv2.imencode(".jpg", x)[1].tobytes()  # noqa: E731
    assert trace.opened(code(page), code(dimmed)) and not trace.opened(code(page), code(bubble))


def test_a_small_strong_colour_is_kept():
    img = np.full((300, 400, 3), 255, np.uint8)
    for i in range(12):  # many shades of one colour
        cv2.rectangle(img, (60 + i * 23, 40), (83 + i * 23, 260), (40, 160 + i * 7, 180 + i * 6), -1)
    cv2.circle(img, (200, 150), 11, (230, 120, 20), -1)
    p = trace.plan(img, (600, 420), colors=5)
    assert any(b > 180 and r < 90 for r, _g, b in p.colors)


def test_white_places_are_found_and_coloured_by_rows():
    p = trace.plan(face(), (600, 420))
    out = p.result.copy()
    skin = min(p.colors, key=lambda c: sum(abs(a - b) for a, b in zip(c, (255, 200, 0))))
    assert max(abs(a - b) for a, b in zip(skin, (255, 200, 0))) <= 4
    body = (out == skin[::-1]).all(axis=2)
    gap = np.zeros_like(body)
    gap[200:240, 150:220] = True
    out[gap & body] = 255
    (rgb, area, (x, y), rows), *rest = trace.holes(out, p.result)
    assert not rest and rgb in p.colors and area == (gap & body).sum() and (gap & body)[y, x]
    for ry, x1, x2 in rows:
        out[ry, x1 : x2 + 1] = rgb[::-1]
    assert (out != p.result).any(axis=2).sum() == 0 and not trace.holes(p.result, p.result)


def test_page_strips_are_trimmed_and_margins_are_not():
    loose = cv2.copyMakeBorder(face(), 0, 14, 40, 0, cv2.BORDER_CONSTANT, value=(25, 28, 30))
    out = trace._trim(loose)
    assert abs(out.shape[0] - 300) <= 3 and abs(out.shape[1] - 400) <= 3
    assert trace._trim(face()).shape == face().shape


def test_a_wrong_colour_is_found_too():
    p = trace.plan(face(), (600, 420))
    bad = p.result.copy()
    bad[180:200, 280:310] = (10, 200, 10)
    assert trace.holes(bad, p.result) == []
    found = trace.holes(bad, p.result, white_only=False)
    assert found and sum(f[1] for f in found) > 300


def colours_mixed(p, own):
    kept, asked = [], 0
    for op in p.ops:
        if op[0] == "color" and op[1] != trace.WHITE and p.colors[op[1]] not in own and op[1] not in kept:
            asked, kept = asked + 1, [*kept, op[1]][-trace.SLOTS :]
    return asked


def test_few_colours_are_mixed():
    """Paint keeps the last ten mixed colours, and mixing one takes most of a second."""
    rng = np.random.default_rng(5)
    img = np.full((420, 600, 3), 255, np.uint8)
    for _ in range(140):
        x, y, r = int(rng.integers(60, 540)), int(rng.integers(60, 360)), int(rng.integers(12, 60))
        cv2.circle(img, (x, y), r, tuple(int(v) for v in rng.integers(20, 235, 3)), -1)
    p = trace.plan(img, (600, 420), own=drawing.RGB)
    assert 8 < colours_mixed(p, drawing.RGB) <= trace.MIXES
    assert (np.abs(replay(p).astype(int) - p.result).max(axis=2) > 0).mean() < 0.001


def test_a_thin_line_is_not_hollow():
    img = np.full((420, 600, 3), 255, np.uint8)
    cv2.circle(img, (300, 210), 150, (90, 215, 245), -1)
    cv2.line(img, (220, 160), (380, 175), (20, 20, 20), 4, cv2.LINE_AA)
    p = trace.plan(img, (600, 420), own=drawing.RGB)
    h, w = p.size[1], p.size[0]
    dark = p.result.max(axis=2) < 90
    n, _lb, st, _ = cv2.connectedComponentsWithStats(dark.astype(np.uint8))
    assert n >= 2 and max(st[1:, 4]) > 450 * (w * h) / (600 * 420)


def test_the_border_of_the_paper_has_no_third_colour():
    img = np.full((420, 600, 3), 255, np.uint8)
    cv2.circle(img, (300, 210), 150, (30, 25, 20), -1)
    cv2.circle(img, (300, 210), 40, (128, 125, 122), -1)  # the grey that lies between black and white
    p = trace.plan(cv2.GaussianBlur(img, (0, 0), 1.6), (600, 420), own=drawing.RGB)
    grey = (np.abs(p.result.astype(int) - 125).max(axis=2) < 40).astype(np.uint8)
    ys, xs = np.nonzero(grey)
    c = np.array([xs.mean(), ys.mean()])
    assert len(xs) and np.hypot(xs - c[0], ys - c[1]).max() < 75
