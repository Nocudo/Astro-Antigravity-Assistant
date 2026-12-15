"""Offline always-on wake-word ('Astro') + adaptive VAD hands-free command engine."""

from __future__ import annotations

import json
import logging
import math
import os
import queue
import shutil
import threading
import time
import urllib.request
import zipfile
from pathlib import Path
from typing import Any, Callable

import numpy as np
import sounddevice as sd
import speech_recognition as sr
import vosk

from backend.audio_input import resolve_voice_input_device
from backend.config import get_config_dir

LOG = logging.getLogger("antigravity_assistant.wake")

VOSK_MODEL_NAME = "vosk-model-small-es-0.42"
VOSK_MODEL_URL = "https://alphacephei.com/vosk/models/vosk-model-small-es-0.42.zip"

WAKE_PREFIXES = ("oye", "hey", "hola", "ok", "okay")
WAKE_DECOY_WORDS = (
    "rastro",
    "maestro",
    "castro",
    "patrón",
    "patron",
    "barato",
    "pasto",
    "gasto",
    "basto",
    "nuestro",
    "vuestro",
    "cuatro",
    "otro",
    "otra",
    "otros",
    "centro",
    "dentro",
    "contra",
    "extra",
    "entre",
    "esto",
    "esta",
    "este",
    "estos",
    "hasta",
    "hazlo",
    "atrás",
    "atras",
    "adentro",
    "efe",
    "trono",
    "desastre",
    "catastro",
    "arrastro",
    "gastro",
    "astronauta",
    "astrología",
    "hacia",
    "así",
    "aquí",
    "paso",
    "caso",
    "brazo",
    "plazo",
    "plato",
    "rato",
    "gato",
    "pato",
    "trato",
    "cuarto",
    "parte",
    "arte",
    "tarde",
    "auto",
    "alto",
    "salto",
    "más",
    "mas",
    "pero",
    "como",
    "para",
    "todo",
    "nada",
    "algo",
    "ahora",
    "bueno",
    "mira",
    "escucha",
    "música",
    "hola",
    "oye",
    "hey",
    "ok",
    "que",
    "con",
    "por",
    "los",
    "las",
    "una",
    "uno",
    "del",
    "sin",
    "son",
    "hay",
    "el",
    "la",
    "me",
    "oyes",
    "hoy",
    "sí",
    "bien",
)


_WAKE_HOMOPHONES = frozenset({"atroz", "atrás", "atras", "hazlo"})
_WAKE_DISTANT_HOMOPHONES = frozenset({"hasta", "alto"})
_WAKE_DISTORTED_PREFIXES = frozenset({"oye", "hola", "hey", "ok", "okay", "hoy", "ya", "allá", "alla", "me", "oyes", "al"})
_WAKE_PREFIX_DISTORTIONS = frozenset({"adentro", "dentro", "atroz", "atrás", "atras", "hazlo", "hasta", "pero", "estas", "tres", "trono", "trop", "tropa"})
_RESCUE_PREFIX_ONLY = frozenset({"hola", "oye", "hey", "ok", "okay", "me", "oyes", "hoy", "eh", "ah"})


class _StreamingHighPassFilter:
    """Cascaded 2-stage 1-pole high-pass filter (~100 Hz) removing 60 Hz hum without block artifacts."""

    def __init__(self, cutoff_hz: float = 100.0, sample_rate: int = 16000) -> None:
        rc = 1.0 / (2.0 * math.pi * max(10.0, float(cutoff_hz)))
        dt = 1.0 / float(max(1, sample_rate))
        self._alpha = rc / (rc + dt)
        self._s1 = (0.0, 0.0)
        self._s2 = (0.0, 0.0)

    def reset(self) -> None:
        self._s1 = (0.0, 0.0)
        self._s2 = (0.0, 0.0)

    @staticmethod
    def _run_pole(
        vals: list[float],
        alpha: float,
        state: tuple[float, float],
    ) -> tuple[list[float], tuple[float, float]]:
        px, py = state
        out: list[float] = []
        append = out.append
        for v in vals:
            py = alpha * (py + v - px)
            px = v
            append(py)
        return out, (px, py)

    def process(self, samples: np.ndarray) -> np.ndarray:
        if samples.size == 0:
            return samples
        flat = samples.reshape(-1).astype(np.float32)
        v1, self._s1 = self._run_pole(flat.tolist(), self._alpha, self._s1)
        v2, self._s2 = self._run_pole(v1, self._alpha, self._s2)
        clipped = np.clip(np.asarray(v2, dtype=np.float32), -32768.0, 32767.0).astype(np.int16)
        return clipped.reshape(samples.shape)


def _apply_gain_int16(samples: np.ndarray, gain: float) -> np.ndarray:
    """Scale int16 samples with soft-knee limiting above 0.78 FS to avoid harsh clipping."""
    if abs(gain - 1.0) < 0.05 or samples.size == 0:
        return samples
    scaled = (samples.astype(np.float32) / 32768.0) * float(gain)
    over = np.abs(scaled) > 0.78
    if np.any(over):
        sign = np.sign(scaled[over])
        excess = np.abs(scaled[over]) - 0.78
        scaled[over] = sign * (0.78 + 0.18 * np.tanh(excess / 0.18))
    return np.clip(scaled * 32768.0, -32768.0, 32767.0).astype(np.int16)


def _active_speech_ref_rms(
    samples: np.ndarray,
    noise_floor: float,
    frame_len: int = 1600,
    min_floor: float = 0.008,
    nf_mult: float = 1.8,
    pct: float = 75.0,
) -> tuple[float, float]:
    """Return (active_percentile_rms, max_abs) for normalized float32 samples."""
    f = samples.astype(np.float32) / 32768.0
    max_abs = float(np.max(np.abs(f))) if f.size else 0.0
    if f.size <= frame_len:
        frame_rms = np.array([float(np.sqrt(np.mean(f * f)))], dtype=np.float32)
    else:
        n_full = f.size // frame_len
        blocks = f[: n_full * frame_len].reshape(n_full, frame_len)
        rms_list = np.sqrt(np.mean(blocks * blocks, axis=1))
        rem = f[n_full * frame_len :]
        if rem.size >= 160:
            rem_rms = np.array([float(np.sqrt(np.mean(rem * rem)))], dtype=np.float32)
            frame_rms = np.concatenate([rms_list, rem_rms])
        else:
            frame_rms = rms_list

    gate = max(min_floor, float(noise_floor) * nf_mult)
    active = frame_rms[frame_rms >= gate]
    if active.size == 0:
        return 0.0, max_abs
    return float(np.percentile(active, pct)), max_abs


