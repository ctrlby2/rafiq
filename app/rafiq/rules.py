"""When Rafiq asks before it does something, and what counts as a yes.

Only for what reaches other people or cannot be undone: sending, paying,
deleting for good, commands in a terminal. Closing, opening, writing and
deleting written text never ask.
"""

from __future__ import annotations

import re

from .text import norm

# A button's own short name. "How to delete a page" as a video title is not one.
_SENDS = re.compile(r"(?i)\b(?:send|submit|post|publish|tweet)\b|(?:^|\s)(?:ال|و)?(?:ارسال|ارسل|ابعث|نشر|انشر|تغريد)(?:\s|$)")
_PAYS = re.compile(r"(?i)\b(?:pay|buy|purchase|check ?out|place (?:your )?order|order now|subscribe|donate|transfer|withdraw)\b"
                   r"|(?:^|\s)(?:ال|و)?(?:دفع|ادفع|شراء|اشتر|اشتري|اطلب الان|اتمام الطلب|اشتراك|تبرع|تحويل)(?:\s|$)")
_DELETES = re.compile(r"(?i)\bdelete\b|(?:^|\s)(?:ال|و)?(?:حذف|احذف)(?:\s|$)")
_FOR_GOOD = re.compile(r"(?i)\b(?:uninstall|factory reset|erase|empty (?:recycle bin|trash)|permanently)\b|(?:^|\s)(?:ال|و)?(?:ازاله التثبيت|تهيئه|افراغ|نهائيا)(?:\s|$)")
# "احذف هاي الرسالة": written text, which they asked to delete.
_WRITTEN = re.compile(r"رسال|مسج|كلم|كلام|نص|سطر|جمل|كتاب|كتب|مكتوب|تعليق|message|text|word|line|comment")
_WIPE = re.compile(r"حذف|امسح|مسح|شيل|delete|remove|erase|clear")
_RUNS = re.compile(r"(?i)terminal|console|shell|powershell")
_MAIL_AND_CHAT = {"discord.exe", "whatsapp.exe", "whatsapp.root.exe", "telegram.exe", "slack.exe", "ms-teams.exe", "teams.exe", "signal.exe", "outlook.exe", "olk.exe", "hxoutlook.exe",
                  "messenger.exe", "viber.exe", "thunderbird.exe", "instagram.exe"}
_CHAT_PAGE = re.compile(r"(?i)whatsapp|messenger|discord|telegram|gmail|outlook|instagram|slack|microsoft teams|/ x\b|facebook|واتساب|ماسنجر|انستغرام")
_SEND = re.compile(r"ابعث|ابعت|بعث|ارسل|رسل|راسل|دز|انشر|send|submit|post")
_TO_PEOPLE = re.compile(r"message|reply|comment|chat|رسال|رد |تعليق|دردش|محادث")
_MACHINES = re.compile(r"claude|chatgpt|gemini|copilot|كلود")  # a message to one of these reaches nobody
_SEARCHES = re.compile(r"(?i)search|find|address|switcher|where would you like|بحث|ابحث|عنوان")


def chat_window(exe: str, title: str) -> bool:
    return exe in _MAIL_AND_CHAT or bool(_CHAT_PAGE.search(title))


def must_ask(verb: str, keys: list[str], targets: list[dict], exe: str, title: str, request: str) -> bool:
    said = norm(request)
    if verb == "press":
        k = set(keys)
        if k == {"shift", "forwarddelete"}:  # past the recycle bin
            return True
        if k in ({"control", "return"}, {"cmd", "return"}):
            return True
        if k == {"return"}:
            names = " ".join(str(t.get(f) or "") for t in targets for f in ("title", "id", "cls"))
            if exe == "explorer.exe" and norm(title) in ("run", "تشغيل") or _RUNS.search(names):
                return True
            if _SEARCHES.search(norm(names)) or any(t.get("role") == "AXSearchField" for t in targets):
                return False
            if _TO_PEOPLE.search(norm(names)) and not _MACHINES.search(norm(names + " " + title)) and exe not in ("claude.exe", "chatgpt.exe"):
                return True
            return chat_window(exe, title) or bool(_SEND.search(said)) or _risky(targets, exe, title, said)
        return k == {"space"} and _risky(targets, exe, title, said)
    return verb in ("click", "double", "drag", "el_press") and _risky(targets, exe, title, said)


def _risky(targets: list[dict], exe: str, title: str, said: str) -> bool:
    for t in targets:
        name, role = norm(str(t.get("title") or "")), t.get("role")
        if role in ("AXTextField", "AXTextArea", "AXSearchField", "AXComboBox", "AXTab") or len(name.split()) > (3 if role == "AXLink" else 5):
            continue
        if exe == "explorer.exe":
            if re.match(r"(?i)format |تهيئ", title) and re.search(r"start|بدء|ابد", name):
                return True
            if _DELETES.search(name) and not _FOR_GOOD.search(name):
                continue  # goes to the recycle bin
        if _DELETES.search(name) and not (_WIPE.search(said) and _WRITTEN.search(said)):
            return True
        if _PAYS.search(name) and not ("YouTube" in title and re.search("subscribe|اشتر", name)):
            return True
        if _SENDS.search(name) or _FOR_GOOD.search(name):
            return True
    return False


_YES = set("اه ايوه ايوا اي نعم اوكي اوك ok okay yes تمام نفذ نفذها ابعث ابعثها ابعثه ابعت ابعتها ارسل ارسلها send اكيد موافق ماشي يلا دزها".split())
_NO = set("لا لاا الغي الغيها وقف خلص بلاش استني لاتبعث بطل كنسل no cancel stop".split())
_SOFT = set("يا رفيق هسا هلا طيب خلص it لو سمحت عادي".split())


def answer(text: str) -> bool | None:
    """The answer in a short reply to "send it?", or None when it is not one."""
    toks = norm(text).split()
    if not 0 < len(toks) <= 4:
        return None
    if toks[0] in _NO or toks[0] in ("ما", "مش"):
        return False
    if any(t in _YES for t in toks) and all(t in _YES or t in _SOFT for t in toks):
        return True
    return None
