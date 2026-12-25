"""Turns what was said into steps, while it is still being said.

"افتح كلود واكتب لكلود مرحبا" is two steps: the first can start before the
sentence is over, and the second is written word by word.
"""

from __future__ import annotations

import difflib
import re
from dataclasses import dataclass

from .apps import _ALIAS, _SITE
from .intents import Intent, match
from .text import _MARKS, key, norm

_OPEN = "افتح افتحلي افتحي ادخل ادخلي خش فوت نط فتح شغل شغلي شغللي انقلني انقل حولني وديني خذني خدني روح ارجع رجعني ورجيني فرجيني اطلع اخرج طلعني open switch go"
_DO = ("ابحث ابحثلي بحث دور دورلي سكر اغلق قفل علي وطي ارفع اخفض اكتم وقف كمل اضغط اكبس كبس انزل نزل ارسم ارسملي ابعث ارسل احذف امسح انسخ الصق "
       "صغر كبر كبس حط خلي اعمل اعملي سوي سويلي search close click press scroll draw send")
_WRITE = "اكتب اكتبي تكتبي تكتبله تكتبلي اكتبلي تكتب كتب اكتبله اكتبلها اكتبلو type write"
_SAY = set("قول قولي قل قوله قوللها قله قلها قلو تقول تقوله احكي احكيله احكيلها تحكي تحكيله خبر خبره اساله اسال اسالي تسال tell ask".split())
# Said before a request and not part of it.
_FILL = set("طيب هسا هسه هسع هلا هلق يلا اسمع اسمعني لو سمحت ممكن بدي بدنا اياك اياكي بدك اوك اوكي ok اه ايوه اممم ام يعني الله يخليك بليز حبيبي please now".split())
OPEN, WRITE = set(_OPEN.split()), set(_WRITE.split())
VERBS = OPEN | WRITE | set(_DO.split())
_THEN = {"و", "وبعدين", "بعدين", "وبعدها", "بعدها", "ثم", "and", "then"}

# Text to be made up, not words to be written as they are.
_COMPOSE = set("رساله رسالة ايميل بريد مقال مقاله قصه كود سكربت برنامج تقرير قصيده شعر بوست منشور ملخص تلخيص نص خطه سيناريو وصف قايمه ليسته اعلان "
               "كلام فقره موضوع شي اشي سطر سطرين email essay story code letter poem post".split())
# Where a text is written, not someone to say something to.
_PAPER = {"مفكره", "notepad", "word", "وورد", "ورد"}
_TO = re.compile(r"^(?:لي|له|لك|لكي|لها|لهم|الك|الو|اله|الها|هناك|هون|فيه|فيها|جواته|وراي|ورايي|انه|انو|ان|بالشات|بالمحادثه|بالدردشه)$")
_NOT_LITERAL = re.compile(r"^(?:(?:ب|في|داخل|جوا)?\s*(?:ال)?(?:بحث|خانه|عنوان|اول|اخر))")
_UNFINISHED = {"و", "عن", "في", "علي", "من", "ل", "ب", "يعني", "انه", "انو", "ان", "بعدين", "وبعدين", "ثم", "اللي", "الي", "مع", "او", "بس", "لما", "اذا",
               "شو", "طيب", "اممم", "ام", "اه", "بدي", "بدك", "the", "a", "to", "and", "for"}


@dataclass(frozen=True)
class Step:
    kind: str  # local | write | task
    text: str  # as it was heard
    intent: Intent | None = None


def clean(s: str) -> str:
    """One line: a line break could send a message in a chat."""
    return re.sub(r"\s+", " ", _MARKS.sub("", s)).strip()


def steady(s: str) -> str:
    """A guess without its last word, which is often only half said."""
    s = clean(s)
    return s[: s.rfind(" ")] if " " in s else ""


def _verb(tok: str) -> str:
    n = norm(tok)
    return n if n in VERBS else n[1:] if n.startswith("و") and n[1:] in VERBS else ""