def _stage1_stream_gain(noise_floor: float, current_gain: float) -> float:
    """Smooth quiet-room digital preamp for Stage-1 wake recognition (backs off in noise)."""
    target = min(2.4, max(1.0, 0.011 / max(float(noise_floor), 0.0040)))
    return 0.90 * float(current_gain) + 0.10 * target


def _normalize_wake_samples(samples: np.ndarray, peak_rms: float, noise_floor: float) -> np.ndarray:
    """Normalize both overdriven (>0.18) and quiet far-field speech (>=0.0085) toward ~0.13 RMS."""
    if samples.size == 0 or peak_rms <= 0.0:
        return samples
    gate = max(0.0085, float(noise_floor) * 1.8)
    if peak_rms < gate:
        return samples
    ref_rms, max_abs = _active_speech_ref_rms(
        samples,
        noise_floor=noise_floor,
        min_floor=0.0085,
        nf_mult=1.8,
        pct=75.0,
    )
    if ref_rms <= 0.0:
        ref_rms = float(peak_rms)
    gain = 1.0
    if ref_rms > 0.18:
        gain = 0.12 / ref_rms
    elif ref_rms < 0.105 and ref_rms >= gate:
        safe_cap = (0.90 / max_abs) if max_abs > 1e-4 else 8.0
        gain = min(8.0, safe_cap, 0.13 / ref_rms)
    return _apply_gain_int16(samples, gain)


def _chunk_rms(samples: np.ndarray) -> float:
    if samples.size == 0:
        return 0.0
    f = samples.astype(np.float32) / 32768.0
    return float(np.sqrt(np.mean(f * f)))


def _peak_frame_rms_arr(samples: np.ndarray, frame_len: int = 1600) -> float:
    if samples.size == 0:
        return 0.0
    f = samples.astype(np.float32) / 32768.0
    if f.size <= frame_len:
        return float(np.sqrt(np.mean(f * f)))
    n_frames = f.size // frame_len
    blocks = f[: n_frames * frame_len].reshape(n_frames, frame_len)
    return float(np.max(np.sqrt(np.mean(blocks * blocks, axis=1))))


def _speech_band_ratio_arr(samples: np.ndarray, sample_rate: int = 16000) -> float:
    """Measure share of acoustic energy in the human speech band (120-3800 Hz)."""
    if samples.size < 320:
        return 0.0
    f = samples.astype(np.float32) / 32768.0
    f = f - float(np.mean(f))
    energy = float(np.sum(f * f))
    if energy <= 1e-9:
        return 0.0
    spec = np.abs(np.fft.rfft(f)) ** 2
    freqs = np.fft.rfftfreq(f.size, d=1.0 / float(sample_rate))
    total = float(np.sum(spec))
    if total <= 1e-12:
        return 0.0
    band_mask = (freqs >= 120.0) & (freqs <= 3800.0)
    return float(np.sum(spec[band_mask])) / total


def _compute_cmd_thresholds(
    wake_voice_rms: float,
    bg_median: float,
    noise_floor: float,
) -> tuple[float, float]:
    """Compute adaptive (start, keep) RMS thresholds with hysteresis for quiet far-field and noisy rooms."""
    nf = max(0.0020, float(noise_floor))
    bg = max(nf, float(bg_median))
    wv = max(0.0, float(wake_voice_rms))
    start_upper = max(0.048, wv * 0.42)
    start_adaptive = max(bg * 1.35 + 0.0030, nf * 1.50 + 0.0030)
    start_thresh = max(0.0085, min(start_upper, start_adaptive))

    keep_adaptive = max(bg * 1.15 + 0.0020, nf * 1.25 + 0.0020)
    keep_thresh = max(0.0068, min(start_thresh * 0.85, keep_adaptive))
    keep_thresh = min(start_thresh, max(keep_thresh, bg * 1.10 + 0.0018))

    if 0.0 < wv <= 0.018 and bg <= 0.0065:
        quiet_start = max(0.0048, bg * 1.35 + 0.0016, min(start_thresh, wv * 0.42))
        start_thresh = min(start_thresh, quiet_start)
        keep_thresh = max(0.0040, min(keep_thresh, start_thresh * 0.82))
        keep_thresh = min(start_thresh, max(keep_thresh, bg * 1.10 + 0.0012))
    return start_thresh, keep_thresh


def _extract_post_wake_samples(
    samples: np.ndarray,
    words: list[dict[str, Any]],
    wake_end_sec: float,
    wake_word: str = "astro",
    min_speech_rms: float = 0.006,
    sample_rate: int = 16000,
) -> np.ndarray | None:
    """Extract continuous post-wake command audio already captured in wake_ring after the wake word."""
    if wake_end_sec <= 0.0 or samples.size == 0:
        return None
    start_idx = int(round((float(wake_end_sec) + 0.06) * sample_rate))
    if start_idx >= samples.size:
        return None
    tail = samples.reshape(-1)[start_idx:]
    if tail.size < int(0.10 * sample_rate):
        return None

    accepted_wake = {wake_word, f"{wake_word}s"}
    has_post_words = any(
        float(w.get("start") or 0.0) >= (wake_end_sec - 0.02)
        and str(w.get("word") or "").strip().lower() not in accepted_wake
        for w in words
    )
    tail_peak = _peak_frame_rms_arr(tail, 1600)
    if has_post_words and tail_peak >= min_speech_rms * 0.75:
        return tail.astype(np.int16, copy=True)
    if tail.size >= int(0.15 * sample_rate) and tail_peak >= min_speech_rms:
        if _speech_band_ratio_arr(tail, sample_rate) >= 0.38:
            return tail.astype(np.int16, copy=True)
    return None


def _collect_pre_chime_speech(
    audio_queue: queue.Queue[np.ndarray],
    hpf: _StreamingHighPassFilter,
    speech_thresh: float,
    force_keep: bool = False,
    pre_roll_max: int = 2,
) -> list[np.ndarray]:
    """Drain audio queued during Stage-2 verification while keeping any active speech frames."""
    collected: list[np.ndarray] = []
    pre_roll: list[np.ndarray] = []
    started = bool(force_keep)
    while not audio_queue.empty():
        try:
            raw = audio_queue.get_nowait()
        except queue.Empty:
            break
        chunk = hpf.process(raw).reshape(-1)
        if started:
            collected.append(chunk)
            continue
        pre_roll.append(chunk)
        if len(pre_roll) > max(0, pre_roll_max):
            pre_roll.pop(0)
        if _chunk_rms(chunk) >= speech_thresh:
            collected.extend(pre_roll)
            pre_roll.clear()
            started = True
    return collected


