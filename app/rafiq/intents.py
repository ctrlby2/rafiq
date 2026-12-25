"""Instant Arabic commands, matched on this computer with no model or key.

A phrase that is only one simple command runs at once. Anything longer or
unclear returns None and goes to the live model.
"""

from __future__ import annotations

import difflib
import re
from dataclasses import dataclass

from .text import norm

_POLITE = r"(?:(?:لو سمحت|من فضلك|بليز|ممكن|بدي|بدك|يلا|طيب|هلا|هسا|الله يخليك)\s+)*"
_FOR_ME = r"(?:\s*لي)?"
_OPEN = re.compile(rf"^{_POLITE}(?:ا?فتح|تفتح|شغل|تشغل|open|start|launch){_FOR_ME}\s+(?P<x>.+)$")
# "انقلني على الديسكورد", "روح عالبريف", "ورجيني ستيم"
_GO = re.compile(
    rf"^{_POLITE}(?:انقلني|انقل|حولني|حول|وديني|خذني|خدني|روح|ادخل|خش|فوت|نط|ارجع|رجعني|ورجيني|فرجيني|اعرض|طلع|جيب|switch|go){_FOR_ME}\s+"
    r"(?:(?:علي|الي|ع|ل|to)\s+|عال|لل)?(?P<x>.+)$"
)
_LEAVE = re.compile(rf"^{_POLITE}(?:اطلع|طلعني|اخرج|صغر|نزل)\s+(?:(?:من|عن)\s+)?(?P<x>.+)$")
_CLOSE = re.compile(rf"^{_POLITE}(?:سكر|سكري|اغلق|قفل|اقفل|طفي|اطفي|close){_FOR_ME}\s+(?P<x>.+)$")
# "اطلع من الديسكورد وافتح لي بريف": what is wanted is the second part.
_LEAVE_THEN = re.compile(rf"^{_POLITE}(?:اطلع|طلعني|اخرج)\s+من\s+.+?\s+و?\s*(?P<then>(?:ا?فتح|شغل|انقلني|روح|ارجع|حولني|وديني)(?:لي)?\s.+)$")
_SEARCH = re.compile(
    rf"^{_POLITE}(?:ابحث|بحث|تبحث|دور|تدور|search){_FOR_ME}\s+(?:عن|علي|for)?\s*(?P<x>.+?)(?:\s+(?:في|ب|علي|علا|on)\s*(?P<w>ال?يوتيوب|ال?جوجل|youtube|google))?$"
)
# "ابحث لي داخل اليوتيوب عن ...": the place comes first
_SEARCH_IN = re.compile(
    rf"^{_POLITE}(?:ا?بحث|تبحث|دور|تدور|search){_FOR_ME}\s+(?:(?:داخل|جوا|في|علي|ع|من|بقلب|on|in)\s+)?(?:ب|عال)?(?P<w>(?:ال)?يوتيوب|(?:ال)?جوجل|youtube|google)\s+(?:عن|علي|for)\s+(?P<x>.+)$"
)
_NEW_TAB = re.compile(rf"^{_POLITE}(?:ا?فتح|اعمل){_FOR_ME}\s+(?:تاب|تبويب|صفحه|علامه تبويب)\s+جديده?$")
_STOP = re.compile(r"^(?:خلص|وقف|توقف|اوقف|اسكت|بس|كفايه|stop|cancel|الغي|الغ)(?:\s+(?:كل شي|هسا|خلص))?$")
_SOUND = re.compile(rf"^{_POLITE}(?P<v>علي|ارفع|زيد|كبر|وطي|اخفض|نزل|خفض|قلل|اكتم|سكر|اطفي|خلي|حط){_FOR_ME}\s+(?:ال)?صوته?(?P<rest>(?:\s+\S+){{0,5}})$")
_VIDEO = r"(?:ال)?(?:فيديو|مقطع|فيلم|اغنيه)"
_PLAYER = [
    (re.compile(rf"^(?:وقف|اوقف|كمل|شغل|بوز)\s+{_VIDEO}$"), "play_pause"),
    (re.compile(rf"^(?:ملي|كبر|مل|املا|املي)\s+(?:ال)?(?:شاشه|فيديو|مقطع)$|^(?:ملء|ملي)\s+(?:ال)?شاشه$|^شاشه كامله$"), "fullscreen"),
    (re.compile(rf"^(?:{_VIDEO}\s+)?(?:التالي|اللي بعده|الي بعده)$|^{_VIDEO}\s+(?:التالي|اللي بعده|الي بعده)$"), "next"),
    (re.compile(rf"^(?:قدم|سرع)\s+{_VIDEO}$"), "forward"),
    (re.compile(rf"^رجع\s+{_VIDEO}$"), "back"),
]
# Only the bare request: "اكتب مرحبا" says what to write and goes to the model.
_DICTATE = re.compile(
    rf"^{_POLITE}(?:(?:ا?كتب|تكتب){_FOR_ME}(?:\s+(?:وراي|ورايي|معي|لايف|مباشر|هون|كلامي|(?:ال|ا?للي|الي|شو|ما)\s*(?:رح\s+)?ا?[بح]*حكي?ه?))*"
    r"|(?:بلش|ابدا|شغل)\s+(?:ال)?كتابه(?:\s+(?:لايف|مباشر|معي|وراي|ورايي))?|كتابه لايف|وضع الكتابه|املاء)$"
)
_SCROLL = re.compile(r"^(?:انزل|نزل|اطلع|طلع)(?:\s+(?:تحت|فوق|لتحت|لفوق|شوي))*$")
# More than one step, or a condition: that is a task for the model.
_TASKY = re.compile(r"\s(?:و(?:بعدين|بعدها)?\s*(?:اكتب|ابحث|ارسم|افتح|شغل|احكي|ابعث|دور|اضغط|سوي|اعمل)|ثم|بعدين|بعدها|عشان|اذا|and|then)(?:\s|$)")


