"""Persistent configuration store for Antigravity Desktop Assistant."""

from __future__ import annotations

import json
import os
import secrets
from pathlib import Path
from typing import Any

APP_NAME = "AntigravityAssistant"
APP_DISPLAY_NAME = "Antigravity Assistant"

DEFAULT_CONFIG: dict[str, Any] = {
    "always_on_top": True,
    "auto_collapse_on_blur": True,
    "orb_mode": False,
    "sound_enabled": True,
    "toast_enabled": True,
    "notify_on_attention": True,
    "auto_send_prompt": True,
    "auto_send_after_voice": False,
    "wake_word_enabled": True,
    "wake_word": "astro",
    "tts_enabled": True,
    "wake_auto_send": True,
    "wake_new_conversation": True,
    "wake_require_prefix": False,
    "mesh_api_enabled": True,
    "mesh_api_port": 5765,
    "mesh_api_token": "",
    "include_cli_conversations": False,
    "voice_language": "es-CO",
    "audio_device_index": None,
    "window_x": None,
    "window_y": None,
    "window_width": 348,
    "window_height": 490,
    "orb_x": None,
    "orb_y": None,
    "opacity": 0.98,
    "poll_interval_ms": 700,
    "filter_mode": "recent",  # "active" | "recent" | "all"
    "selected_project_id": "all",
    "hotkey": "Ctrl+Alt+A",
}


def get_config_dir() -> Path:
    base = os.environ.get("LOCALAPPDATA") or str(Path.home())
    cfg_dir = Path(base) / APP_NAME
    cfg_dir.mkdir(parents=True, exist_ok=True)
    return cfg_dir


def get_config_path() -> Path:
    return get_config_dir() / "config.json"


class ConfigManager:
    """Loads and persists user preferences in %LOCALAPPDATA%\\AntigravityAssistant\\config.json."""

    def __init__(self) -> None:
        self._path = get_config_path()
        self._data: dict[str, Any] = dict(DEFAULT_CONFIG)
        self.load()

    def load(self) -> dict[str, Any]:
        needs_save = False
        if self._path.exists():
            try:
                raw = json.loads(self._path.read_text(encoding="utf-8-sig"))
                if isinstance(raw, dict):
                    merged = dict(DEFAULT_CONFIG)
                    merged.update(raw)
                    self._data = merged
            except Exception:
                self._data = dict(DEFAULT_CONFIG)
                needs_save = True
        else:
            needs_save = True

        if not str(self._data.get("mesh_api_token") or "").strip():
            self._data["mesh_api_token"] = secrets.token_hex(16)
            needs_save = True

        if needs_save:
            self.save()
        return dict(self._data)

    def save(self) -> None:
        try:
            tmp = self._path.with_suffix(".tmp")
            tmp.write_text(
                json.dumps(self._data, indent=2, ensure_ascii=False),
                encoding="utf-8",
            )
            os.replace(tmp, self._path)
        except Exception:
            pass

    def get(self, key: str, default: Any = None) -> Any:
        return self._data.get(key, default)

    def set(self, key: str, value: Any) -> dict[str, Any]:
        self._data[key] = value
        self.save()
        return dict(self._data)

    def update(self, patch: dict[str, Any]) -> dict[str, Any]:
        for key, value in patch.items():
            if key in DEFAULT_CONFIG:
                self._data[key] = value
        self.save()
        return dict(self._data)

    def all(self) -> dict[str, Any]:
        return dict(self._data)
