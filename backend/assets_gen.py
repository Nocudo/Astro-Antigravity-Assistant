"""Generates crisp application icons and pleasant harmonic notification chimes."""

from __future__ import annotations

import math
import struct
import wave
from pathlib import Path

from PIL import Image, ImageDraw


def ensure_assets(assets_dir: Path) -> dict[str, Path]:
    """Ensure icons and audio chime WAV files exist and return their paths."""
    assets_dir.mkdir(parents=True, exist_ok=True)
    paths = {
        "icon_png": assets_dir / "icon.png",
        "icon_ico": assets_dir / "icon.ico",
        "complete_wav": assets_dir / "complete_chime.wav",
        "attention_wav": assets_dir / "attention_chime.wav",
        "wake_wav": assets_dir / "wake_chime.wav",
        "sent_wav": assets_dir / "sent_chime.wav",
        "cancel_wav": assets_dir / "cancel_chime.wav",
    }

    chimes_stamp = assets_dir / ".chimes_v2"
    regen_voice_chimes = not chimes_stamp.exists()

    if not paths["icon_png"].exists() or not paths["icon_ico"].exists():
        _generate_icons(paths["icon_png"], paths["icon_ico"])
    if not paths["complete_wav"].exists():
        _generate_complete_chime(paths["complete_wav"])
    if not paths["attention_wav"].exists():
        _generate_attention_chime(paths["attention_wav"])
    if regen_voice_chimes or not paths["wake_wav"].exists():
        _generate_wake_chime(paths["wake_wav"])
    if regen_voice_chimes or not paths["sent_wav"].exists():
        _generate_sent_chime(paths["sent_wav"])
    if regen_voice_chimes or not paths["cancel_wav"].exists():
        _generate_cancel_chime(paths["cancel_wav"])

    if regen_voice_chimes:
        try:
            chimes_stamp.write_text("2", encoding="utf-8")
        except OSError:
            pass

    return paths


def _generate_icons(png_path: Path, ico_path: Path) -> None:
    """Create a sleek geometric dark-slate & sky-cyan icon for tray, window, and toasts."""
    size = 256
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    # Rounded dark slate container
    draw.rounded_rectangle(
        (12, 12, size - 12, size - 12),
        radius=56,
        fill=(14, 18, 25, 255),
        outline=(56, 189, 248, 220),
        width=8,
    )

    # Subtle inner orbit ring
    draw.ellipse(
        (52, 52, size - 52, size - 52),
        outline=(30, 58, 82, 255),
        width=6,
    )

    # Stylized upward "A" delta chevron (Antigravity glyph)
    chevron_outer = [
        (128, 58),
        (194, 188),
        (166, 188),
        (128, 112),
        (90, 188),
        (62, 188),
    ]
    draw.polygon(chevron_outer, fill=(56, 189, 248, 255))

    # Accent floating core dot (active pulse indicator)
    draw.ellipse((114, 152, 142, 180), fill=(52, 211, 153, 255))

    img.save(png_path, format="PNG")
    img.save(
        ico_path,
        format="ICO",
        sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)],
    )


def _write_chime(
    path: Path,
    notes: list[tuple[float, float, float]],
    sample_rate: int = 44100,
    gain: float = 0.28,
) -> None:
    """Synthesize a soft, studio-quality bell chime with gentle attack and exponential decay.

    notes: list of (start_sec, duration_sec, freq_hz)
    """
    total_sec = max(s + d for s, d, _ in notes) + 0.08
    total_samples = int(total_sec * sample_rate)
    buf = [0.0] * total_samples

    for start_s, dur_s, freq in notes:
        start_i = int(start_s * sample_rate)
        n_samples = int(dur_s * sample_rate)
        for i in range(n_samples):
            idx = start_i + i
            if idx >= total_samples:
                break
            t = i / sample_rate
            # Smooth 12ms fade-in + natural exponential bell decay
            attack = min(1.0, t / 0.012)
            decay = math.exp(-5.2 * (t / dur_s))
            env = attack * decay
            # Fundamental + soft 2nd & 3rd harmonics for warm crystalline tone
            val = (
                0.76 * math.sin(2.0 * math.pi * freq * t)
                + 0.18 * math.sin(2.0 * math.pi * (freq * 2.0) * t) * math.exp(-3.0 * t)
                + 0.06 * math.sin(2.0 * math.pi * (freq * 3.0) * t) * math.exp(-6.0 * t)
            )
            buf[idx] += env * val * gain

    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        packed = bytearray()
        for sample in buf:
            clamped = max(-0.95, min(0.95, sample))
            packed.extend(struct.pack("<h", int(clamped * 32767)))
        wf.writeframes(bytes(packed))


def _generate_complete_chime(path: Path) -> None:
    """Warm ascending major triad chime (C5 -> E5 -> G5 -> C6)."""
    notes = [
        (0.00, 0.42, 523.25),   # C5
        (0.09, 0.45, 659.25),   # E5
        (0.18, 0.55, 783.99),   # G5
        (0.28, 0.72, 1046.50),  # C6
    ]
    _write_chime(path, notes, gain=0.26)


def _generate_attention_chime(path: Path) -> None:
    """Gentle two-note attention chime (A5 -> E5 -> A5) when input/plan approval is needed."""
    notes = [
        (0.00, 0.35, 880.00),   # A5
        (0.16, 0.48, 659.25),   # E5
        (0.32, 0.62, 880.00),   # A5
    ]
    _write_chime(path, notes, gain=0.24)


def _generate_wake_chime(path: Path) -> None:
    """Crisp ascending two-note listening chime (D5 -> A5) when Astro hears its wake word."""
    notes = [
        (0.00, 0.14, 587.33),   # D5
        (0.08, 0.22, 880.00),   # A5
    ]
    _write_chime(path, notes, gain=0.46)


def _generate_sent_chime(path: Path) -> None:
    """Soft confirmation double-blip (E5 -> B5) when a voice prompt is sent."""
    notes = [
        (0.00, 0.12, 659.25),   # E5
        (0.07, 0.18, 987.77),   # B5
    ]
    _write_chime(path, notes, gain=0.40)


def _generate_cancel_chime(path: Path) -> None:
    """Gentle descending tone (C5 -> G4) when voice listening is cancelled or timed out."""
    notes = [
        (0.00, 0.12, 523.25),   # C5
        (0.08, 0.18, 392.00),   # G4
    ]
    _write_chime(path, notes, gain=0.34)
