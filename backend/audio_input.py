"""Microphone recording (sounddevice) with live audio level metering and Spanish/English speech-to-text."""

from __future__ import annotations

import threading
import time
from typing import Any, Callable

import numpy as np
import sounddevice as sd
import speech_recognition as sr


class VoiceDictationEngine:
    """Captures microphone audio into memory and transcribes speech cleanly without temp files."""

    SAMPLE_RATE = 16000
    CHANNELS = 1

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._recording = False
        self._stream: sd.InputStream | None = None
        self._chunks: list[np.ndarray] = []
        self._started_at: float = 0.0
        self._level: float = 0.0
        self._recognizer = sr.Recognizer()

    @property
    def is_recording(self) -> bool:
        with self._lock:
            return self._recording

    @property
    def current_level(self) -> float:
        return self._level

    def list_input_devices(self) -> list[dict[str, Any]]:
        """Return a clean, deduplicated list of usable Windows input microphones."""
        devices: list[dict[str, Any]] = []
        seen_names: set[str] = set()
        try:
            default_in = sd.default.device[0] if isinstance(sd.default.device, (list, tuple)) else sd.default.device
            all_devs = sd.query_devices()
            hostapis = sd.query_hostapis()

            # Prefer Windows WASAPI first, then DirectSound, then MME; skip raw WDM-KS driver paths
            api_priority = {"windows wasapi": 0, "windows directsound": 1, "mme": 2}
            candidates: list[tuple[int, int, str, str, bool]] = []

            for idx, dev in enumerate(all_devs):
                if int(dev.get("max_input_channels", 0)) <= 0:
                    continue
                name = str(dev.get("name", "")).strip()
                low = name.lower()
                if not name or "@system32" in low or "\r" in name or "\n" in name:
                    continue
                if any(
                    skip in low
                    for skip in (
                        "asignador de sonido",
                        "microsoft sound mapper",
                        "controlador primario",
                        "primary sound capture",
                        "mezcla estéreo",
                        "stereo mix",
                    )
                ):
                    continue
                api_idx = int(dev.get("hostapi", 0))
                api_name = hostapis[api_idx]["name"] if 0 <= api_idx < len(hostapis) else ""
                prio = api_priority.get(api_name.lower(), 9)
                if prio == 9:
                    continue
                candidates.append((prio, idx, name, api_name, idx == default_in))

            candidates.sort(key=lambda item: (item[0], not item[4], item[1]))
            for _prio, idx, name, api_name, is_def in candidates:
                norm = name[:26].lower()
                if norm in seen_names:
                    continue
                seen_names.add(norm)
                devices.append(
                    {
                        "index": idx,
                        "name": name,
                        "api": api_name,
                        "is_default": is_def,
                    }
                )
        except Exception:
            pass
        return devices

    def start(self, device_index: int | None = None) -> dict[str, Any]:
        """Begin non-blocking microphone capture."""
        with self._lock:
            if self._recording:
                return {"ok": True, "recording": True}
            self._chunks = []
            self._level = 0.0
            self._started_at = time.time()

            def _audio_cb(indata: np.ndarray, _frames: int, _time_info: Any, _status: Any) -> None:
                if not self._recording:
                    return
                pcm = indata.copy()
                self._chunks.append(pcm)
                # Compute smooth RMS meter normalized to 0..1
                rms = float(np.sqrt(np.mean(pcm.astype(np.float32) ** 2))) / 32768.0
                scaled = min(1.0, rms * 9.5)
                self._level = 0.55 * self._level + 0.45 * scaled

            try:
                self._recording = True
                self._stream = sd.InputStream(
                    samplerate=self.SAMPLE_RATE,
                    channels=self.CHANNELS,
                    dtype="int16",
                    blocksize=800,
                    device=device_index,
                    callback=_audio_cb,
                )
                self._stream.start()
                return {"ok": True, "recording": True}
            except Exception as exc:
                self._recording = False
                self._stream = None
                return {"ok": False, "error": f"No se pudo abrir el micrófono: {exc}"}

    def cancel(self) -> dict[str, Any]:
        """Abort recording without transcribing."""
        self._close_stream()
        with self._lock:
            self._chunks = []
            self._level = 0.0
        return {"ok": True, "recording": False}

    def _close_stream(self) -> tuple[bytes, float]:
        with self._lock:
            self._recording = False
            stream = self._stream
            self._stream = None
            duration = max(0.0, time.time() - self._started_at) if self._started_at else 0.0
            chunks = list(self._chunks)
            self._chunks = []
            self._level = 0.0

        if stream is not None:
            try:
                stream.stop()
                stream.close()
            except Exception:
                pass

        if not chunks:
            return b"", duration
        merged = np.concatenate(chunks, axis=0)
        return merged.tobytes(), duration

    def stop_and_transcribe(
        self,
        language: str = "es-CO",
        on_done: Callable[[dict[str, Any]], None] | None = None,
    ) -> dict[str, Any]:
        """Stop microphone and transcribe recorded audio (sync if no callback, or async with callback)."""
        pcm_bytes, duration = self._close_stream()
        if not pcm_bytes or duration < 0.25:
            res = {"ok": False, "error": "Audio demasiado corto. Habla un poco más cerca del micrófono."}
            if on_done:
                on_done(res)
            return res

        def _worker() -> dict[str, Any]:
            try:
                from backend.wake_assistant import _StreamingHighPassFilter, _normalize_command_pcm

                raw_arr = np.frombuffer(pcm_bytes, dtype=np.int16)
                filt_arr = _StreamingHighPassFilter(cutoff_hz=100.0, sample_rate=self.SAMPLE_RATE).process(raw_arr)
                nf = 0.005
                if filt_arr.size >= 1600:
                    n_blk = filt_arr.size // 1600
                    f_blk = filt_arr[: n_blk * 1600].reshape(n_blk, 1600).astype(np.float32) / 32768.0
                    blk_rms = np.sqrt(np.mean(f_blk * f_blk, axis=1))
                    nf = max(0.004, min(0.045, float(np.percentile(blk_rms, 15))))
                clean_pcm = _normalize_command_pcm(filt_arr.tobytes(), noise_floor=nf, frame_len=1600)
                audio = sr.AudioData(clean_pcm, self.SAMPLE_RATE, 2)
                text = self._recognizer.recognize_google(audio, language=language)
                res = {"ok": True, "text": text.strip(), "duration": round(duration, 1)}
            except sr.UnknownValueError:
                res = {"ok": False, "error": "No se entendió el audio. Intenta hablar de nuevo."}
            except sr.RequestError as exc:
                res = {"ok": False, "error": f"Sin conexión con el servicio de transcripción: {exc}"}
            except Exception as exc:
                res = {"ok": False, "error": f"Error de transcripción: {exc}"}
            if on_done:
                on_done(res)
            return res

        if on_done is not None:
            threading.Thread(target=_worker, name="VoiceTranscribeWorker", daemon=True).start()
            return {"ok": True, "transcribing": True}
        return _worker()
