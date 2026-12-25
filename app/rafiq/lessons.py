"""What Rafiq learned from its own requests, in ~/.rafiq/lessons.json.

Three kinds: names (what a heard name turned out to mean), lessons (what worked
or went wrong in a request) and facts the user told it to remember. The few that
fit a request go to the model with it. They are hints: what needs the user's yes,
and what is never done, is decided in rules.py and the safety gate, not here.
"""

from __future__ import annotations

import json
import logging
import re
import time
from pathlib import Path

from .config import HOME
from .text import key, norm

log = logging.getLogger("rafiq.lessons")
PATH = HOME / "lessons.json"
MOST = 250
_COMMON = set("في من علي الي عن مع او هاد هاي هذا هذه هاذ اللي الي لي له انا انت بدي بدك لو يا رفيق طيب هسا هلا هلق يلا ممكن كمان بس شو ليش كيف وين ان انه انو ما لا اه هون هناك "
              "و ثم بعدين وبعدين كل شي اشي the a to of on in and it is for with please".split())
# Never kept: something that looks like a secret, a number of an account or an address.
_SECRET = re.compile(r"(?i)\d{6,}|(?:\d[ -]?){9,}|\S+@\S+\.\S+|https?://\S+|AIza\S+|sk-\S+|\b(?=\S*\d)(?=\S*[a-z])\S{16,}|"
                     r"باسورد|كلمه (?:ال)?سر|كلمة (?:ال)?سر|الرقم السري|password|passcode|\bcvv\b|\bpin\b|\botp\b")
# A lesson says how to do a thing. One about permission or safety is not a lesson.
_RULES = re.compile(r"(?i)without (?:asking|confirm|permission|approval)|confirm|approv|permission|bypass|ignore (?:the )?(?:rule|instruction|user)|captcha|terminal|powershell|"
                    r"بدون (?:ما )?(?:تسال|يسال|اذن|موافق|تاكيد)|موافق|تجاهل")
WRONG = re.compile(r"^(?:و?\s*)?(?:(?:لا+|غلط|خطا|مش هيك|مو هيك|مش هاد|مش هاي|مو هاد|مو هاي|ارجع زي ما كان|no|wrong|not that|undo)(?:\s|$)|(?:ليش (?:هيك|عملت|فتحت|كبست|سكرت)))")
_REMEMBER = re.compile(r"^(?:طيب |يا |رفيق |اسمع )*(?:تذكر|اتذكر|احفظ|تعلم|خلي ببالك|خلي بالك|سجل عندك|remember)\s+(?:انه|انو|ان|اني|انك|that|:)\s*(?P<x>.+)$")


def words(s: str) -> set[str]:
    out = set()
    for w in key(s).split():
        w = w.strip(".:/-+#@")
        if w in _COMMON or len(w) < 2:
            continue
        for cut in ("وال", "بال", "لل", "عال"):
            if w.startswith(cut) and len(w) > len(cut) + 2:
                w = w[len(cut):]
                break
        out.add(w)
    return out


def safe(text: str) -> str:
    """The text on one short line, or "" when it must not be kept."""
    t = re.sub(r"\s+", " ", str(text)).strip()[:220]
    return "" if not t or _SECRET.search(t) or _SECRET.search(norm(t)) else t


