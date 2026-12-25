"""The little that shows: a status pill, the confirmation window, settings, tray."""

from __future__ import annotations

import ctypes
import json
import queue
import textwrap
import threading
import tkinter as tk
import urllib.error
import urllib.request
import webbrowser
from tkinter import ttk
from typing import Callable

from . import APP_NAME
from .config import CONSENT_VERSION, Config, get_key, set_key

BG, FG, DIM, ACCENT = "#15171c", "#f2f3f5", "#9aa0aa", "#4cc2a0"
COLORS = {"sleep": "#5b616b", "heard": "#4cc2a0", "live": "#4cc2a0", "reply": "#6aa5ff", "act": "#f0b35a", "error": "#ef6b6b", "paused": "#5b616b"}
FONT = "Segoe UI"
KEY_PAGE = "https://aistudio.google.com/api-keys"

WHAT_LEAVES = (
    f"• «{APP_NAME}» بضل يسمع المايك محليًا على جهازك بس عشان يعرف متى تناديه. هاد الصوت ما بنحفظ وما بنبعت.\n"
    "• لما تناديه، صوتك بنبعت لجوجل (Gemini) لحد ما تسكت شوي. وطول ما هو بيسمعك، بنبعت كمان صورة شاشتك كلها كل ثانية، يعني زي فيديو. لما تخلص المحادثة بوقف كل شي.\n"
    "• لما تطلب رسمة، بفتح بحث صور Bing باسم الرسمة بمتصفحك، وبسكّره بعدها.\n"
    "• بالخطة المجانية من Gemini، جوجل ممكن تستخدم المحتوى لتحسين منتجاتها. سكّر أي إشي خاص.\n"
    "• بقدر يحرّك الماوس ويكتب ويفتح برامج. بسألك بس قبل ما يبعث لحدا، أو يدفع، أو يحذف إشي نهائي، أو يشغّل أوامر Terminal. وما بكتب كلمات سر.\n"
    "• بحفظ على جهازك دفتر دروس من طلباتك (شو زبط وشو لأ) عشان يتحسّن، وببعث المناسب منه لـGemini مع الطلب. احكي «شو تعلمت» أو «انسى كل اللي تعلمته».\n"
    "• اكبس Esc مرتين بأي وقت عشان توقفه فورًا."
)


def rtl(text: str, width: int = 84) -> str:
    """Tk lays every line out left to right, which scrambles Arabic mixed with
    English: wrap here and mark each line as right to left."""
    lines = [part for line in text.split("\n") for part in (textwrap.wrap(line, width) or [""])]
    return "\n".join(f"\u202b{line}\u202c" for line in lines)


def _style_window(win: tk.Misc, *, click_through: bool) -> None:
    """Never takes keyboard focus, and is left out of what the model sees."""
    u = ctypes.windll.user32
    win.update_idletasks()
    hwnd = u.GetParent(win.winfo_id()) or win.winfo_id()
    ex = u.GetWindowLongW(hwnd, -20) | 0x08000000 | 0x80  # NOACTIVATE | TOOLWINDOW
    if click_through:
        ex |= 0x20 | 0x80000  # TRANSPARENT | LAYERED
    u.SetWindowLongW(hwnd, -20, ex)
    u.SetWindowDisplayAffinity(hwnd, 0x11)


def check_key(key: str) -> str | None:
    """None when Google accepts the key, else why not. Sends nothing but the key."""
    req = urllib.request.Request("https://generativelanguage.googleapis.com/v1beta/models?pageSize=1", headers={"x-goog-api-key": key})
    try:
        with urllib.request.urlopen(req, timeout=12) as r:
            json.loads(r.read())
        return None
    except urllib.error.HTTPError as exc:
        return "المفتاح غير صحيح" if exc.code in (400, 401, 403) else f"جوجل ردّت بخطأ {exc.code}"
    except Exception:
        return "ما قدرت أوصل للإنترنت"