@dataclass(frozen=True)
class Intent:
    kind: str  # press | open | minimize | close | search | stop | sound | video | dictate | scroll
    text: str = ""
    n: int = 0
    where: str = ""  # sound: youtube | windows; search: youtube | web; "" when not said


def _is_name(said: str, name: str) -> bool:
    """`said` is one to three heard words joined: Whisper writes "يا رفيق" as
    "يارفيق" and "يا جارفيس" as "يجار فيس"."""
    if said in (name, "يا" + name, "ي" + name):
        return True
    ratio = difflib.SequenceMatcher(None, said, "يا" + name).ratio
    # A short name alone has near neighbours (رفيق, طريق), so it must be exact.
    if said.startswith("ي") and ratio() >= 0.82:
        return True
    return len(name) >= 5 and difflib.SequenceMatcher(None, said, name).ratio() >= 0.8


def split_wake(heard: str, wake_words: list[str]) -> str | None:
    """What follows the wake word, or None when it was not said near the start.
    "" means only the name was said."""
    toks = norm(heard).split()
    names = [norm(w).replace(" ", "") for w in wake_words]
    for i in range(min(2, len(toks))):
        for n in (2, 3, 1):  # "يا رفيق" before "رفيق"
            if i + n <= len(toks) and any(_is_name("".join(toks[i : i + n]), name) for name in names):
                return " ".join(toks[i + n :])
    return None


def match(phrase: str) -> Intent | None:
    p = norm(phrase)
    if not p:
        return None
    if _STOP.match(p):
        return Intent("stop")
    if m := _LEAVE_THEN.match(p):
        p = phrase = m["then"]
    if _TASKY.search(" " + p):
        return None
    if _DICTATE.match(p):
        return Intent("dictate")
    if m := _SOUND.match(p):
        return _sound(m["v"], m["rest"])
    for rx, action in _PLAYER:
        if rx.match(p):
            return Intent("video", action)
    if _SCROLL.match(p):
        return Intent("scroll", "up" if re.search("طلع|فوق", p) else "down")
    if _NEW_TAB.match(p):
        return Intent("press", "ctrl+t")
    if m := _SEARCH_IN.match(p) or _SEARCH.match(p):
        w = m["w"] or ""
        where = "youtube" if "يوتيوب" in w or w == "youtube" else "web" if w else ""
        # Keep the user's own spelling of the query, not the normalised one.
        return Intent("search", _original(phrase, m["x"]), where=where)
    if m := _OPEN.match(p):
        if len(m["x"].split()) <= 5:
            return Intent("open", m["x"])
    for rx, kind in ((_CLOSE, "close"), (_LEAVE, "minimize"), (_GO, "open")):
        if (m := rx.match(p)) and len(m["x"].split()) <= 4:
            return Intent(kind, m["x"])
    return None


def _sound(verb: str, rest: str) -> Intent | None:
    """n: 1 a little, 3 as usual, or for "set" the level."""
    rest = rest.translate(str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789"))
    where = "youtube" if re.search("يوتيوب|يوتوب|فيديو|مقطع|youtube", rest) else "windows" if re.search("ويندوز|جهاز|كمبيوتر|لابتوب|windows", rest) else ""
    left = re.sub(r"\b(?:داخل|جوا|في|من|تبع|تاع|علي|ع|علا)\b|\S*(?:يوتيوب|يوتوب|فيديو|مقطع|ويندوز|جهاز|كمبيوتر|لابتوب|youtube|windows)\S*|نفسه", " ", rest).split()
    if verb in ("اكتم", "سكر", "اطفي"):
        return Intent("sound", "mute", 1, where) if not left else None
    if left and (m := re.fullmatch(r"(?:ل|علي)?(\d{1,3})%?", left[0])) and all(w in ("بالميه", "بالمءه", "بالمايه", "%") for w in left[1:]):
        return Intent("sound", "set", min(100, int(m[1])), where)
    down = verb in ("وطي", "اخفض", "نزل", "خفض", "قلل")
    if left and all(w in ("للاخر", "عالاخر", "الاخر", "اخر", "شي") for w in left):
        return Intent("sound", "set", 0 if down else 100, where)
    if verb in ("خلي", "حط") or not all(w in ("شوي", "شويه", "شوية", "كمان", "كثير", "اكثر") for w in left):
        return None
    return Intent("sound", "down" if down else "up", 1 if left and left[0].startswith("شوي") else 3, where)


def _original(phrase: str, part: str) -> str:
    words = re.sub(r"[،؟!,.]", " ", phrase).split()
    n = len(part.split())
    for i in range(len(words) - n + 1):
        if norm(" ".join(words[i : i + n])) == part:
            return " ".join(words[i : i + n])
    return part
