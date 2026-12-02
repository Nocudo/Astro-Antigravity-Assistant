"""Windows Toast Notifications and synthesized harmonic audio chime alerts."""

from __future__ import annotations

import threading
import winsound
from pathlib import Path
from typing import Any

from winotify import Notification


class AlertNotifier:
    """Delivers Windows 10/11 toast notifications and non-blocking WAV chime alerts."""

    def __init__(self, asset_paths: dict[str, Path]) -> None:
        self._assets = asset_paths
        self._lock = threading.Lock()

    def play_sound(self, kind: str = "completed") -> None:
        """Play synthesized chime asynchronously via winsound."""
        wav_map = {
            "completed": "complete_wav",
            "attention": "attention_wav",
            "wake": "wake_wav",
            "sent": "sent_wav",
            "cancel": "cancel_wav",
        }
        wav = self._assets.get(wav_map.get(kind, "complete_wav"))
        if wav and wav.exists():
            try:
                winsound.PlaySound(str(wav), winsound.SND_FILENAME | winsound.SND_ASYNC)
                return
            except Exception:
                pass
        try:
            winsound.MessageBeep(winsound.MB_ICONASTERISK)
        except Exception:
            pass

    def show_toast(
        self,
        title: str,
        message: str,
        kind: str = "completed",
        project_name: str = "",
        plan_path: str = "",
    ) -> None:
        """Display a native Windows 11 Toast notification in a daemon thread."""

        def _send() -> None:
            with self._lock:
                try:
                    icon_png = self._assets.get("icon_png")
                    icon_str = str(icon_png) if (icon_png and icon_png.exists()) else ""
                    prefix = "Requiere atención" if kind == "attention" else "Tarea terminada"
                    toast_title = f"{prefix} — {project_name}" if project_name else prefix
                    body = f"{title}\n{message}" if message else title

                    toast = Notification(
                        app_id="Antigravity Assistant",
                        title=toast_title[:120],
                        msg=body[:240],
                        icon=icon_str,
                        duration="short",
                    )
                    if plan_path and Path(plan_path).exists():
                        toast.add_actions(label="Abrir Plan", launch=str(plan_path))
                    toast.show()
                except Exception:
                    pass

        threading.Thread(target=_send, name="ToastWorker", daemon=True).start()

    def notify_event(
        self,
        event: dict[str, Any],
        sound_enabled: bool = True,
        toast_enabled: bool = True,
    ) -> None:
        kind = str(event.get("kind") or "completed")
        if sound_enabled:
            self.play_sound(kind)
        if toast_enabled:
            self.show_toast(
                title=str(event.get("title") or "Conversación"),
                message=str(event.get("summary") or "Finalizó la ejecución"),
                kind=kind,
                project_name=str(event.get("project_name") or ""),
                plan_path=str(event.get("plan_path") or ""),
            )