class UI:
    """Owns Tk on the main thread. Other threads use post()."""

    def __init__(self, cfg: Config, *, on_saved: Callable[[], None], on_pause: Callable[[bool], None], on_quit: Callable[[], None]):
        self.cfg, self.on_saved, self.on_pause, self.on_quit = cfg, on_saved, on_pause, on_quit
        self.q: queue.Queue[Callable[[], None]] = queue.Queue()
        self.root = tk.Tk()
        self.root.withdraw()
        self.pill: tk.Toplevel | None = None
        self.hide_job = None
        self.settings_win: tk.Toplevel | None = None
        self.tray = None
        self.paused = False
        self.asking: Callable[[bool], None] | None = None
        self.root.after(40, self._pump)

    def post(self, fn: Callable[[], None]) -> None:
        self.q.put(fn)

    def _pump(self) -> None:
        while True:
            try:
                fn = self.q.get_nowait()
            except queue.Empty:
                break
            fn()
        self.root.after(40, self._pump)

    # ---- pill --------------------------------------------------------------

    def _make_pill(self) -> None:
        w = self.pill = tk.Toplevel(self.root)
        w.overrideredirect(True)
        w.attributes("-topmost", True, "-alpha", 0.94)
        w.configure(bg=BG)
        self.dot = tk.Label(w, text="●", font=(FONT, 13), bg=BG, fg=ACCENT)
        self.text = tk.Label(w, font=(FONT, 12), bg=BG, fg=FG, justify="right", anchor="e")
        self.dot.pack(side="right", padx=(6, 14), pady=8)
        self.text.pack(side="right", padx=(16, 0), pady=8)
        _style_window(w, click_through=True)

    def status(self, state: str, text: str, hide_after: float | None = 5.0) -> None:
        if self.pill is None:
            self._make_pill()
        self.dot.configure(fg=COLORS.get(state, ACCENT))
        self.text.configure(text=rtl(text if len(text) < 220 else "…" + text[-219:], 70))
        self.pill.update_idletasks()
        w = self.pill.winfo_reqwidth()
        self.pill.geometry(f"+{(self.root.winfo_screenwidth() - w) // 2}+14")
        self.pill.deiconify()
        self.pill.attributes("-topmost", True)
        if self.hide_job:
            self.root.after_cancel(self.hide_job)
            self.hide_job = None
        if hide_after:
            self.hide_job = self.root.after(int(hide_after * 1000), self.pill.withdraw)

    # ---- a circle on the screen --------------------------------------------

    def mark(self, x: float, y: float, note: str, seconds: float = 7.0) -> None:
        """Circles a place and names it; clicks go through."""
        w = tk.Toplevel(self.root)
        w.overrideredirect(True)
        clear = "#010203"
        w.configure(bg=clear)
        w.attributes("-topmost", True, "-transparentcolor", clear)
        c = tk.Canvas(w, width=320, height=150, bg=clear, highlightthickness=0)
        c.pack()
        up = y > w.winfo_screenheight() - 150  # the note goes above near the bottom edge
        cy = 112 if up else 38
        c.create_oval(160 - 34, cy - 34, 160 + 34, cy + 34, outline=ACCENT, width=5)
        t = c.create_text(160, 36 if up else 108, text=rtl(note, 34), fill=FG, font=(FONT, 12, "bold"), justify="center", width=290)
        x1, y1, x2, y2 = c.bbox(t)
        c.tag_lower(c.create_rectangle(x1 - 12, y1 - 7, x2 + 12, y2 + 7, fill=BG, outline=""))
        w.geometry(f"+{int(x) - 160}+{int(y) - cy}")
        _style_window(w, click_through=True)
        w.after(int(seconds * 1000), w.destroy)

    # ---- confirmation ------------------------------------------------------

    def answer(self, ok: bool) -> None:
        """The answer was spoken."""
        if self.asking:
            self.asking(ok)

    def confirm(self, what: str, answer: Callable[[bool], None], seconds: int = 20, *, by_voice: bool = False) -> None:
        """One line at the top of the screen, under the status, never in the middle."""
        self.answer(False)  # one question at a time
        w = tk.Toplevel(self.root)
        w.overrideredirect(True)
        w.attributes("-topmost", True)
        w.configure(bg=ACCENT, padx=1, pady=1)
        box = tk.Frame(w, bg=BG, padx=12, pady=7)
        box.pack()
        done = False

        def close(ok: bool) -> None:
            nonlocal done
            if not done:
                done, self.asking = True, None
                w.destroy()
                answer(ok)

        self.asking = close
        tk.Label(box, text=rtl(what + ("  (احكي «ابعث» أو «لا»)" if by_voice else ""), 60), font=(FONT, 11), bg=BG, fg=FG, justify="right").pack(side="right", padx=(12, 0))
        for label, ok, bg, fg in (("آه", True, ACCENT, "#0c1512"), ("لا", False, "#2a2e36", FG)):
            tk.Button(box, text=label, command=lambda ok=ok: close(ok), font=(FONT, 10), bg=bg, fg=fg, activebackground=bg, relief="flat",
                      padx=14, pady=1, cursor="hand2").pack(side="right", padx=(6, 0))
        w.after(seconds * 1000, lambda: close(False))
        w.update_idletasks()
        w.geometry(f"+{(w.winfo_screenwidth() - w.winfo_reqwidth()) // 2}+64")
        _style_window(w, click_through=False)

    # ---- settings and first run -------------------------------------------

    def settings(self) -> None:
        if self.settings_win is not None and self.settings_win.winfo_exists():
            self.settings_win.lift()
            return
        cfg = self.cfg
        w = self.settings_win = tk.Toplevel(self.root)
        w.title(f"إعدادات {APP_NAME}")
        w.configure(bg=BG, padx=24, pady=10)
        w.resizable(False, False)
        ctypes.windll.user32.SetWindowDisplayAffinity(ctypes.windll.user32.GetParent(w.winfo_id()), 0x11)

        def label(text: str, *, size=11, color=FG, bold=False, pady=(0, 3), width=84) -> tk.Label:
            x = tk.Label(w, text=rtl(text, width), font=(FONT, size, "bold" if bold else "normal"), bg=BG, fg=color, justify="right")
            x.pack(anchor="e", pady=pady)
            return x

        label(f"أهلًا، أنا {APP_NAME}", size=16, bold=True, pady=0)
        label("مساعد صوتي بشوف شاشتك وبنفّذ اللي بتطلبه.", color=DIM, pady=(0, 8))
        label("شو بطلع من جهازك", bold=True)
        label(WHAT_LEAVES, size=10, color=DIM, pady=(0, 8), width=104)

        label("مفتاح Gemini الخاص فيك", bold=True)
        row = tk.Frame(w, bg=BG)
        row.pack(fill="x")
        entry = tk.Entry(row, show="•", font=(FONT, 11), bg="#22252c", fg=FG, insertbackground=FG, relief="flat", width=44)
        entry.pack(side="right", ipady=6, fill="x", expand=True)
        tk.Button(row, text="اعمل مفتاح", command=lambda: webbrowser.open(KEY_PAGE), font=(FONT, 10), bg="#2a2e36", fg=FG, relief="flat",
                  padx=12, pady=4, cursor="hand2").pack(side="left", padx=(0, 10))
        saved = bool(get_key())
        label("محفوظ في مفتاح. اترك الخانة فاضية إذا ما بدك تغيّره." if saved else
              "بنحفظ بخزنة ويندوز (Credential Manager) على جهازك. بدونه بتشتغل بس الأوامر البسيطة زي «افتح يوتيوب».",
              size=9, color=DIM, pady=(3, 7), width=110)

        label("الأسماء اللي بصحى عليها (افصل بينهم بفاصلة)", bold=True)
        wake = tk.Entry(w, font=(FONT, 11), bg="#22252c", fg=FG, insertbackground=FG, relief="flat", justify="right")
        wake.insert(0, "، ".join(cfg.wake_words))
        wake.pack(fill="x", ipady=4, pady=(0, 6))

        see = tk.BooleanVar(value=cfg.see_screen)
        agree = tk.BooleanVar(value=cfg.consented)
        self._vars = (see, agree)  # freed on this thread, never by another one's cleanup
        style = ttk.Style(w)
        style.theme_use("clam")
        style.configure("R.TCheckbutton", background=BG, foreground=FG, font=(FONT, 10))
        style.map("R.TCheckbutton", background=[("active", BG)])
        for text, var in (("خلّيه يشوف الشاشة وهو بيسمعك", see), ("قرأت شو بطلع من جهازي وموافق", agree)):
            ttk.Checkbutton(w, text=rtl(text), variable=var, style="R.TCheckbutton").pack(anchor="e")
        note = label("", size=10, color=COLORS["error"], pady=(2, 0))

        def save() -> None:
            names = [n.strip() for n in wake.get().replace(",", "،").split("،") if n.strip()]
            if not agree.get():
                note.configure(text=rtl("لازم توافق أول عشان يبلّش."))
                return
            if not names:
                note.configure(text=rtl("اكتب اسم واحد على الأقل."))
                return
            key = entry.get().strip()
            button.configure(state="disabled")
            note.configure(text=rtl("بفحص المفتاح…" if key else ""), fg=DIM)

            def finish(problem: str | None) -> None:
                button.configure(state="normal")
                if problem:
                    note.configure(text=rtl(problem), fg=COLORS["error"])
                    return
                if key:
                    set_key(key)
                cfg.wake_words, cfg.see_screen, cfg.consent = names, see.get(), CONSENT_VERSION
                cfg.save()
                w.destroy()
                self.on_saved()

            if key:
                threading.Thread(target=lambda: (lambda p: self.post(lambda: finish(p)))(check_key(key)), daemon=True).start()
            else:
                finish(None)

        button = tk.Button(w, text="حفظ وتشغيل", command=save, font=(FONT, 12, "bold"), bg=ACCENT, fg="#0c1512", relief="flat", padx=24, pady=3,
                           cursor="hand2")
        button.pack(anchor="e", pady=(2, 0))
        w.update_idletasks()
        w.geometry(f"+{(w.winfo_screenwidth() - w.winfo_reqwidth()) // 2}+{max(0, (w.winfo_screenheight() - w.winfo_reqheight() - 90) // 3)}")

    # ---- tray --------------------------------------------------------------

    def start_tray(self) -> None:
        import pystray
        from PIL import Image, ImageDraw

        from . import autostart

        def icon(color: str) -> Image.Image:
            img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
            d = ImageDraw.Draw(img)
            d.ellipse((4, 4, 60, 60), fill=BG)
            d.ellipse((18, 18, 46, 46), fill=color)
            return img

        def toggle(_i, _item) -> None:
            self.on_pause(not self.paused)  # answers with show_paused

        self.icon = icon

        def auto(_i, _item) -> None:
            autostart.set_enabled(not autostart.enabled())

        self.tray = pystray.Icon("rafiq", icon(ACCENT), APP_NAME, pystray.Menu(
            pystray.MenuItem("وقّف السماع", toggle, checked=lambda _: self.paused),
            pystray.MenuItem("الإعدادات", lambda *_: self.post(self.settings), default=True),
            pystray.MenuItem("شغّله مع ويندوز", auto, checked=lambda _: autostart.enabled()),
            pystray.MenuItem("خروج", lambda *_: self.post(self.on_quit)),
        ))
        self.tray.run_detached()

    def show_paused(self, paused: bool) -> None:
        self.paused = paused
        if self.tray is not None:
            self.tray.icon = self.icon(COLORS["paused"] if paused else ACCENT)
            self.tray.update_menu()

    def close(self) -> None:
        if self.tray is not None:
            self.tray.stop()
        self.root.quit()