# "ابعث لصديقي سمير ...": someone to write to.
_SENDS = set("ابعث ابعت ابعثلي بعث ارسل ارسلي رسل دز راسل تبعث تبعت ترسل send message text".split())
_FRIEND = set("صديقي صديقتي صاحبي صاحبتي رفيقي رفيقتي زميلي زميلتي حبيبي حبيبتي خطيبتي خطيبي مديري استاذي جاري".split())
_FAMILY = set("امي ابوي ابي اخوي اخي اختي عمي خالي خالتي عمتي مرتي زوجتي زوجي ابني بنتي".split())
_FIRST = {"ابو", "ام", "عبد", "ابن", "بنت"}  # a name of two words
_NOT_NAME = set("لي لك له لها لهم لنا لكم لما لو لازم ليش لسا لسه لحد لحتي لانه لان لانو لاني لاي لبكرا لهون لهناك لبعد لقد لكن لقيت لعبت لعبه لون لا ليل لحظه لطيف لذيذ لغه لوين لوحدي لحالي".split())
_NOTE = {"رساله", "مسج", "كلام", "message"}
_LINK = {"انه", "انو", "ان", "اني", "وقله", "قله", "وقلها", "قلها", "وقول", "وقوله", "وقولي", "قوله", "بتقول", "تقول", "فيها", "واحكيله", "واحكيلها", "احكيله", "واكتب", "واكتبله", "واكتبلها", "اكتبله", "وكتبله", "اكتب",
         "بقول", "مكتوب"}
CHATS = {"discord", "ديسكورد", "whatsapp", "واتساب", "واتس", "telegram", "تيليجرام", "تيلجرام", "تلغرام", "messenger", "ماسنجر", "مسنجر", "instagram", "انستغرام", "انستجرام", "انستا", "signal", "slack"}


def is_chat(app: str) -> bool:
    return key(app) in CHATS


def person(said: str, in_chat: bool = False) -> tuple[str, str, str] | None:
    """(who, the app named, the message) of "ابعث لصديقي سمير مرحبا"; None when
    nobody to write to is named. A plain "لسمير" is a person after a sending
    verb, or in a chat program; elsewhere it may be an ordinary word."""
    toks = clean(said).split()
    if not toks:
        return None
    n = [norm(t) for t in toks]
    verb = n[0][1:] if n[0].startswith("و") and (n[0][1:] in _SENDS or n[0][1:] in _SAY or n[0][1:] in WRITE) else n[0]
    sends = verb in _SENDS
    if not (sends or verb in WRITE or verb in _SAY):
        return None
    i, app = 1, ""

    def place(i: int) -> int:
        """Past "على الديسكورد"."""
        nonlocal app
        j = i + 1 if i + 1 < len(n) and n[i] in ("علي", "في", "ع", "ب", "داخل", "on") else i
        if j < len(n) and not app:
            w = key(n[j])
            for cut in ("عال", "بال", "ب", "ع", ""):
                if w.startswith(cut) and key(w[len(cut):]) in CHATS and (cut or j > i):
                    app = key(w[len(cut):])
                    return j + 1
        return i

    i = place(i)
    while i < len(n) and (n[i] in _NOTE or n[i] in ("لي", "له", "الي") and i + 1 < len(n) and n[i + 1].startswith("ل")):
        i += 1
    i = place(i)
    if i < len(n) and n[i] in ("ل", "الي", "علي", "to", "حق") and i + 1 < len(n):
        i += 1
        first = n[i]
    elif i < len(n) and n[i].startswith("ل") and len(n[i]) > 2 and n[i] not in _NOT_NAME:
        first = n[i][1:]
    elif i < len(n) and (n[i] in _FRIEND or verb == "راسل" and n[i] not in _TO_WORDS):
        first = n[i]  # the ل is easily lost
    else:
        return None
    if first in _FRIEND:
        i = i + 1
        if i >= len(n):
            return None  # the name is still to come
        who = toks[i].strip("،,.؟?!:؛")
        if norm(who) in _LINK:
            return None
        if norm(who) in _FIRST and i + 1 < len(n):
            i += 1
            who += " " + toks[i].strip("،,.؟?!:؛")
    elif first in _FAMILY:
        who = first
    elif (sends or in_chat) and not _known(first, "") and len(first) > 1:
        raw = toks[i].strip("،,.؟?!:؛")
        who = raw[1:] if n[i].startswith("ل") and n[i] != first else raw
        if first in _FIRST and i + 1 < len(n):
            i += 1
            who += " " + toks[i].strip("،,.؟?!:؛")
    else:
        return None
    i = place(i + 1)
    while i < len(n) and n[i] in _NOTE | _LINK:
        i += 1
    return who, app, " ".join(toks[i:])