def _passes_quiet_speech_prefilter(
    samples: np.ndarray,
    noise_floor: float,
    sample_rate: int = 16000,
) -> bool:
    """Fast local acoustic check: reject silence/hum while allowing soft speech above room noise."""
    if samples.size < int(0.30 * sample_rate):
        return False
    if _peak_frame_rms_arr(samples, 1600) < max(0.0040, float(noise_floor) * 1.50):
        return False
    return _speech_band_ratio_arr(samples, sample_rate) >= 0.42


def _should_rescue_quiet_command(
    samples: np.ndarray,
    noise_floor: float,
    decoded_words: list[dict[str, Any]] | None = None,
    sample_rate: int = 16000,
) -> bool:
    """Return True when a sub-threshold buffer contains soft far-field speech above room noise."""
    if not _passes_quiet_speech_prefilter(samples, noise_floor=noise_floor, sample_rate=sample_rate):
        return False
    return bool(decoded_words) or _peak_frame_rms_arr(samples, 1600) >= max(0.0075, float(noise_floor) * 2.2)


def _normalize_command_pcm(
    pcm_bytes: bytes,
    noise_floor: float,
    frame_len: int = 1600,
) -> bytes:
    """Peak-safe gain normalization so quiet far-field speech and trailing words reach ~0.14 RMS for STT."""
    if not pcm_bytes:
        return pcm_bytes
    samples = np.frombuffer(pcm_bytes, dtype=np.int16)
    if samples.size == 0:
        return pcm_bytes

    dyn_floor = max(0.0045, min(0.0075, float(noise_floor) * 1.75))
    ref_rms, max_abs = _active_speech_ref_rms(
        samples,
        noise_floor=noise_floor,
        frame_len=frame_len,
        min_floor=dyn_floor,
        nf_mult=1.75,
        pct=60.0,
    )
    if ref_rms <= 0.0:
        return pcm_bytes

    gain = 1.0
    if ref_rms > 0.18:
        gain = 0.12 / ref_rms
    elif ref_rms < 0.105:
        safe_cap = (0.90 / max_abs) if max_abs > 1e-4 else 8.0
        gain = min(8.0, safe_cap, 0.14 / ref_rms)

    return _apply_gain_int16(samples, gain).tobytes()


def get_vosk_model_dir() -> Path:
    return get_config_dir() / "models" / VOSK_MODEL_NAME


def is_vosk_model_ready(model_dir: Path | None = None) -> bool:
    target = model_dir or get_vosk_model_dir()
    return target.is_dir() and (target / "conf").exists() and (target / "am").exists()


def ensure_vosk_model(
    on_status: Callable[[str], None] | None = None,
) -> Path:
    """Ensure the compact offline Spanish Vosk model exists locally; download atomically if absent."""
    target_dir = get_vosk_model_dir()
    if is_vosk_model_ready(target_dir):
        return target_dir

    models_root = target_dir.parent
    models_root.mkdir(parents=True, exist_ok=True)
    zip_part = models_root / f"{VOSK_MODEL_NAME}.zip.part"
    extract_tmp = models_root / f".tmp_{VOSK_MODEL_NAME}"

    if on_status:
        on_status("Descargando modelo de voz offline (~40 MB)...")

    req = urllib.request.Request(
        VOSK_MODEL_URL,
        headers={"User-Agent": "AntigravityAssistant/1.0"},
    )
    with urllib.request.urlopen(req, timeout=45) as resp, zip_part.open("wb") as out_f:
        shutil.copyfileobj(resp, out_f, length=65536)

    if extract_tmp.exists():
        shutil.rmtree(extract_tmp, ignore_errors=True)
    extract_tmp.mkdir(parents=True, exist_ok=True)

    with zipfile.ZipFile(zip_part, "r") as zf:
        zf.extractall(extract_tmp)

    extracted_subdir = extract_tmp / VOSK_MODEL_NAME
    if not extracted_subdir.exists():
        # Handle archive root variations cleanly
        subdirs = [d for d in extract_tmp.iterdir() if d.is_dir()]
        if not subdirs:
            raise RuntimeError("El archivo descargado de Vosk no contiene un modelo válido.")
        extracted_subdir = subdirs[0]

    if target_dir.exists():
        shutil.rmtree(target_dir, ignore_errors=True)
    os.replace(extracted_subdir, target_dir)

    shutil.rmtree(extract_tmp, ignore_errors=True)
    try:
        zip_part.unlink()
    except OSError:
        pass

    return target_dir


