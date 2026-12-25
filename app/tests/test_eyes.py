"""The live session against a local server."""

import asyncio
import json

from websockets.asyncio.server import serve

from rafiq.agent import TOOLS, Agent
from rafiq.config import Config
from test_talk import FakeCtl


async def server(turns, log):
    """Each request text or tool answer gets the next turn."""
    left = list(turns)

    async def handler(ws):
        log.append(json.loads(await ws.recv())["setup"])
        await ws.send('{"setupComplete": {}}')
        n = 0
        async for raw in ws:
            m = json.loads(raw)
            if "video" in m.get("realtimeInput", {}):
                log.append("picture")
                continue
            log.append(m)
            t = left.pop(0) if left else None
            if t:
                n += 1
                await ws.send(json.dumps({"toolCall": {"functionCalls": [{"id": f"c{n}", "name": t[0], "args": t[1]}]}}))
            else:
                await ws.send(json.dumps({"serverContent": {"turnComplete": True}}))

    return await serve(handler, "127.0.0.1", 0)


def ask(turns, *requests, see=True):
    log, ctl = [], FakeCtl()

    async def go():
        s = await server(turns, log)
        url = f"http://127.0.0.1:{s.sockets[0].getsockname()[1]}/v1beta"
        a = Agent(Config(consent=2, see_screen=see), "k" * 30, ctl, lambda *_: None, live_url=url)
        await a.wake()
        out = []
        for r in requests:
            out.append(await a.run(r, [], lambda: False, None))
            await asyncio.sleep(0.05)
        await a.sleep()
        s.close()
        return out

    return asyncio.run(go()), ctl, log


def test_the_last_step_ends_the_request():
    out, ctl, log = ask([("click", {"target": "A", "x": 1, "y": 2, "last": True})], "اكبس على A")
    assert out == [""] and ctl.calls == [("click", "A", (1.0, 2.0))]
    assert log[1] == "picture" and "Request: اكبس على A" in log[-2]["realtimeInput"]["text"] or "Request: اكبس على A" in json.dumps(log, ensure_ascii=False)
    assert log[-1]["toolResponse"]  # the call is closed, so the next request starts at once


def test_two_things_asked_are_not_over_after_the_first():
    out, ctl, _ = ask([("search", {"query": "فيروز", "where": "youtube", "last": True}), ("click", {"target": "1", "x": 5, "y": 5, "last": True})], "ابحث باليوتيوب عن فيروز وشغل أول فيديو")
    assert [c[0] for c in ctl.calls] == ["search", "click"] and out == [""]


def test_nothing_runs_when_nobody_asked():
    # After the end of a request the server wants one more click.
    out, ctl, log = ask([("ignore", {}), ("click", {"target": "B", "x": 1, "y": 1})], "مبارح رحنا على المطعم")
    assert out == ["IGNORE"] and ctl.calls == []
    assert "no request is open" in json.dumps(log)


def test_an_answer_is_text():
    out, _, log = ask([("finish", {"say": "يوتيوب"})], "شو هاد الموقع؟")
    assert out == ["يوتيوب"] and log[0]["realtimeInputConfig"]["automaticActivityDetection"]["disabled"]


def test_every_tool_is_known_to_the_agent():
    import inspect

    src = inspect.getsource(Agent._call)
    assert all(f'"{t["name"]}"' in src for t in TOOLS if t["name"] not in ("finish", "ignore", "play_places"))


def test_a_composed_text_is_arabic_unless_they_say_otherwise():
    from rafiq.agent import refusal

    english = {"text": "Dear manager, I will be taking a day off tomorrow."}
    assert "Arabic" in refusal("type_text", english, "اكتب رسالة قصيرة لمديري إني باخد إجازة بكرا", [])
    for said in ("اكتب رسالة بالإنجليزي لمديري إني باخد إجازة", "ترجم الجملة واكتبها", "اكتب كود بسيط يجمع رقمين"):
        assert refusal("type_text", english, said, []) is None
    assert refusal("type_text", {"text": "مرحبا أستاذ، بدي إجازة بكرا"}, "اكتب رسالة لمديري", []) is None
    assert refusal("type_text", {"text": "Clip 5"}, "اكتب كليب خمسة", []) is None


def test_a_busy_server_is_asked_again_and_named(monkeypatch):
    import asyncio
    import json

    import httpx
    import pytest

    from rafiq import agent as A
    from rafiq.config import Config
    from rafiq.control import Refused

    async def nap(_s):
        pass

    def server(good_after):
        seen = []

        def reply(req):
            seen.append(req.url.path)
            if len(seen) <= good_after:
                return httpx.Response(503)
            return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": json.dumps({"box_2d": [10, 20, 300, 400], "label": "x"})}]}}]})

        return httpx.AsyncClient(transport=httpx.MockTransport(reply))

    monkeypatch.setattr(A.asyncio, "sleep", nap)
    ag = A.Agent(Config(), "k", None, lambda *a: None)
    ag.http = server(len(ag.cfg.agent_models) + 1)
    assert asyncio.run(ag.find_in(b"jpg", "the picture")) == {"left": 20, "top": 10, "right": 400, "bottom": 300}
    ag.http = server(99)
    with pytest.raises(Refused, match="busy"):
        asyncio.run(ag.find_in(b"jpg", "the picture"))