_TO_WORDS = _NOT_NAME | _NOTE | _LINK | {"الناس"}


def sends(said: str) -> bool:
    """The request is to send, not only to write."""
    n = norm(said).split()
    return bool(n) and (n[0] in _SENDS or n[0].startswith("و") and n[0][1:] in _SENDS)


def again(piece: str, opened: str = "", in_chat: bool = False) -> str:
    """A later sentence without the command the user repeats: "اكتب لكلود ..."
    while it is writing to Claude already. "اكتب لي قصيدة" stays, because it is
    something to tell Claude."""
    text = clean(piece)
    toks = text.split()
    n = [norm(t) for t in toks]
    if not n:
        return text
    v = n[0][1:] if n[0].startswith("و") and n[0][1:] in WRITE | _SAY else n[0]
    if p := person(text, in_chat):
        return p[2]
    if v not in WRITE and v not in _SAY:
        return text
    body, where, _ = write_body(text, opened)
    if where or len(toks) == 1:
        return body
    if v in WRITE and v != "كتب" and n[1] not in ("لي", "لنا") and n[1] not in _COMPOSE:
        return body
    return text


def tidy(text: str, opened: str = "", in_chat: bool = False) -> str:
    """A piece of dictation without any command to write in it, also after a
    full stop or in the middle ("... اكتب لك كلود ...")."""
    out = []
    for part in re.split(r"(?<=[.؟?!،,])\s+", clean(text)):
        part = again(part, opened, in_chat)
        toks = part.split()
        for i in range(1, len(toks)):  # in the middle only when the place is named too
            if _verb(toks[i]) in WRITE and norm(toks[i - 1]) not in _TALKS:
                j = i + 1
                while j < len(toks) and _TO.match(norm(toks[j])):
                    j += 1
                if j < len(toks) and opened and _known(toks[j], opened) == key(opened):
                    part = " ".join(toks[:i] + toks[j + 1 :])
                    break
        if part:
            out.append(part)
    return " ".join(out)


_TALKS = {"قلت", "قلتله", "له", "بحكي", "حكيت", "لما", "كلمه", "بقول", "اقول"}
STOPS = {"وقف", "وقفو", "وقفوا", "وقفا", "وقفه", "وقفي", "اوقف", "توقف", "قف", "خلص", "خلصت", "خلصنا", "خلاص", "بطل", "كفايه", "بكفي", "يكفي", "ستوب", "stop", "اسكت", "انهي"}
_HARD = {"وقف", "وقفا", "وقفه", "وقفي", "اوقف", "توقف", "ستوب", "stop"}  # an order even at the end of a sentence
_AFTER_STOP = STOPS | {"كتابه", "الكتابه", "تكتب", "اكتب", "كتابتك", "عن", "هسا", "هلا", "هون", "بس", "هيك", "رفيق", "يا", "طيب", "لو", "سمحت", "typing", "writing", "كل", "شي", "اشي"}
_LEAD = {"يا", "رفيق", "طيب", "بس", "اوكي", "اه", "لا", "هسا", "يلا"}


def stops(text: str) -> bool:
    """The whole of it is an order to stop."""
    n = norm(text).split()
    if not n or len(n) > 6:
        return False
    if n in (["بس"], ["بس", "هيك"]):
        return True
    while len(n) > 1 and n[0] in _LEAD:
        n.pop(0)
    return n[0] in STOPS and all(t in _AFTER_STOP for t in n)