class WakeWordAssistant:
    """Listens passively for 'Astro' offline via Vosk, then captures the full command with pre-roll + VAD."""

    SAMPLE_RATE = 16000
    CHANNELS = 1
    BLOCKSIZE = 1600  # 100ms frames at 16 kHz
    STALL_TIMEOUT_SEC = 2.5
    CMD_START_TIMEOUT_SEC = 4.5
    CMD_SILENCE_TIMEOUT_SEC = 1.85
    CMD_MAX_DURATION_SEC = 20.0
    RECENT_RMS_CHUNKS = 16
    WAKE_RING_CHUNKS = 30

    def __init__(
        self,
        on_command_text: Callable[[str], None],
        on_play_sound: Callable[[str], None] | None = None,
        wake_word: str = "astro",
        language: str = "es-CO",
        device_index: int | None = None,
        require_prefix: bool = False,
    ) -> None:
        self._on_command_text = on_command_text
        self._on_play_sound = on_play_sound
        self._wake_word = (wake_word or "astro").strip().lower()
        self._language = language or "es-CO"
        self._device_index = device_index
        self._require_prefix = bool(require_prefix)
        self._rebuild_grammar = False

        self._lock = threading.Lock()
        self._enabled = False
        self._paused = False
        self._stop_event = threading.Event()
        self._audio_queue: queue.Queue[np.ndarray] = queue.Queue(maxsize=80)
        self._stream: sd.InputStream | None = None
        self._worker_thread: threading.Thread | None = None
        self._model: vosk.Model | None = None
        self._recognizer = sr.Recognizer()

        self._state = "disabled"  # disabled | loading_model | ready | listening | processing | error
        self._level: float = 0.0
        self._message: str = ""
        self._message_until: float = 0.0
        self._last_heard: str = ""
        self._mute_until: float = 0.0
        self._last_wake_ts: float = 0.0

    @property
    def is_actively_listening(self) -> bool:
        with self._lock:
            return self._state in ("listening", "processing")

    def set_language(self, language: str) -> None:
        with self._lock:
            self._language = language or "es-CO"

    def set_require_prefix(self, enabled: bool) -> None:
        with self._lock:
            val = bool(enabled)
            if self._require_prefix != val:
                self._require_prefix = val
                self._rebuild_grammar = True

    def set_device_index(self, device_index: int | None) -> None:
        changed = False
        with self._lock:
            if self._device_index != device_index:
                self._device_index = device_index
                changed = True
        if changed and self._enabled and not self._paused:
            self.restart(device_index)

    def mute_for(self, seconds: float) -> None:
        with self._lock:
            self._mute_until = max(self._mute_until, time.time() + max(0.0, float(seconds)))

    def set_mute_for(self, seconds: float) -> None:
        """Set exact remaining mute horizon (used when TTS finishes early before safety timeout)."""
        with self._lock:
            self._mute_until = time.time() + max(0.0, float(seconds))

    def set_transient_message(self, msg: str, duration: float = 3.5) -> None:
        with self._lock:
            self._message = msg
            self._message_until = time.time() + duration

    def get_status(self) -> dict[str, Any]:
        with self._lock:
            now = time.time()
            msg = self._message if now < self._message_until else ""
            return {
                "state": self._state,
                "level": round(float(self._level), 3),
                "message": msg,
                "last_heard": self._last_heard,
                "wake_word": self._wake_word.capitalize(),
                "model_ready": is_vosk_model_ready(),
            }

    def start(self) -> None:
        with self._lock:
            if self._enabled:
                return
            self._enabled = True
            self._paused = False
            self._stop_event.clear()
            if self._worker_thread is None or not self._worker_thread.is_alive():
                self._worker_thread = threading.Thread(
                    target=self._run_loop,
                    name="AstroWakeEngine",
                    daemon=True,
                )
                self._worker_thread.start()

    def stop(self) -> None:
        with self._lock:
            self._enabled = False
            self._paused = False
            self._stop_event.set()
            self._state = "disabled"
            self._level = 0.0
        self._close_stream()
        # Drain queue so worker exits promptly
        self._drain_audio_queue()

    def pause(self) -> None:
        """Close the passive InputStream temporarily so manual mic recording gets exclusive access."""
        with self._lock:
            self._paused = True
            if self._enabled:
                self._state = "disabled"
            self._level = 0.0
        self._close_stream()

    def resume(self) -> None:
        """Reopen passive wake-word listening after manual mic recording finishes."""
        with self._lock:
            self._paused = False
            if self._enabled:
                self._mute_until = max(self._mute_until, time.time() + 0.5)

    def restart(self, device_index: int | None = None) -> None:
        with self._lock:
            self._device_index = device_index
        self._close_stream()

    def _open_stream(self) -> bool:
        with self._lock:
            dev = self._device_index

        def _cb(indata: np.ndarray, _frames: int, _time_info: Any, _status: Any) -> None:
            if self._stop_event.is_set() or self._paused or not self._enabled:
                return
            try:
                self._audio_queue.put_nowait(indata.copy())
            except queue.Full:
                try:
                    self._audio_queue.get_nowait()
                    self._audio_queue.put_nowait(indata.copy())
                except queue.Empty:
                    pass

        try:
            target_dev = resolve_voice_input_device(
                dev,
                sample_rate=self.SAMPLE_RATE,
                channels=self.CHANNELS,
            )
            stream = sd.InputStream(
                samplerate=self.SAMPLE_RATE,
                channels=self.CHANNELS,
                dtype="int16",
                blocksize=self.BLOCKSIZE,
                device=target_dev,
                callback=_cb,
            )
            stream.start()
            try:
                resolved_idx = target_dev if target_dev is not None else sd.default.device[0]
                dev_info = sd.query_devices(resolved_idx)
                dev_name = dev_info.get("name", "?") if isinstance(dev_info, dict) else "?"
            except Exception:
                dev_name = "?"
            LOG.info("Wake audio stream opened on device=%r (resolved=%r, %s)", dev, target_dev, dev_name)
            with self._lock:
                self._stream = stream
            return True
        except Exception as exc:
            LOG.warning("Wake audio stream open failed on device=%r: %s", dev, exc)
            with self._lock:
                self._state = "error"
                self._message = f"Micrófono ocupado o no disponible: {exc}"
                self._message_until = time.time() + 5.0
            return False

    def _drain_audio_queue(self) -> None:
        while not self._audio_queue.empty():
            try:
                self._audio_queue.get_nowait()
            except queue.Empty:
                break

    def _recover_stalled_stream(self) -> None:
        """Close a stalled PortAudio stream and drain stale frames so the loop reopens cleanly."""
        LOG.warning(
            "Wake audio stream stalled (no frames for %.1fs); reopening stream",
            self.STALL_TIMEOUT_SEC,
        )
        self.set_transient_message("Reconectando micrófono...", 3.0)
        self._close_stream()
        self._drain_audio_queue()

    def _close_stream(self) -> None:
        with self._lock:
            stream = self._stream
            self._stream = None
        if stream is not None:
            try:
                stream.stop()
                stream.close()
            except Exception:
                pass

    def _build_wake_recognizer(self) -> vosk.KaldiRecognizer:
        assert self._model is not None
        ww = self._wake_word
        with self._lock:
            req_prefix = self._require_prefix

        phrases: list[str] = [f"oye {ww}", f"hey {ww}", f"hola {ww}", f"ok {ww}"]
        find_word = getattr(self._model, "FindWord", None) or getattr(self._model, "vosk_model_find_word", None)
        if not req_prefix:
            phrases.insert(0, ww)
            try:
                if find_word is None or (find_word("me") >= 0 and find_word("oyes") >= 0):
                    phrases.append(f"me oyes {ww}")
            except Exception:
                pass

        for decoy in WAKE_DECOY_WORDS:
            if decoy == ww:
                continue
            try:
                if find_word is None or find_word(decoy) >= 0:
                    phrases.append(decoy)
            except Exception:
                continue
        phrases.append("[unk]")

        grammar = json.dumps(phrases, ensure_ascii=False)
        rec = vosk.KaldiRecognizer(self._model, self.SAMPLE_RATE, grammar)
        rec.SetWords(True)
        return rec

    def _build_open_recognizer(self) -> vosk.KaldiRecognizer:
        assert self._model is not None
        rec = vosk.KaldiRecognizer(self._model, self.SAMPLE_RATE)
        rec.SetWords(True)
        return rec

    def _heard_wake_word(self, text: str) -> bool:
        if not text:
            return False
        words = text.lower().strip().split()
        return self._wake_word in words

    @staticmethod
    def _wake_rms_thresh(noise_floor: float) -> float:
        return max(0.0085, noise_floor * 1.65 + 0.0025)

    @staticmethod
    def _cmd_speech_thresh(noise_floor: float) -> float:
        return max(0.0085, min(0.048, noise_floor * 1.50 + 0.0025))

    @staticmethod
    def _speech_band_ratio(samples: np.ndarray, sample_rate: int = 16000) -> float:
        """Measure share of acoustic energy in the human speech band (120-3800 Hz)."""
        return _speech_band_ratio_arr(samples, sample_rate=sample_rate)

    @staticmethod
    def _peak_frame_rms(samples: np.ndarray, frame_len: int = 1600) -> float:
        return _peak_frame_rms_arr(samples, frame_len=frame_len)

    @staticmethod
    def _decode_open_vosk(
        open_rec: vosk.KaldiRecognizer,
        samples: np.ndarray,
        frame_len: int = 1600,
    ) -> tuple[str, list[dict[str, Any]]]:
        """Decode int16 samples chunk-by-chunk so mid-buffer pauses never drop segments."""
        open_rec.Reset()
        flat = samples.reshape(-1)
        texts: list[str] = []
        words: list[dict[str, Any]] = []
        for idx in range(0, flat.size, frame_len):
            chunk = flat[idx : idx + frame_len]
            if open_rec.AcceptWaveform(chunk.tobytes()):
                seg = json.loads(open_rec.Result() or "{}")
                seg_text = str(seg.get("text") or "").strip()
                if seg_text:
                    texts.append(seg_text)
                words.extend(seg.get("result") or [])
        final = json.loads(open_rec.FinalResult() or "{}")
        final_text = str(final.get("text") or "").strip()
        if final_text:
            texts.append(final_text)
        words.extend(final.get("result") or [])
        return " ".join(texts).strip(), words

    def _match_wake_fallback(
        self,
        word_list: list[str],
        full_text: str,
        peak_rms: float,
        noise_floor: float,
        band_ratio: float,
        s1_conf: float,
        from_final: bool,
    ) -> tuple[bool, str] | None:
        """Accept known small-Vosk phonetic distortions or dropped-wake prefixes when Stage-1 beat all decoys."""
        if self._wake_word != "astro":
            return None
        min_fb_rms = max(0.011, float(noise_floor) * 2.2)
        if peak_rms >= 0.22 and s1_conf >= 0.92 and (len(word_list) == 0 or set(word_list) <= {"cuatro"}):
            return True, f"{full_text or '<clipped>'} (clipped_mic->astro s1={s1_conf:.2f}, rms={peak_rms:.2f})"
        if s1_conf >= 0.88 and len(word_list) <= 2 and peak_rms >= min_fb_rms:
            if any(t in _WAKE_HOMOPHONES for t in word_list):
                return True, f"{full_text} (homophone->astro s1={s1_conf:.2f}, band={band_ratio:.2f})"
            if from_final and s1_conf >= 0.92 and band_ratio >= 0.50 and any(t in _WAKE_DISTANT_HOMOPHONES for t in word_list):
                return True, f"{full_text} (distant_homophone->astro s1={s1_conf:.2f}, band={band_ratio:.2f})"
        if (
            from_final
            and s1_conf >= 0.80
            and (len(word_list) <= 3 or (len(word_list) == 4 and s1_conf >= 0.92 and word_list[0] == "me"))
            and band_ratio >= 0.45
            and peak_rms >= min_fb_rms
        ):
            for idx in range(len(word_list) - 1):
                if word_list[idx] in _WAKE_DISTORTED_PREFIXES and word_list[idx + 1] in _WAKE_PREFIX_DISTORTIONS:
                    return True, f"{full_text} (prefix_homophone->astro s1={s1_conf:.2f}, band={band_ratio:.2f})"
        if (
            from_final
            and band_ratio >= 0.50
            and peak_rms >= self._wake_rms_thresh(noise_floor)
            and len(word_list) <= 2
            and set(word_list) <= _RESCUE_PREFIX_ONLY
        ):
            req_s1 = 0.92 if len(word_list) == 0 else 0.88
            if s1_conf >= req_s1:
                return True, f"{full_text or '<bare>'} (s1_prefix_rescue={s1_conf:.2f}, band={band_ratio:.2f})"
        return None

    def _scan_open_wake_tokens(
        self,
        words: list[dict[str, Any]],
        full_text: str,
        band_ratio: float,
        require_prefix: bool,
        s1_conf: float,
    ) -> tuple[bool, str, float] | None:
        ww = self._wake_word
        accepted_tokens = {ww, f"{ww}s"}
        for idx, item in enumerate(words):
            word = str(item.get("word") or "").strip().lower()
            if word not in accepted_tokens:
                continue
            conf = float(item.get("conf") or 0.0)
            end_sec = float(item.get("end") or 0.0)
            dur = end_sec - float(item.get("start") or 0.0)
            if dur < 0.12 or dur > 1.40:
                continue

            has_prefix = False
            if idx > 0:
                prev = words[idx - 1]
                prev_word = str(prev.get("word") or "").strip().lower()
                gap = float(item.get("start") or 0.0) - float(prev.get("end") or 0.0)
                if prev_word in WAKE_PREFIXES and -0.1 <= gap <= 0.55:
                    has_prefix = True

            if require_prefix and not has_prefix:
                continue

            if conf >= 0.35:
                return True, f"{full_text} (conf={conf:.2f}, prefix={has_prefix}, band={band_ratio:.2f})", end_sec
            if not require_prefix and ww == "astro" and s1_conf >= 0.88:
                return True, f"{full_text} (s1_rescue={s1_conf:.2f}, band={band_ratio:.2f})", end_sec
            return False, f"low_conf:{full_text}:{conf:.2f}", 0.0
        return None

    def _verify_wake_open_vocab_detailed(
        self,
        open_rec: vosk.KaldiRecognizer,
        samples: np.ndarray,
        noise_floor: float,
        require_prefix: bool,
        s1_conf: float = 0.0,
        from_final: bool = False,
        min_tail_rms: float = 0.005,
    ) -> tuple[bool, str, np.ndarray | None]:
        """Stage-2 verification returning (ok, reason, optional_continuous_post_wake_tail)."""
        if samples.size < 1600:
            return False, "too_short", None

        peak_rms = self._peak_frame_rms(samples, self.BLOCKSIZE)
        if peak_rms < self._wake_rms_thresh(noise_floor):
            return False, f"low_rms:{peak_rms:.4f}", None

        band_ratio = self._speech_band_ratio(samples, self.SAMPLE_RATE)
        if band_ratio < 0.35:
            return False, f"non_speech_band:{band_ratio:.2f}", None

        slices: list[tuple[np.ndarray, float, float]] = [(samples, peak_rms, band_ratio)]
        if samples.size > 24000:
            tail = samples[-25600:]
            tail_peak = self._peak_frame_rms(tail, self.BLOCKSIZE)
            if tail_peak >= self._wake_rms_thresh(noise_floor):
                tail_band = self._speech_band_ratio(tail, self.SAMPLE_RATE)
                if tail_band >= 0.35:
                    slices.append((tail, tail_peak, tail_band))

        decoded: list[tuple[np.ndarray, str, list[str], list[dict[str, Any]], float, float]] = []
        for sl, sl_peak, sl_band in slices:
            open_samples = _normalize_wake_samples(sl, peak_rms=sl_peak, noise_floor=noise_floor)
            full_text, words = self._decode_open_vosk(open_rec, open_samples, frame_len=self.BLOCKSIZE)
            direct = self._scan_open_wake_tokens(words, full_text, sl_band, require_prefix, s1_conf)
            if direct is not None:
                ok_direct, reason_direct, wake_end_sec = direct
                if ok_direct:
                    post_tail = _extract_post_wake_samples(
                        sl,
                        words=words,
                        wake_end_sec=wake_end_sec,
                        wake_word=self._wake_word,
                        min_speech_rms=min_tail_rms,
                        sample_rate=self.SAMPLE_RATE,
                    )
                    return True, reason_direct, post_tail
                if len(slices) == 1:
                    return False, reason_direct, None
            word_list = [str(w.get("word") or "").strip().lower() for w in words if str(w.get("word") or "").strip()]
            decoded.append((sl, full_text, word_list, words, sl_peak, sl_band))

        if not require_prefix:
            for sl, full_text, word_list, words, sl_peak, sl_band in decoded:
                fallback = self._match_wake_fallback(
                    word_list=word_list,
                    full_text=full_text,
                    peak_rms=sl_peak,
                    noise_floor=noise_floor,
                    band_ratio=sl_band,
                    s1_conf=s1_conf,
                    from_final=from_final,
                )
                if fallback is not None:
                    fb_ok, fb_reason = fallback
                    if fb_ok:
                        fb_end = float(words[-1].get("end") or 0.0) if words else 0.0
                        post_tail = _extract_post_wake_samples(
                            sl,
                            words=words,
                            wake_end_sec=fb_end,
                            wake_word=self._wake_word,
                            min_speech_rms=min_tail_rms,
                            sample_rate=self.SAMPLE_RATE,
                        )
                        return True, fb_reason, post_tail
                    return False, fb_reason, None

        return False, f"no_wake_in_open:{decoded[0][1]}", None

    def _verify_wake_open_vocab(
        self,
        open_rec: vosk.KaldiRecognizer,
        samples: np.ndarray,
        noise_floor: float,
        require_prefix: bool,
        s1_conf: float = 0.0,
        from_final: bool = False,
    ) -> tuple[bool, str]:
        """Stage-2 verification: energy, speech-band spectrum, symmetric AGC, and open-vocab confidence."""
        ok, reason, _post_tail = self._verify_wake_open_vocab_detailed(
            open_rec=open_rec,
            samples=samples,
            noise_floor=noise_floor,
            require_prefix=require_prefix,
            s1_conf=s1_conf,
            from_final=from_final,
        )
        return ok, reason

    def _stage1_final_hit(self, res: dict[str, Any], peak_rms: float, noise_floor: float) -> float:
        if peak_rms < self._wake_rms_thresh(noise_floor):
            return 0.0
        words = res.get("result") or []
        if not words:
            return 0.80 if self._heard_wake_word(res.get("text", "")) else 0.0
        ww = self._wake_word
        for idx, item in enumerate(words):
            w = str(item.get("word") or "").strip().lower()
            if w != ww:
                continue
            conf = float(item.get("conf") or 0.0)
            has_prefix = idx > 0 and str(words[idx - 1].get("word") or "").strip().lower() in WAKE_PREFIXES
            if conf >= (0.55 if has_prefix else 0.68):
                return conf
        return 0.0

    def _transcribe_pcm(self, pcm_bytes: bytes, language: str, noise_floor: float = 0.006) -> str:
        norm_pcm = _normalize_command_pcm(pcm_bytes, noise_floor=noise_floor, frame_len=self.BLOCKSIZE)
        audio = sr.AudioData(norm_pcm, self.SAMPLE_RATE, 2)
        try:
            text = self._recognizer.recognize_google(audio, language=language)
            if text and text.strip():
                return text.strip()
        except sr.UnknownValueError:
            return ""
        except sr.RequestError:
            pass
        except Exception:
            pass

        # Offline fallback with open-vocabulary Vosk recognizer
        if self._model is not None:
            try:
                rec = vosk.KaldiRecognizer(self._model, self.SAMPLE_RATE)
                norm_arr = np.frombuffer(norm_pcm, dtype=np.int16)
                text, _ = self._decode_open_vosk(rec, norm_arr, frame_len=self.BLOCKSIZE)
                return text
            except Exception:
                pass
        return ""

    def _maybe_rescue_quiet_command(
        self,
        open_rec: vosk.KaldiRecognizer,
        cmd_chunks: list[np.ndarray],
        raw_noise_floor: float,
    ) -> bool:
        """Check whether sub-threshold captured chunks actually hold soft speech above room noise."""
        if not cmd_chunks:
            return False
        merged = np.concatenate(cmd_chunks, axis=0).reshape(-1)
        if not _passes_quiet_speech_prefilter(merged, noise_floor=raw_noise_floor, sample_rate=self.SAMPLE_RATE):
            return False
        norm_pcm = _normalize_command_pcm(merged.tobytes(), noise_floor=raw_noise_floor, frame_len=self.BLOCKSIZE)
        _text, words = self._decode_open_vosk(
            open_rec,
            np.frombuffer(norm_pcm, dtype=np.int16),
            frame_len=self.BLOCKSIZE,
        )
        return _should_rescue_quiet_command(
            merged,
            noise_floor=raw_noise_floor,
            decoded_words=words,
            sample_rate=self.SAMPLE_RATE,
        )

    def _capture_command_chunks(
        self,
        hpf: _StreamingHighPassFilter,
        open_rec: vosk.KaldiRecognizer,
        post_tail: np.ndarray | None,
        wake_voice_rms: float,
        raw_bg_median: float,
        raw_noise_floor: float,
    ) -> tuple[bool, float, float, list[np.ndarray]]:
        """Capture command audio seamlessly after wake detection, preserving continuous speech."""
        cmd_start_thresh, cmd_keep_thresh = _compute_cmd_thresholds(
            wake_voice_rms=wake_voice_rms,
            bg_median=raw_bg_median,
            noise_floor=raw_noise_floor,
        )
        pre_chime = _collect_pre_chime_speech(
            self._audio_queue,
            hpf,
            speech_thresh=cmd_keep_thresh,
            force_keep=(post_tail is not None),
        )
        cmd_chunks: list[np.ndarray] = []
        if post_tail is not None and post_tail.size > 0:
            cmd_chunks.append(post_tail.reshape(-1))
        cmd_chunks.extend(pre_chime)

        init_loud = sum(1 for c in pre_chime if _chunk_rms(c) >= cmd_keep_thresh)
        speech_started = (post_tail is not None and post_tail.size > 0) or init_loud >= 2
        consecutive_loud = max(2, init_loud) if speech_started else init_loud

        if self._on_play_sound:
            try:
                self._on_play_sound("wake")
            except Exception:
                pass

        # Brief window after wake chime: keep pre-roll on onset or append continuously if speech already began
        time.sleep(0.04 if speech_started else 0.09)
        pre_roll: list[np.ndarray] = []
        while not self._audio_queue.empty():
            try:
                post_chunk = hpf.process(self._audio_queue.get_nowait()).reshape(-1)
            except queue.Empty:
                break
            c_rms = _chunk_rms(post_chunk)
            if cmd_chunks:
                cmd_chunks.append(post_chunk)
                if c_rms >= cmd_keep_thresh:
                    consecutive_loud += 1
                    if consecutive_loud >= 2:
                        speech_started = True
            else:
                pre_roll.append(post_chunk)
                if len(pre_roll) > 2:
                    pre_roll.pop(0)
                if c_rms >= cmd_start_thresh:
                    cmd_chunks.extend(pre_roll)
                    pre_roll.clear()
                    consecutive_loud += 1
                    if consecutive_loud >= 2:
                        speech_started = True

        if not cmd_chunks and pre_roll:
            cmd_chunks.extend(pre_roll)

        listen_start = time.monotonic()
        last_voice_ts = listen_start

        while not self._stop_event.is_set() and not self._paused and self._enabled:
            cur_t = time.monotonic()
            if not speech_started and (cur_t - listen_start) > self.CMD_START_TIMEOUT_SEC:
                break
            if speech_started and (cur_t - last_voice_ts) > self.CMD_SILENCE_TIMEOUT_SEC:
                break
            if (cur_t - listen_start) > self.CMD_MAX_DURATION_SEC:
                break

            try:
                c_chunk = hpf.process(self._audio_queue.get(timeout=0.2)).reshape(-1)
            except queue.Empty:
                continue

            c_rms = _chunk_rms(c_chunk)
            scaled = min(1.0, c_rms * 10.0)
            with self._lock:
                self._level = 0.55 * self._level + 0.45 * scaled

            active_thresh = cmd_keep_thresh if (speech_started or consecutive_loud > 0) else cmd_start_thresh
            if c_rms >= active_thresh:
                consecutive_loud += 1
                last_voice_ts = cur_t
                if not speech_started and consecutive_loud >= 2:
                    speech_started = True
            else:
                consecutive_loud = 0

            cmd_chunks.append(c_chunk)

        capture_dur = time.monotonic() - listen_start
        if not speech_started and not self._stop_event.is_set() and not self._paused and self._enabled:
            if self._maybe_rescue_quiet_command(open_rec, cmd_chunks, raw_noise_floor):
                speech_started = True
        used_thresh = cmd_keep_thresh if speech_started else cmd_start_thresh
        return speech_started, capture_dur, used_thresh, cmd_chunks

    def _run_loop(self) -> None:
        vosk.SetLogLevel(-1)
        with self._lock:
            self._state = "loading_model"
        try:
            if self._model is None:
                model_dir = ensure_vosk_model(
                    on_status=lambda m: self.set_transient_message(m, 10.0)
                )
                self._model = vosk.Model(str(model_dir))
        except Exception as exc:
            with self._lock:
                self._state = "error"
                self._message = f"Error cargando modelo de voz: {exc}"
                self._message_until = time.time() + 10.0
            return

        wake_rec = self._build_wake_recognizer()
        open_rec = self._build_open_recognizer()
        hpf = _StreamingHighPassFilter(cutoff_hz=100.0, sample_rate=self.SAMPLE_RATE)
        raw_noise_floor = 0.004
        noise_floor = 0.006
        stream_gain = 1.0
        ambient_rms: list[float] = []
        recent_rms: list[float] = []
        wake_ring: list[np.ndarray] = []
        partial_wake_hits = 0
        last_audio_at = time.monotonic()

        while not self._stop_event.is_set() and self._enabled:
            if self._paused:
                time.sleep(0.15)
                last_audio_at = time.monotonic()
                continue

            with self._lock:
                rebuild = self._rebuild_grammar
                self._rebuild_grammar = False
                req_prefix = self._require_prefix
            if rebuild:
                wake_rec = self._build_wake_recognizer()
                partial_wake_hits = 0

            if self._stream is None:
                if not self._open_stream():
                    time.sleep(2.0)
                    last_audio_at = time.monotonic()
                    continue
                hpf.reset()
                stream_gain = 1.0
                with self._lock:
                    self._state = "ready"
                    self._level = 0.0
                last_audio_at = time.monotonic()

            try:
                chunk = self._audio_queue.get(timeout=0.25)
            except queue.Empty:
                if (
                    self._stream is not None
                    and not self._paused
                    and (time.monotonic() - last_audio_at) >= self.STALL_TIMEOUT_SEC
                ):
                    self._recover_stalled_stream()
                    hpf.reset()
                    time.sleep(0.35)
                    last_audio_at = time.monotonic()
                continue
            last_audio_at = time.monotonic()
            chunk = hpf.process(chunk)

            now = time.time()
            rms = float(np.sqrt(np.mean(chunk.astype(np.float32) ** 2))) / 32768.0
            ambient_rms.append(rms)
            if len(ambient_rms) > 40:  # ~4s rolling window tracks quiet troughs reliably even during speech/music
                ambient_rms.pop(0)
            if len(ambient_rms) >= 5:
                p15 = float(np.percentile(ambient_rms, 15))
                raw_noise_floor = max(0.0018, min(0.045, p15))
                noise_floor = max(0.004, raw_noise_floor)
            else:
                raw_noise_floor = max(0.0018, min(0.045, 0.9 * raw_noise_floor + 0.1 * rms))
                noise_floor = max(0.004, min(0.045, 0.9 * noise_floor + 0.1 * rms))

            recent_rms.append(rms)
            if len(recent_rms) > self.RECENT_RMS_CHUNKS:
                recent_rms.pop(0)
            peak_recent_rms = max(recent_rms) if recent_rms else rms

            flat = chunk.reshape(-1)
            wake_ring.append(flat)
            if len(wake_ring) > self.WAKE_RING_CHUNKS:
                wake_ring.pop(0)

            if now < self._mute_until:
                partial_wake_hits = 0
                continue

            stream_gain = _stage1_stream_gain(noise_floor, stream_gain)
            s1_bytes = _apply_gain_int16(chunk, stream_gain).tobytes()
            candidate = False
            from_final = False
            s1_conf = 0.0
            partial_thresh = max(0.0095, noise_floor * 1.75 + 0.0025)
            if wake_rec.AcceptWaveform(s1_bytes):
                res = json.loads(wake_rec.Result() or "{}")
                s1_conf = self._stage1_final_hit(res, peak_recent_rms, noise_floor)
                if s1_conf > 0.0:
                    candidate = True
                    from_final = True
                partial_wake_hits = 0
            else:
                partial = json.loads(wake_rec.PartialResult() or "{}")
                ptext = partial.get("partial", "")
                if self._heard_wake_word(ptext) and peak_recent_rms >= partial_thresh:
                    pwords = ptext.strip().lower().split()
                    has_prefix = len(pwords) >= 2 and any(p in WAKE_PREFIXES for p in pwords)
                    partial_wake_hits += 1
                    if has_prefix or partial_wake_hits >= 2:
                        candidate = True
                        s1_conf = 0.85
                else:
                    partial_wake_hits = 0

            if not candidate or (now - self._last_wake_ts) < 2.4:
                continue

            partial_wake_hits = 0

            # Mandatory Stage-2 open-vocabulary + spectral verification (preserving any continuous post-wake tail)
            ring_samples = np.concatenate(wake_ring, axis=0) if wake_ring else flat
            ok_wake, reason, post_tail = self._verify_wake_open_vocab_detailed(
                open_rec=open_rec,
                samples=ring_samples,
                noise_floor=noise_floor,
                require_prefix=req_prefix,
                s1_conf=s1_conf,
                from_final=from_final,
                min_tail_rms=max(0.0046, raw_noise_floor * 1.5),
            )
            if not ok_wake:
                if from_final:
                    LOG.info(
                        "Wake rejected (%s) s1=%.2f rms=%.4f nf=%.4f",
                        reason,
                        s1_conf,
                        peak_recent_rms,
                        noise_floor,
                    )
                    wake_rec.Reset()
                continue

            LOG.info("Wake confirmed (%s) rms=%.4f nf=%.4f", reason, peak_recent_rms, noise_floor)
            wake_voice_rms = peak_recent_rms
            raw_bg_median = max(
                raw_noise_floor,
                float(np.percentile(ambient_rms, 55)) if len(ambient_rms) >= 5 else raw_noise_floor,
            )
            wake_ring.clear()
            recent_rms.clear()

            # ==================== WAKE TRIGGERED -> CAPTURE HANDS-FREE COMMAND ====================
            self._last_wake_ts = now
            wake_rec.Reset()
            with self._lock:
                self._state = "listening"
                self._level = 0.15

            speech_started, capture_dur, used_thresh, cmd_chunks = self._capture_command_chunks(
                hpf=hpf,
                open_rec=open_rec,
                post_tail=post_tail,
                wake_voice_rms=wake_voice_rms,
                raw_bg_median=raw_bg_median,
                raw_noise_floor=raw_noise_floor,
            )

            if self._stop_event.is_set() or self._paused or not self._enabled:
                continue

            if not speech_started:
                LOG.info("Wake capture done: speech=False dur=%.1fs thresh=%.4f -> text=''", capture_dur, used_thresh)
                if self._on_play_sound:
                    try:
                        self._on_play_sound("cancel")
                    except Exception:
                        pass
                self.set_transient_message("No te escuché", 2.4)
                with self._lock:
                    self._mute_until = max(self._mute_until, time.time() + 0.45)
            else:
                with self._lock:
                    self._state = "processing"
                    self._level = 0.0
                    lang = self._language

                merged_pcm = np.concatenate(cmd_chunks, axis=0).tobytes()
                text = self._transcribe_pcm(merged_pcm, lang, noise_floor=raw_noise_floor)
                LOG.info("Wake capture done: speech=True dur=%.1fs thresh=%.4f -> text=%r", capture_dur, used_thresh, text)

                with self._lock:
                    self._last_heard = text
                    self._mute_until = max(self._mute_until, time.time() + 0.5)

                if not text:
                    if self._on_play_sound:
                        try:
                            self._on_play_sound("cancel")
                        except Exception:
                            pass
                    self.set_transient_message("No entendí el audio", 2.6)
                else:
                    try:
                        self._on_command_text(text)
                    except Exception:
                        pass

            # Unified post-capture reset so stale RMS/chime audio never leaks into the next wake check
            self._drain_audio_queue()
            wake_ring.clear()
            recent_rms.clear()
            hpf.reset()
            wake_rec.Reset()
            last_audio_at = time.monotonic()
            with self._lock:
                if self._enabled and not self._paused:
                    self._state = "ready"
                self._level = 0.0

        self._close_stream()
