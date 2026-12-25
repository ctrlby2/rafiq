"""Settings in ~/.rafiq/config.json; the API key in Windows Credential Manager."""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path

from . import APP_ID, APP_NAME

HOME = Path(os.environ.get("RAFIQ_HOME") or Path.home() / f".{APP_ID}")
CONFIG_PATH = HOME / "config.json"
LOG_PATH = HOME / "rafiq.log"
CONSENT_VERSION = 2  # 2: the screen goes out every second while it listens


@dataclass
class Config:
    wake_words: list[str] = field(default_factory=lambda: [APP_NAME, "جارفيس"])
    language: str = "ar"
    dialect: str = "الأردنية"  # the dialect of its short written answers
    speech_model: str = "gemini-transcribe-live-1"  # turns speech into text while the user talks
    speech_languages: list[str] = field(default_factory=lambda: ["ar-EG", "en-US"])  # the only Arabic code it lists
    # Keep seeing the screen while a conversation is open and decide in about half a second. Empty: one picture for each step.
    live_models: list[str] = field(default_factory=lambda: ["gemini-3.1-flash-live-preview", "gemini-3.8-live"])
    # Sees the screen and acts. The next one is tried when one is busy or out of quota.
    agent_models: list[str] = field(default_factory=lambda: ["gemini-3.5-flash-lite", "gemini-3.1-flash-lite", "gemini-3.6-flash"])
    agent_thinking: str = "minimal"  # low or medium: more careful and slower
    whisper_model: str = "base"  # on this computer: hears the name
    follow_up_seconds: float = 10.0  # after a request, more can be said without the name
    write_pause_seconds: float = 6.0  # writing ends after this much quiet
    hotkey: str = "ctrl+alt+r"  # starts and ends listening
    mute_hotkey: str = "ctrl+alt+d"  # Rafiq hears nothing until it is pressed again; other programs still do
    see_screen: bool = True  # the agent gets a picture of the screen with a request
    learn: bool = True  # keeps lessons from its own requests in lessons.json
    input_device: int | str | None = None
    output_device: int | str | None = None
    consent: int = 0

    @classmethod
    def load(cls) -> "Config":
        try:
            raw = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return cls()
        known = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in raw.items() if k in known})

    def save(self) -> None:
        HOME.mkdir(parents=True, exist_ok=True)
        tmp = CONFIG_PATH.with_suffix(".tmp")
        tmp.write_text(json.dumps(asdict(self), ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(CONFIG_PATH)

    @property
    def consented(self) -> bool:
        return self.consent >= CONSENT_VERSION


def get_key() -> str | None:
    """The user's own Gemini key: the environment first, then Credential Manager."""
    if key := (os.environ.get("GEMINI_API_KEY") or "").strip():
        return key
    import keyring

    try:
        return keyring.get_password(APP_ID, "gemini")
    except keyring.errors.KeyringError:
        return None


def set_key(key: str) -> None:
    import keyring

    keyring.set_password(APP_ID, "gemini", key.strip())


def delete_key() -> None:
    import keyring

    try:
        keyring.delete_password(APP_ID, "gemini")
    except keyring.errors.PasswordDeleteError:
        pass