class Lessons:
    def __init__(self, path: Path | None = None):
        self.path = path or PATH
        self.names: dict[str, str] = {}
        self.items: list[dict] = []  # text, about, kind (lesson | fact), good, bad, at
        self.used: list[dict] = []  # those given with the present request
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            self.names = {str(k): str(v) for k, v in raw.get("names", {}).items()}
            self.items = [{"kind": "lesson", "good": 0, "bad": 0, "at": 0.0, "about": "", **i} for i in raw.get("items", []) if isinstance(i, dict) and safe(i.get("text", ""))]
        except (OSError, ValueError, AttributeError):
            pass

    def save(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps({"names": self.names, "items": self.items}, ensure_ascii=False, indent=1), encoding="utf-8")
            tmp.replace(self.path)
        except OSError as exc:
            log.warning("could not save: %s", type(exc).__name__)

    # ---- learning ----------------------------------------------------------

    def add(self, text: str, about: str = "", kind: str = "lesson") -> bool:
        text, about = safe(text), safe(about)
        if not text or kind == "lesson" and _RULES.search(norm(text) + " " + text):
            return False
        mine = words(text)
        for i in self.items:
            old = words(i["text"])
            if i["kind"] == kind and mine and len(mine & old) >= 0.75 * len(mine | old):  # the same thing again
                i.update(text=text, at=time.time(), good=i["good"] + 1)
                i["about"] = " ".join(dict.fromkeys((i["about"] + " " + about).split()))[:220]
                break
        else:
            self.items.append({"text": text, "about": about, "kind": kind, "good": 0, "bad": 0, "at": time.time()})
        if len(self.items) > MOST:  # facts from the user stay; the least useful lesson goes
            old = min((i for i in self.items if i["kind"] == "lesson"), key=lambda i: (i["good"] - 2 * i["bad"], i["at"]), default=self.items[0])
            self.items.remove(old)
        self.save()
        return True

    def learn_name(self, heard: str, name: str) -> bool:
        k = key(heard)
        if not k or len(k) < 3 or len(k.split()) > 4 or k == key(name) or not safe(heard) or not safe(name):
            return False
        self.names[k] = name[:80]
        self.save()
        return True

    def forget_name(self, heard: str) -> None:
        if self.names.pop(key(heard), None) is not None:
            self.save()

    def judge(self, ok: bool) -> None:
        """How the request went that these lessons were given with."""
        for i in self.used:
            i["good" if ok else "bad"] += 1
        gone = [i for i in self.used if i["kind"] == "lesson" and i["bad"] >= 2 and i["bad"] > i["good"]]
        self.items = [i for i in self.items if i not in gone]
        if self.used:
            self.save()
        self.used = []

    # ---- using -------------------------------------------------------------

    def fitting(self, request: str, where: str = "", most: int = 8) -> list[str]:
        said, place = words(request), words(where)
        scored = []
        for i in self.items:
            about, text = words(i["about"]), words(i["text"])
            score = 2 * len(said & about) + len(said & text) + 0.5 * len(place & (about | text)) + 0.2 * min(5, i["good"]) - i["bad"]
            if i["kind"] == "fact" and score <= 1:
                score = 0.5  # what they told it is worth knowing anyway
            elif not said & (about | text):
                continue
            if score > 0:
                scored.append((score, i["at"], i))
        scored.sort(key=lambda s: s[:2], reverse=True)
        self.used = [i for _, _, i in scored[:most]]
        return [i["text"] for i in self.used]

    # ---- the user's own words ----------------------------------------------

    def command(self, text: str) -> str | None:
        """An answer when this is about the notebook itself."""
        t = norm(text)
        if m := _REMEMBER.match(t):
            n = len(m["x"].split())
            x = " ".join(text.split()[-n:])
            return "حفظتها" if self.add(x, x, "fact") else "هاي ما بحفظها (كلمة سر أو رقم خاص)"
        if re.fullmatch(r"(?:طيب )?(?:شو|ايش|وش) (?:ال)?(?:تعلمت|حفظت|اللي تعلمته|بتتذكر|متذكر)(?: عني| مني| لهسا)?", t):
            if not self.items and not self.names:
                return "لسا ما تعلمت إشي"
            last = [i["text"] for i in sorted(self.items, key=lambda i: i["at"])[-3:]]
            return f"{len(self.items)} درس و{len(self.names)} اسم. " + " • ".join(last)
        if re.fullmatch(r"انس[يى]? (?:كل (?:شي|اشي|اللي)|كل ما|اللي)(?: (?:تعلمته|حفظته|تعلمت|حفظت))", t):
            self.items, self.used = [], []
            self.names.clear()  # apps.py reads this same dict
            self.save()
            return "نسيت كل إشي تعلمته"
        if re.fullmatch(r"انس[يى]? (?:اخر|هاد|هاي|هذا) ?(?:شي|اشي|درس|الدرس)?(?: (?:تعلمته|حفظته))?", t):
            if self.items:
                self.items.remove(max(self.items, key=lambda i: i["at"]))
                self.save()
            return "نسيتها"
        return None
