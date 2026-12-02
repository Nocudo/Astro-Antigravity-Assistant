"""Native Windows Spanish TTS via SAPI.SpVoice on a serialized COM worker thread."""

from __future__ import annotations

import queue
import threading
from typing import Callable


class SpeechSynthesizer:
    """Speaks concise Spanish status updates asynchronously without touching the WebView2 UI thread."""

    def __init__(self) -> None:
        self._queue: queue.Queue[
            tuple[str, Callable[[], None] | None, Callable[[], None] | None] | None
        ] = queue.Queue(maxsize=8)
        self._speaking = False
        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._worker = threading.Thread(target=self._loop, name="AstroTTS", daemon=True)
        self._worker.start()

    @property
    def is_speaking(self) -> bool:
        with self._lock:
            return self._speaking

    def speak(
        self,
        text: str,
        on_start: Callable[[], None] | None = None,
        on_end: Callable[[], None] | None = None,
    ) -> None:
        clean = (text or "").strip()
        if not clean or self._stop_event.is_set():
            return
        try:
            self._queue.put_nowait((clean, on_start, on_end))
        except queue.Full:
            pass

    def stop(self) -> None:
        self._stop_event.set()
        try:
            self._queue.put_nowait(None)
        except queue.Full:
            pass

    def _select_spanish_voice(self, sp_voice: object) -> None:
        try:
            voices = sp_voice.GetVoices()  # type: ignore[attr-defined]
            best_voice = None
            for idx in range(voices.Count):
                v = voices.Item(idx)
                desc = str(v.GetDescription() or "").lower()
                if "sabina" in desc or "spanish" in desc or "español" in desc or "es-" in desc:
                    best_voice = v
                    if "sabina" in desc:
                        break
            if best_voice is not None:
                sp_voice.Voice = best_voice  # type: ignore[attr-defined]
        except Exception:
            pass

    def _loop(self) -> None:
        import pythoncom
        import win32com.client

        while not self._stop_event.is_set():
            try:
                item = self._queue.get(timeout=0.5)
            except queue.Empty:
                continue
            if item is None:
                break

            text, on_start, on_end = item
            with self._lock:
                self._speaking = True
            if on_start:
                try:
                    on_start()
                except Exception:
                    pass

            com_init = False
            try:
                pythoncom.CoInitialize()
                com_init = True
                voice = win32com.client.Dispatch("SAPI.SpVoice")
                self._select_spanish_voice(voice)
                voice.Rate = 1
                voice.Volume = 92
                voice.Speak(text)
            except Exception:
                pass
            finally:
                if com_init:
                    try:
                        pythoncom.CoUninitialize()
                    except Exception:
                        pass
                with self._lock:
                    self._speaking = False
                if on_end:
                    try:
                        on_end()
                    except Exception:
                        pass
