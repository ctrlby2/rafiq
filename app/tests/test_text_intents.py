import pytest

from rafiq import apps
from rafiq.intents import Intent, match, split_wake

WAKE = ["رفيق", "جارفيس"]


@pytest.fixture(autouse=True)
def fake_apps(monkeypatch):
    names = ["Paint", "Calculator", "Google Chrome", "Notepad", "File Explorer", "Word", "Blender 5.3", "Settings"]
    monkeypatch.setattr(apps, "_apps", {apps.key(n): (n, "id:" + n) for n in names})


@pytest.mark.parametrize("heard,rest", [
    ("يا رفيق، افتحلي يوتيوب.", "افتحلي يوتيوب"),
    ("رفيق", ""),
    ("جارفس افتح الرسام", "افتح الرسام"),
    ("يا جارفيس شو في على الشاشة؟", "شو في علي الشاشه"),
    ("مبارح رحنا على السوق وشرينا خضرة", None),
    ("كنت مع واحد رفيق من زمان", None),
    ("في طريق طويل", None),
    ("يارفيق افتح يوتيوب", "افتح يوتيوب"),
    ("يرفيق افتح كروم", "افتح كروم"),
    ("يجار فيس ارسملي بيت", "ارسملي بيت"),
    ("يا رفق", ""),
    ("الطريق طويل والجو بارد", None),
    ("يا صديقي كيفك", None),
    ("يا رجل شو هاد", None),
    ("افتح الباب يا احمد", None),
])
def test_wake(heard, rest):
    assert split_wake(heard, WAKE) == rest


@pytest.mark.parametrize("phrase,want", [
    ("افتحلي يوتيوب", Intent("open", "يوتيوب")),
    ("افتح لي الرسام", Intent("open", "الرسام")),
    ("شغّل الآلة الحاسبة.", Intent("open", "الاله الحاسبه")),
    ("لو سمحت افتح كروم", Intent("open", "كروم")),
    ("ابحث عن مطاعم في عمّان", Intent("search", "مطاعم في عمّان")),
    ("ابحث عن أغاني فيروز في اليوتيوب", Intent("search", "أغاني فيروز", where="youtube")),
    ("علّي الصوت", Intent("sound", "up", 3)),
    ("خلص", Intent("stop")),
    ("انزل تحت", Intent("scroll", "down")),
    ("افتح الرسام وارسم بيت", None),
    ("افتح المفكرة واكتب مرحبا", None),
    ("شو في على الشاشة", None),
    ("ارسم لي شمس", None),
])
def test_match(phrase, want):
    assert match(phrase) == want


@pytest.mark.parametrize("name,kind,value", [
    ("يوتيوب", "site", "https://www.youtube.com"),
    ("اليوتيوب", "site", "https://www.youtube.com"),
    ("الرسام", "app", "id:Paint"),
    ("الاله الحاسبه", "app", "id:Calculator"),
    ("برنامج الوورد", "app", "id:Word"),
    ("بلندر", "app", "id:Blender 5.3"),
    ("كروم", "app", "id:Google Chrome"),
    ("ليوتيوب", "site", "https://www.youtube.com"),
    ("الرسم", "app", "id:Paint"),
    ("example.com", "site", "https://example.com"),
])
def test_resolve(name, kind, value):
    t = apps.resolve(name)
    assert t and (t.kind, t.value) == (kind, value)


@pytest.mark.parametrize("name", ["زرافة", "شي", "برنامج مش موجود ابدا"])
def test_resolve_unknown(name):
    assert apps.resolve(name) is None


@pytest.mark.parametrize("url", ["file:///c:/windows", "javascript:alert(1)", "ms-settings:", "C:\\x.exe"])
def test_only_web_links(url):
    with pytest.raises(ValueError):
        apps.open_url(url)
