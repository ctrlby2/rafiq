import pytest

from rafiq.agent import refusal
from rafiq.brain import before_stop, person, split, stops, stops_roughly, tidy, unfinished, without_stop, write_body
from rafiq.intents import Intent, match


def kinds(text):
    return [(s.kind, s.intent.text if s.intent else s.text) for s in split(text)]


@pytest.mark.parametrize("text,want", [
    ("افتح لي كلود واكتب لكلود مرحبا كيفك", [("local", "كلود"), ("write", "اكتب لكلود مرحبا كيفك")]),
    ("افتح لي كلود، واكتب له افتح الملف واحذف السطر", [("local", "كلود"), ("write", "اكتب له افتح الملف واحذف السطر")]),
    ("افتح الديسكورد وبعدين افتح بريف وابحث عن سعر الذهب اليوم.", [("local", "الديسكورد"), ("local", "بريف"), ("local", "سعر الذهب اليوم")]),
    ("ابحث لي داخل اليوتيوب عن ماهر كو سلامة.", [("local", "ماهر كو سلامة")]),
    ("افتح يوتيوب", [("local", "يوتيوب")]),
    ("اكبس على الفيديو الثاني", [("task", "اكبس على الفيديو الثاني")]),
    ("افتح الرسام وارسم بيت وشمس", [("local", "الرسام"), ("task", "ارسم بيت وشمس")]),
    ("اكتب ورايي", [("write", "")]),
])
def test_steps(text, want):
    assert kinds(text) == want


def test_the_place_and_words_of_a_search():
    assert match("ابحث لي داخل اليوتيوب عن ماهر كو سلامة") == Intent("search", "ماهر كو سلامة", where="youtube")
    assert match("ابحث بجوجل عن الطقس").where == "web" and match("ابحث عن الطقس").where == ""
    assert match("افتح تاب جديدة") == Intent("press", "ctrl+t")


@pytest.mark.parametrize("said,body,where,compose", [
    ("اكتب لكلود مرحبا كيفك اليوم", "مرحبا كيفك اليوم", "كلود", False),
    ("اكتب لي كلود مرحبا", "مرحبا", "كلود", False),
    ("اكتب له انا جاي", "انا جاي", "", False),
    ("اكتب بالمفكرة قائمة", "قائمة", "مفكره", True),
    ("اكتب لي رسالة لمديري عن الاجازة", "رسالة لمديري عن الاجازة", "", True),
    ("اكتب مرحبا", "مرحبا", "", False),
])
def test_what_to_write(said, body, where, compose):
    assert write_body(said) == (body, where, compose)


def test_a_sentence_that_goes_on():
    assert unfinished("افتح لي كلود و") and unfinished("ابحث عن") and unfinished("افتح")
    assert not unfinished("افتح يوتيوب") and not unfinished("علي الصوت")


@pytest.mark.parametrize("name,args,heard,allowed", [
    ("sound", {"change": "mute"}, "ابحث باليوتيوب عن ماهر", False),
    ("sound", {"change": "mute", "where": "windows"}, "اكتم الصوت", False),
    ("sound", {"change": "mute", "where": "windows"}, "اكتم صوت الجهاز", True),
    ("sound", {"change": "up"}, "علي الصوت", True),
    ("press", {"keys": "ctrl+t"}, "ابحث عن ماهر", False),
    ("press", {"keys": "ctrl+t"}, "افتح تاب جديدة", True),
    ("press", {"keys": "volumemute"}, "شغل الفيديو", False),
    ("close_window", {}, "افتح بريف", False),
    ("type_text", {"text": "x", "enter": True}, "اكتب مرحبا", False),
    ("type_text", {"text": "x"}, "اكبس على الفيديو", False),
    ("type_text", {"text": "x"}, "رد عليه", True),
    ("close_window", {}, "طفي البينت", True),
])
def test_nothing_the_user_did_not_ask_for(name, args, heard, allowed):
    assert (refusal(name, args, heard, []) is None) == allowed


def test_no_step_runs_twice():
    assert refusal("search", {"query": "a", "where": "youtube"}, "ابحث", [("search", '{"query": "a", "where": "youtube"}')])
    assert refusal("video", {"action": "next"}, "الفيديو التالي", [("video", '{"action": "next"}')])
    c = ("click", '{"target": "a", "x": 1, "y": 1}')
    assert refusal("click", {"target": "a", "x": 1, "y": 1}, "اكبس", [c]) is None and refusal("click", {"target": "a", "x": 1, "y": 1}, "اكبس", [c] * 3)


@pytest.mark.parametrize("said,chat,want", [
    ("ابعث لصديقي سمير مرحبا كيفك", False, ("سمير", "", "مرحبا كيفك")),
    ("ابعث على الواتساب لابو محمد شو الاخبار", False, ("ابو محمد", "واتساب", "شو الاخبار")),
    ("ابعث رسالة لأمي قلها انا جاي", False, ("امي", "", "انا جاي")),
    ("اكتب لسمير مرحبا", True, ("سمير", "", "مرحبا")),
    ("اكتب لسمير مرحبا", False, None),
    ("ابعث لكلود مرحبا", True, None),
    ("اكتب لازم نروح", True, None),
])
def test_who_a_message_is_for(said, chat, want):
    assert person(said, chat) == want


def test_text_without_commands():
    assert tidy("مرحبا اكتب لك كلود شو رايك", "كلود") == "مرحبا شو رايك"
    assert tidy("اكتب لي قصيدة عن البحر", "كلود") == "اكتب لي قصيدة عن البحر"  # said to Claude
    assert tidy("قلت له اكتب لكلود شي", "كلود") == "قلت له اكتب لكلود شي"


def test_orders_to_stop():
    assert all(map(stops, ("وقف", "وقّف.", "يا رفيق وقف", "خلص وقف", "لا وقف", "بس هيك"))) and not stops("وقف السيارة هون") and not stops("")
    assert stops_roughly("وفكف") and stops_roughly("يارفقوا نواقف") and not stops_roughly("موقف") and not stops_roughly("شوية شوية")
    assert without_stop("وقفوا. سكر البينت") == "سكر البينت" and without_stop("وقف الفيديو") == "وقف الفيديو" and without_stop("وقف.") == "وقف."
    assert before_stop("مرحبا وقف") == "مرحبا" and before_stop("الموضوع خلص") is None and before_stop("ما بدي وقف") is None