def without_stop(text: str) -> str:
    """"وقف. سكر البينت": the order to stop was carried out before its text
    came, and what follows it is a request of its own."""
    toks = text.split()
    while len(toks) > 1 and toks[0][-1] in ".،,؟?!" and norm(toks[0]) in STOPS:
        toks.pop(0)
    return " ".join(toks)


_ROUGHLY = {"وقف", "وقفو", "وقفوا", "وكفو", "وكفوا", "وقفا", "وقفه", "وقفي", "واقف", "وفكف", "وفقف", "وكف", "نواقف", "اوقف", "stop"}


def stops_roughly(text: str) -> bool:
    """The same for one short word heard by the small model on this computer,
    which spells it in its own way. "موقف" is another word."""
    n = norm(text).split()
    return stops(text) or 0 < len(n) <= 3 and n[-1] in _ROUGHLY and (len(n) == 1 or n[0].startswith("يا"))


def before_stop(text: str) -> str | None:
    """The words before a closing "... وقف", or None when it does not end so."""
    toks = clean(text).split()
    for k in range(min(4, len(toks) - 1), 0, -1):
        tail = [norm(t) for t in toks[-k:]]
        if tail[0] not in STOPS or not all(t in _AFTER_STOP for t in tail):
            continue
        prev = toks[-k - 1]
        if norm(prev) in ("ما", "لا", "مش", "بدون", "ليش", "كيف", "بدي", "لازم"):
            return None
        # "الموضوع خلص" is text; "... خلص" after a pause is not, "وقف" never is
        if tail[0] in _HARD or prev[-1] in ".،,؟?!" or any(t in ("كتابه", "الكتابه", "تكتب", "اكتب", "typing", "writing") for t in tail):
            return " ".join(toks[:-k]).rstrip(" ،,")
    return None


def _says(toks: list[str], i: int, after_open: bool) -> bool:
    """"قول لكلود ..." and, right after opening it, "وقله ..." are writing."""
    n = norm(toks[i])
    if n not in _SAY and not (n.startswith("و") and n[1:] in _SAY):
        return False
    return after_open or (i + 1 < len(toks) - 1 and norm(toks[i + 1]).startswith(("ل", "ب")) and bool(_known(toks[i + 1], "")))


def _leads(toks: list[str], start: int, i: int) -> bool:
    """Whether a command can begin at i: only polite words, a name, or
    another command stand before it."""
    before = [norm(t) for t in toks[start:i]]
    rest = [t for t in before if t not in _FILL and t not in _THEN and t not in ("يا", "انك", "انا", "لا")]
    return not rest or _verb(rest[0]) != "" or all(_known(t, "") for t in rest)


def _friend_next(toks: list[str], i: int) -> bool:
    """"ابعث لصديقي" and the name is not said yet."""
    n = [norm(t) for t in toks[i + 1 :]]
    return len(n) == 1 and (n[0] in _FRIEND or n[0].startswith("ل") and n[0][1:] in _FRIEND)


