"""Microphone recording (sounddevice) with live audio level metering and Spanish/English speech-to-text."""

from __future__ import annotations

import threading
import time
from typing import Any, Callable, Sequence

import numpy as np
import sounddevice as sd
import speech_recognition as sr

_SKIP_INPUT_SUBSTRINGS = (
    "asignador de sonido",
    "microsoft sound mapper",
    "controlador primario",
    "primary sound capture",
    "mezcla estéreo",
    "stereo mix",
)
_INSTRUMENT_INPUT_HINTS = ("bomge",)
_VOICE_API_PRIORITY = {
    "mme": 0,
    "windows directsound": 1,
    "windows wasapi": 2,
}


def _is_instrument_input(name: str) -> bool:
    low = (name or "").strip().lower()
    return any(hint in low for hint in _INSTRUMENT_INPUT_HINTS)


def _can_open_input(device_index: int, sample_rate: int = 16000, channels: int = 1) -> bool:
    try:
        sd.check_input_settings(
            device=device_index,
            samplerate=sample_rate,
            channels=channels,
            dtype="int16",
        )
        return True
    except Exception:
        return False


def select_voice_input_devices(
    all_devs: Sequence[dict[str, Any]],
    hostapis: Sequence[dict[str, Any]],
    default_in: int | None,
    can_open_fn: Callable[[int], bool] | None = None,
) -> list[dict[str, Any]]:
    """Return deduplicated 16 kHz-compatible Windows voice microphones (MME/DirectSound preferred)."""
    candidates: list[tuple[int, bool, int, str, str]] = []
    for idx, dev in enumerate(all_devs):
        if int(dev.get("max_input_channels", 0)) <= 0:
            continue
        name = str(dev.get("name", "")).strip()
        low = name.lower()
        if not name or "@system32" in low or "\r" in name or "\n" in name:
            continue
        if any(skip in low for skip in _SKIP_INPUT_SUBSTRINGS):
            continue
        api_idx = int(dev.get("hostapi", 0))
        api_name = str(hostapis[api_idx].get("name", "")) if 0 <= api_idx < len(hostapis) else ""
        prio = _VOICE_API_PRIORITY.get(api_name.lower(), 9)
        if prio == 9:
            continue
        if can_open_fn is not None and not can_open_fn(idx):
            continue
        candidates.append((prio, idx != default_in, idx, name, api_name))

    candidates.sort(key=lambda item: (item[0], item[1], item[2]))
    devices: list[dict[str, Any]] = []
    seen_names: set[str] = set()
    for _prio, not_def, idx, name, api_name in candidates:
        norm = name[:26].lower()
        if norm in seen_names:
            continue
        seen_names.add(norm)
        devices.append(
            {
                "index": idx,
                "name": name,
                "api": api_name,
                "is_default": not not_def,
            }
        )
    return devices


def resolve_preferred_voice_device(
    all_devs: Sequence[dict[str, Any]],
    hostapis: Sequence[dict[str, Any]],
    default_in: int | None,
    explicit_device: int | None = None,
    can_open_fn: Callable[[int], bool] | None = None,
) -> int | None:
    """Honor explicit mic selection; otherwise avoid silent guitar interfaces when a voice mic exists."""
    if explicit_device is not None:
        return explicit_device
    default_name = ""
    if isinstance(default_in, int) and 0 <= default_in < len(all_devs):
        default_name = str(all_devs[default_in].get("name", ""))
    if not _is_instrument_input(default_name):
        return None
    listed = select_voice_input_devices(all_devs, hostapis, default_in, can_open_fn=can_open_fn)
    voice_mics = [d for d in listed if not _is_instrument_input(str(d.get("name", "")))]
    if not voice_mics:
        return None
    voice_mics.sort(key=lambda d: (0 if "realtek" in str(d.get("name", "")).lower() else 1, int(d["index"])))
    return int(voice_mics[0]["index"])


def _default_input_index() -> int | None:
    """Safely extract PortAudio's default input device index from sounddevice._InputOutputPair or int."""
    raw = sd.default.device
    try:
        val = raw if isinstance(raw, (int, float)) else raw[0]
        idx = int(val)
        return idx if idx >= 0 else None
    except Exception:
        return None


def resolve_voice_input_device(
    explicit_device: int | None = None,
    sample_rate: int = 16000,
    channels: int = 1,
) -> int | None:
    """Resolve the active voice input device index, protecting against silent guitar-interface hijacks."""
    if explicit_device is not None:
        return explicit_device
    try:
        default_in = _default_input_index()
        all_devs = sd.query_devices()
        hostapis = sd.query_hostapis()
        return resolve_preferred_voice_device(
            all_devs,
            hostapis,
            default_in=default_in,
            explicit_device=None,
            can_open_fn=lambda idx: _can_open_input(idx, sample_rate=sample_rate, channels=channels),
        )
    except Exception:
        return explicit_device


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
        """Return a clean, deduplicated list of usable 16 kHz Windows input microphones."""
        try:
            default_in = _default_input_index()
            return select_voice_input_devices(
                sd.query_devices(),
                sd.query_hostapis(),
                default_in=default_in,
                can_open_fn=lambda idx: _can_open_input(
                    idx,
                    sample_rate=self.SAMPLE_RATE,
                    channels=self.CHANNELS,
                ),
            )
        except Exception:
            return []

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
                target_dev = resolve_voice_input_device(
                    device_index,
                    sample_rate=self.SAMPLE_RATE,
                    channels=self.CHANNELS,
                )
                self._recording = True
                self._stream = sd.InputStream(
                    samplerate=self.SAMPLE_RATE,
                    channels=self.CHANNELS,
                    dtype="int16",
                    blocksize=800,
                    device=target_dev,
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
