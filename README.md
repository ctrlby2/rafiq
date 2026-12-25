<div dir="rtl">

# رفيق

مساعد صوتي لويندوز بيفهم عربي. بتحكي «يا رفيق» وبتطلب، وهو بيشوف الشاشة وبيفتح البرامج وبيكبس وبيكتب وبيرسم بـPaint.

## شو لازم يكون عندك

- ويندوز 10 (2004 أو أحدث) أو ويندوز 11، نسخة 64-bit
- مايك وإنترنت
- حوالي 700 ميجا مساحة فاضية
- مفتاح Gemini خاص فيك من [Google AI Studio](https://aistudio.google.com/api-keys)

## التثبيت

### الطريقة السهلة

1. [نزّل الملف من هون](../../archive/refs/heads/main.zip).
2. اكبس عليه يمين واختار **Extract All**. لا تشغّله من جوا الـzip.
3. افتح المجلد واكبس مرتين على **Install.cmd**. إذا Python مش موجود، بينزّله لحاله. أول مرة بتاخذ كم دقيقة، ورسائل `Warning` الصفرا عادية. المهم آخر سطر يكون `Done`.
4. لما يخلص، افتح **Rafiq** من قائمة Start.
5. اقرأ شو بينبعث من جهازك، حط مفتاحك، وافق، واحفظ.

ويندوز ممكن يحذرك لأن الملف من الإنترنت ومش موقّع. الكود كله موجود هون، فبتقدر تقرأه قبل ما تقرر تكمّل.

### مع Claude Code

شغّل هذا الأمر عشان ينحط المشروع بمجلد السكيلز:

</div>

```powershell
git clone https://github.com/ctrlby2/rafiq "$HOME\.claude\skills\rafiq"
```

<div dir="rtl">

بعدها افتح Claude Code واحكيله: «ثبّت رفيق».

## كيف تستخدمه

| بدك | احكي أو اكبس |
|---|---|
| يسمعك | «يا رفيق» أو Ctrl+Alt+R |
| تفتح برنامج | «افتح ديسكورد» |
| تكتب | «افتح كلود واكتب مرحبا…» |
| ترسم | «ارسم لي يد تحكم» |
| تلعب خمّن المكان | افتح [OpenGuessr](https://openguessr.com) واحكي «العب» |
| توقفه | «وقف» أو Esc مرتين |
| تسكّر المايك عنه | Ctrl+Alt+D |

بيسألك قبل ما يبعث رسالة لحدا، أو يدفع، أو يحذف نهائيًا.

## الخصوصية والتكلفة

- كلمة «يا رفيق» بتنعرف على جهازك. بعدها، لحد ما يوقف يسمع، صوتك وصور الشاشة بتروح لـGoogle Gemini على مفتاحك إنت.
- سكّر أي إشي خاص قبل ما تناديه.
- بالخطة المجانية، Google ممكن تستخدم المحتوى لتحسين منتجاتها. بالخطة المدفوعة الاستهلاك على حسابك.
- مفتاحك بينحفظ بـWindows Credential Manager. لا تبعثه لحدا ولا تحطه بـGitHub.

## التحديث والحذف

- **التحديث:** نزّل النسخة الجديدة وشغّل `Install.cmd` مرة ثانية. إعداداتك بتضل.
- **الحذف:** من مجلد المشروع:

</div>

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\uninstall.ps1
```

<div dir="rtl">

## إذا في مشكلة

شغّل الفحص وشوف أي سطر مكتوب فيه `FAIL`:

</div>

```powershell
& "$HOME\.rafiq\venv\Scripts\python.exe" -m rafiq doctor
```

---

## English

Rafiq is an Arabic-first voice assistant for 64-bit Windows 10/11. It sees the screen, opens apps, clicks, types and draws in Paint, using your own Gemini key.

**Install:** [download the ZIP](../../archive/refs/heads/main.zip), extract it, double-click `Install.cmd`, then open **Rafiq** from the Start menu and enter your key. With Claude Code, clone this repository into `~/.claude/skills/rafiq` and ask it to install Rafiq.

**Privacy:** the wake word is recognised on your computer. After it, your speech and pictures of the screen go to Google Gemini until listening ends.

Technical details are in [SKILL.md](SKILL.md).

## License

MIT. Built on [Freefall](https://github.com/walidboulanouar/freefall) (MIT). Map data: Natural Earth, public domain.
