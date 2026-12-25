"""python -m rafiq [run | setup | do TEXT | doctor | stop | autostart on|off | forget-key]"""

from __future__ import annotations

import argparse
import ctypes
import logging
import logging.handlers
import sys
import threading

from . import APP_NAME, __version__
from .config import HOME, LOG_PATH, Config, delete_key, get_key

_EVENT = "Local\\rafiq-stop"


def _log(console: bool) -> None:
    HOME.mkdir(parents=True, exist_ok=True)
    handlers: list[logging.Handler] = [logging.handlers.RotatingFileHandler(LOG_PATH, maxBytes=500_000, backupCount=1, encoding="utf-8")]
    if console:
        handlers.append(logging.StreamHandler())
    logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(name)s %(levelname)s %(message)s", handlers=handlers)
    logging.getLogger("rafiq").setLevel(logging.INFO)


def _single() -> int | None:
    """The stop event of this run, or None when another one is running."""
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateEventW.restype = ctypes.c_void_p
    h = k.CreateEventW(None, True, False, _EVENT)
    return None if ctypes.get_last_error() == 183 else h


def run(setup: bool = False) -> int:
    from .app import Assistant
    from .ui import UI

    event = _single()
    if event is None:
        print(f"{APP_NAME} already runs: look for its icon next to the clock", file=sys.stderr)
        return 3
    from freefall._win32 import ensure_dpi_aware

    ensure_dpi_aware()
    cfg = Config.load()
    bot: list[Assistant] = []

    def saved() -> None:
        if bot:
            bot[0].reload()
        else:
            begin()

    def begin() -> None:
        a = Assistant(cfg, ui)
        bot.append(a)
        a.start()

    def quit_() -> None:
        if bot:
            bot[0].stop()
        ui.close()

    ui = UI(cfg, on_saved=saved, on_pause=lambda p: bot and bot[0].set_paused(p), on_quit=quit_)
    ui.start_tray()

    def wait_stop() -> None:
        k = ctypes.WinDLL("kernel32")
        k.WaitForSingleObject(ctypes.c_void_p(event), 0xFFFFFFFF)
        ui.post(quit_)

    threading.Thread(target=wait_stop, daemon=True).start()
    if cfg.consented:
        begin()  # the microphone opens only after the user agreed once
    if setup or not cfg.consented:
        ui.settings()
    ui.root.mainloop()
    return 0


def do(text: str) -> int:
    """One typed request, as if it followed the wake word. Confirmations count as no."""
    import asyncio

    from .app import Assistant

    a = Assistant(Config.load())
    if not a.cfg.consented:
        print("run setup first", file=sys.stderr)
        return 2
    a.mic = False  # type: ignore[assignment]  # no microphone for a typed request
    a.start()
    a.ready.wait(20)
    if a.failed:
        return 1
    asyncio.run_coroutine_threadsafe(a.handle(text), a.loop).result(300)
    a.mic = None
    a.stop()
    return 0


def doctor() -> int:
    ok = True

    def line(good: bool | None, name: str, detail: str = "") -> None:
        nonlocal ok
        ok = ok and good is not False
        print(f"[{ {True: 'ok', False: 'FAIL', None: '--'}[good] }] {name}{': ' + detail if detail else ''}")

    line(sys.getwindowsversion().build >= 19041, "Windows", str(sys.getwindowsversion().build))
    cfg = Config.load()
    line(None if not cfg.consented else True, "consent", "given" if cfg.consented else "not yet: run setup")
    key = get_key()
    if key:
        from .ui import check_key

        problem = check_key(key)
        line(problem is None, "Gemini key", "works" if problem is None else problem)
    else:
        line(None, "Gemini key", "not set: only simple commands work")
    try:
        import sounddevice as sd

        line(True, "microphone", sd.query_devices(cfg.input_device, "input")["name"])
        line(True, "speaker", sd.query_devices(cfg.output_device, "output")["name"])
    except Exception as exc:
        line(False, "sound", str(exc))
    try:
        from .windows_ui import Controls, Screen, foreground

        f = Screen().grab()
        line(True, "screen", f"{f.width}x{f.height}")
        line(bool(Controls().tree(foreground())) or None, "window controls")
    except Exception as exc:
        line(False, "screen", str(exc))
    try:
        from .apps import installed

        line(len(installed()) > 5, "installed apps", str(len(installed())))
    except Exception as exc:
        line(False, "installed apps", str(exc))
    try:
        from .ears import Transcriber

        Transcriber(cfg.whisper_model, cfg.language).load()
        line(True, "wake word model", cfg.whisper_model)
    except Exception as exc:
        line(False, "wake word model", str(exc))
    return 0 if ok else 1


def stop() -> int:
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.OpenEventW.restype = ctypes.c_void_p
    h = k.OpenEventW(2, False, _EVENT)
    if not h:
        print("not running")
        return 0
    k.SetEvent(ctypes.c_void_p(h))
    print("stopped")
    return 0


def main() -> int:
    for s in (sys.stdout, sys.stderr):
        if s is not None and hasattr(s, "reconfigure"):
            s.reconfigure(encoding="utf-8", errors="replace")
    p = argparse.ArgumentParser(prog="rafiq", description=__doc__)
    p.add_argument("--version", action="version", version=__version__)
    sub = p.add_subparsers(dest="cmd")
    for name in ("run", "setup", "doctor", "stop", "forget-key"):
        sub.add_parser(name)
    sub.add_parser("do").add_argument("text")
    sub.add_parser("autostart").add_argument("state", choices=["on", "off"])
    a = p.parse_args()
    _log(console=a.cmd == "do")
    if a.cmd in (None, "run", "setup"):
        return run(setup=a.cmd == "setup")
    if a.cmd == "do":
        return do(a.text)
    if a.cmd == "doctor":
        return doctor()
    if a.cmd == "stop":
        return stop()
    if a.cmd == "forget-key":
        delete_key()
        return 0
    from . import autostart

    autostart.set_enabled(a.state == "on")
    return 0


if __name__ == "__main__":
    sys.exit(main())
