"""Hands-free voice command parsing and spoken status summary builder for Astro."""

from __future__ import annotations

import re
import unicodedata
from typing import Any


def _normalize(text: str) -> str:
    s = (text or "").strip().lower()
    s = "".join(
        ch for ch in unicodedata.normalize("NFD", s) if unicodedata.category(ch) != "Mn"
    )
    s = re.sub(r"[¿?¡!.,;:]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def strip_wake_word(text: str, wake_word: str = "astro") -> str:
    """Strip leading wake-word prefixes (e.g. 'oye astro', 'hey astro', 'astro') cleanly."""
    raw = (text or "").strip()
    if not raw:
        return ""
    ww = re.escape((wake_word or "astro").strip().lower())
    pattern = rf"^(?:(?:oye|hey|hola|ok|okay)\s+)?{ww}[\s,.:;!?¡¿-]*"
    cleaned = re.sub(pattern, "", raw, count=1, flags=re.IGNORECASE).strip()
    # Handle repeated wake word like "astro, astro ..."
    cleaned = re.sub(pattern, "", cleaned, count=1, flags=re.IGNORECASE).strip()
    return cleaned


def parse_voice_command(raw_text: str, wake_word: str = "astro") -> dict[str, Any]:
    """Route a hands-free voice utterance into a structured action and prompt."""
    stripped = strip_wake_word(raw_text, wake_word=wake_word)
    norm = _normalize(stripped)

    if not norm:
        return {"action": "cancel", "prompt": "", "target_hint": ""}

    # Reject accidental 1-2 word filler noises after a false wake trigger
    filler_phrases = {
        "no",
        "no no",
        "si",
        "eh",
        "ah",
        "uh",
        "mmm",
        "ok",
        "ya",
        "aja",
        "hmm",
        "mas",
        "y",
        "el",
        "la",
        "de",
    }
    if norm in filler_phrases or len(norm) < 2:
        return {"action": "cancel", "prompt": "", "target_hint": ""}

    cancel_phrases = {
        "cancelar",
        "cancela",
        "olvidalo",
        "nada",
        "detente",
        "para",
        "no importa",
        "dejalo",
    }
    if norm in cancel_phrases or any(norm.startswith(p + " ") for p in ("cancelar", "olvidalo", "no importa")):
        return {"action": "cancel", "prompt": "", "target_hint": ""}

    status_phrases = {
        "estado",
        "como vas",
        "como va",
        "que estas haciendo",
        "que haces",
        "que hay activo",
        "que esta activo",
        "resumen",
        "que tareas hay",
        "dime el estado",
        "dame el estado",
        "cual es el estado",
    }
    if norm in status_phrases or any(
        k in norm for k in ("como vas", "que estas haciendo", "que hay activo", "dime el estado", "que tareas hay")
    ):
        return {"action": "status", "prompt": "", "target_hint": ""}

    plan_phrases = {
        "ver plan",
        "ver el plan",
        "abrir plan",
        "abre el plan",
        "abre plan",
        "muestra el plan",
        "mostrar plan",
        "mostrar el plan",
        "ensename el plan",
    }
    if norm in plan_phrases or any(
        norm.startswith(p) for p in ("ver plan", "ver el plan", "abrir plan", "abre el plan", "muestra el plan", "mostrar plan")
    ):
        return {"action": "open_plan", "prompt": "", "target_hint": ""}

    expand_phrases = {
        "abrir astro",
        "abre astro",
        "muestrate",
        "mostrar ventana",
        "abre la ventana",
        "expandir",
        "expandete",
        "abrir asistente",
        "abre el asistente",
    }
    if norm in expand_phrases:
        return {"action": "expand_ui", "prompt": "", "target_hint": ""}

    collapse_phrases = {
        "minimiza",
        "minimizate",
        "minimizar",
        "ocultate",
        "ocultar",
        "modo icono",
        "cerrar ventana",
    }
    if norm in collapse_phrases:
        return {"action": "collapse_ui", "prompt": "", "target_hint": ""}

    focus_agy_phrases = {
        "abrir antigravity",
        "abre antigravity",
        "enfocar antigravity",
        "ir a antigravity",
        "abre la app",
    }
    if norm in focus_agy_phrases:
        return {"action": "focus_antigravity", "prompt": "", "target_hint": ""}

    new_chat_match = re.match(
        r"^(?:nuevo\s+chat|nueva\s+conversaci[oó]n|abrir\s+nuevo\s+chat|crea\s+(?:un\s+nuevo\s+chat|una\s+nueva\s+conversaci[oó]n)|inicia\s+un\s+nuevo\s+chat|empieza\s+un\s+chat)[\s,.:;-]*(.*)$",
        stripped,
        flags=re.IGNORECASE,
    )
    if new_chat_match:
        remainder = new_chat_match.group(1).strip()
        return {"action": "new_chat", "prompt": remainder, "target_hint": ""}

    current_chat_match = re.match(
        r"^(?:en\s+este\s+chat|en\s+esta\s+conversaci[oó]n|en\s+el\s+chat\s+actual|aqu[ií]|contin[uú]a)[\s,.:;-]+(.+)$",
        stripped,
        flags=re.IGNORECASE,
    )
    if current_chat_match:
        remainder = current_chat_match.group(1).strip()
        return {"action": "send_current", "prompt": remainder, "target_hint": ""}

    return {"action": "send_prompt", "prompt": stripped, "target_hint": ""}


def build_spoken_status(snapshot: dict[str, Any]) -> str:
    """Create a brief, natural Spanish spoken status summary of Antigravity Desktop."""
    if not snapshot:
        return "Todavía estoy leyendo el estado de Antigravity."

    summary = snapshot.get("summary") or {}
    running = int(summary.get("running_count") or 0)
    attention = int(summary.get("attention_count") or 0)
    convs = snapshot.get("conversations") or []

    running_convs = [c for c in convs if c.get("is_running")]
    attention_convs = [c for c in convs if c.get("waiting_for_user") and not c.get("is_running")]

    parts: list[str] = []
    if running > 0:
        first = running_convs[0]
        proj = first.get("project_name") or "un proyecto"
        act = (first.get("status_badge") or first.get("activity") or "trabajando").rstrip(".")
        if running == 1:
            parts.append(f"Hay 1 conversación activa en {proj}: {act}.")
        else:
            parts.append(f"Hay {running} conversaciones activas. La principal en {proj}: {act}.")
    else:
        parts.append("Todo está terminado. No hay tareas activas en este momento.")

    if attention > 0:
        first_att = attention_convs[0] if attention_convs else {}
        att_proj = first_att.get("project_name") or "un proyecto"
        if attention == 1:
            parts.append(f"Además, hay 1 conversación esperando tu respuesta en {att_proj}.")
        else:
            parts.append(f"Además, hay {attention} conversaciones esperando tu respuesta.")

    return " ".join(parts)