def split(text: str) -> list[Step]:
    """The steps of a request in order. From a writing verb on, everything is
    what to write."""
    toks = clean(text).split()
    starts, says = [0], -1
    for i, t in enumerate(toks):
        v = _verb(t)
        n = norm(t)
        if (n in _SENDS or n.startswith("و") and n[1:] in _SENDS) and (n in _SENDS or i) and _leads(toks, starts[-1], i):
            if person(" ".join(toks[i:]), True) or _friend_next(toks, i) or i + 1 < len(toks) and norm(toks[i + 1]).startswith("ل") and _known(toks[i + 1], ""):
                if i:
                    starts.append(i)
                says = i
                break
        if v in WRITE and not (_leads(toks, starts[-1], i) and (v != "كتب" or i + 1 < len(toks) and _known(toks[i + 1], ""))):
            v = ""  # "قلت له اكتب", "هو كتب": talk about writing
        if _says(toks, i, i > 0 and any(_verb(x) in OPEN for x in toks[starts[-1] : i])):
            if i:
                starts.append(i)
            says = i
            break
        if i and v:
            before = toks[i - 1]
            joined = norm(t) != v or norm(before) in _THEN or before[-1] in "،,.؛"
            # "بدي تفتح" is one step; a verb after a joining word starts another.
            if joined or v in WRITE or (v in OPEN and _verb(toks[starts[-1]]) in OPEN):
                starts.append(i)
        if v in WRITE:
            break
    out = []
    for a, b in zip(starts, starts[1:] + [len(toks)]):
        part = toks[a:b]
        while len(part) > 1 and norm(part[-1]) in _THEN:
            part.pop()
        while part and (norm(part[0]) in _FILL or len(part) > 1 and norm(part[0]) in _THEN) and a != says:
            part.pop(0)
        said = " ".join(part).strip(" ،,؛")
        first = _verb(part[0]) if part else ""
        if not said:
            continue
        if first and norm(part[0]) != first:
            said = said[1:]  # the joining و
        if b < len(toks) and all(norm(t) == "يا" or _known(t, "") for t in part):
            continue  # "كلود، اكتب ...": only who it is for
        if a == says:
            out.append(Step("write", said))
            continue
        it = match(said)
        if first in WRITE and (it is None or it.kind == "dictate"):
            out.append(Step("write", said, it))
        else:
            out.append(Step("local" if it and it.kind != "dictate" else "write" if it else "task", said, it))
    return out


def _known(word: str, opened: str) -> str:
    """The app or site a word like لكلود, كلود or بالمفكره names, else ""."""
    n = norm(word)
    for cut in ("", "لل", "بال", "عال", "ل", "ب"):
        if n.startswith(cut):
            k = key(n[len(cut):])
            if k and (k in _ALIAS or k in _SITE or k == key(opened)):
                return k
            # "لكلاود": heard with a letter more or less
            if len(k) >= 4 and cut and (near := difflib.get_close_matches(k, [x for x in (*_ALIAS, *_SITE) if len(x) >= 4], n=1, cutoff=0.86)):
                return near[0]
    return ""


def write_body(said: str, opened: str = "") -> tuple[str, str, bool]:
    """(the words to write, the app named as the place, whether the text has to
    be composed) from "اكتب لكلود مرحبا"."""
    toks = clean(said).split()[1:]
    where = ""
    while toks:
        n = norm(toks[0])
        if _TO.match(n):
            toks.pop(0)
        elif n in ("في", "ب", "علي", "داخل", "جوا", "ل", "to", "in") and len(toks) > 1 and _known(toks[1], opened):
            toks.pop(0)
        elif not where and (k := _known(toks[0], opened)):
            where = k
            toks.pop(0)
        else:
            break
    n = [norm(t) for t in toks[:4]]
    if where and n and n[0] in ("رساله", "كلام") and len(toks) > 1:  # "اكتب لكلود رسالة ..." is dictation too
        toks.pop(0)
        while toks and norm(toks[0]) in ("انه", "انو", "تقول", "بتقول", "فيها", "قله", "يقول"):
            toks.pop(0)
        return " ".join(toks), where, False
    compose = bool(n) and (not where or where in _PAPER) and (n[0] in _COMPOSE or (n[0].startswith("ال") and n[0][2:] in _COMPOSE) or bool(_NOT_LITERAL.match(" ".join(n))))
    return " ".join(toks), where, compose


def unfinished(text: str) -> bool:
    toks = norm(text).split()
    if len(toks) > 1 and (toks[-1].removeprefix("ل") in _FRIEND | _FIRST or _TO.match(toks[-1]) and toks[-2].removeprefix("و") in WRITE | _SENDS):
        return True  # "ابعث لصديقي", "اكتب لك": who it is for comes next
    return not toks or toks[-1] in _UNFINISHED or (_verb(toks[-1]) != "" and _verb(toks[-1]) not in ("وقف", "كمل"))
