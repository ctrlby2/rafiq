"""Arabic text normalisation, so spelling variants and tashkeel compare equal."""

from __future__ import annotations

import re
import unicodedata

_MARKS = re.compile(r"[\u0610-\u061a\u064b-\u065f\u0670\u0640]")
_MAP = str.maketrans({"أ": "ا", "إ": "ا", "آ": "ا", "ٱ": "ا", "ى": "ي", "ة": "ه", "ؤ": "و", "ئ": "ي", "گ": "ك", "چ": "ج", "پ": "ب", "ڤ": "ف"})
_PUNCT = re.compile(r"[^\w\s.+#@/:-]")


def norm(s: str) -> str:
    s = unicodedata.normalize("NFKC", s).lower()
    s = _MARKS.sub("", s).translate(_MAP)
    s = _PUNCT.sub(" ", s)
    return re.sub(r"\s+", " ", s).strip(" .:-")


def strip_al(word: str) -> str:
    """Drop the article: الرسام -> رسام."""
    return word[2:] if word.startswith("ال") and len(word) > 4 else word


def key(s: str) -> str:
    return " ".join(strip_al(w) for w in norm(s).split())


_AR = {**dict.fromkeys("ب", "b"), **dict.fromkeys("ف", "f"), **dict.fromkeys("جقغ", "g"), "ك": "k", **dict.fromkeys("سصزث", "s"), "ش": "x",
       **dict.fromkeys("تط", "t"), **dict.fromkeys("دضذظ", "d"), "ر": "r", "ل": "l", "م": "m", "ن": "n"}
_EN = {**dict.fromkeys("bp", "b"), **dict.fromkeys("fv", "f"), **dict.fromkeys("gj", "g"), **dict.fromkeys("kcq", "k"), **dict.fromkeys("sz", "s"),
       "x": "ks", "t": "t", "d": "d", "r": "r", "l": "l", "m": "m", "n": "n"}


def skeleton(s: str) -> str:
    """The consonants of a name, the same for ديسكورد and Discord."""
    s = norm(s)
    s = re.sub(r"[ck]h", "k", s).replace("ph", "f").replace("sh", "\u0634")
    s = re.sub(r"c(?=[eiy])", "s", s)
    out = "".join(_AR.get(c) or _EN.get(c) or (c if c.isdigit() else "") for c in s)
    return re.sub(r"(.)\1+", r"\1", out)
