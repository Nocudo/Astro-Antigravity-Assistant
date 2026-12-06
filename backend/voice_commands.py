"""Hands-free voice command parsing and spoken status summary builder for Astro."""

from __future__ import annotations

import re
import unicodedata
from typing import Any

from backend.app_launcher import resolve_app

_AI_TASK_HINT_RE = re.compile(
    r"\b(?:resume|resumen|analiza|explica|corrige|arregla|programa|crea|escribe|archivo|codigo|script|servidor|proyecto|bug|error|descarga|traduce|compara|refactoriza|configura|guarda|recuerda|cada vez)\b",
    re.IGNORECASE,
)
_GENERIC_MUSIC_QUERY_RE = re.compile(
    r"^(?:la\s+|una?\s+|algo\s+de\s+)?m[uú]sica(?:\s+por\s+favor)?$",
    re.IGNORECASE,
)
_DANIEL_MUSIC_INTENT_RE = re.compile(
    r"^(?:(?:pon|pone|ponme|abre|abreme|abrir|inicia|lanza|reproduce|escucha|escuchar)\s+)?"
    r"(?:(?:el|la|mi|algo\s+de|una?\s+lista\s+de)\s+)*"
    r"(?:m[uú]sica(?:\s+(?:de\s+)?rock(?:\s+(?:variado|en\s+espanol|en\s+ingles|e\s+ingles|y\s+en\s+ingles|y\s+en\s+espanol))*)?"
    r"|rock(?:\s+(?:variado|en\s+espanol|en\s+ingles|e\s+ingles|y\s+en\s+ingles|y\s+en\s+espanol))*)"
    r"(?:\s+(?:en\s+)?(?:youtube|google|chrome|google\s+chrome))?(?:\s+por\s+favor)?$",
    re.IGNORECASE,
)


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
        r"^(?:(?:continuamos|continuemos|sigue|seguimos)\s+(?:en\s+(?:este|ese|el\s+mismo)\s+chat|en\s+esta\s+conversaci[oó]n|aqu[ií])|en\s+(?:este|ese|el\s+mismo)\s+chat|en\s+esta\s+conversaci[oó]n|en\s+el\s+chat\s+actual|aqu[ií]|contin[uú]a)[\s,.:;-]+(.+)$",
        stripped,
        flags=re.IGNORECASE,
    )
    if current_chat_match:
        remainder = current_chat_match.group(1).strip()
        return {"action": "send_current", "prompt": remainder, "target_hint": ""}

    app_cmd = match_open_app_command(stripped)
    if app_cmd is not None:
        return app_cmd

    return {"action": "send_prompt", "prompt": stripped, "target_hint": ""}


def _is_daniel_rock_music_request(norm_clean: str, app_query: str = "", search_query: str = "") -> bool:
    """Return True when the utterance asks for music/rock without targeting Spotify or YouTube Music."""
    if any(other in norm_clean for other in ("spotify", "youtube music", "yt music", "reproductor")):
        return False
    if _DANIEL_MUSIC_INTENT_RE.match(norm_clean):
        return True
    norm_app = _normalize(app_query)
    norm_search = _normalize(search_query)
    if norm_app in ("youtube", "chrome", "google chrome", "google"):
        if not norm_search or _DANIEL_MUSIC_INTENT_RE.match(norm_search):
            return any(tok in norm_clean for tok in ("musica", "rock"))
    return False


def match_open_app_command(stripped: str) -> dict[str, Any] | None:
    """Detect requests to open standalone local/web apps (e.g. YouTube, Daniel's rock music, WhatsApp)."""
    clean = (stripped or "").strip().rstrip(".!?")
    if not clean:
        return None
    norm_clean = _normalize(clean)
    if _AI_TASK_HINT_RE.search(norm_clean):
        return None

    app_query = ""
    search_query = ""
    auto_play = False

    m_in_app = re.match(
        r"^(pon|pone|ponme|reproduce|busca|buscar|escucha|escuchar)\s+(.+?)\s+en\s+(.+)$",
        clean,
        flags=re.IGNORECASE,
    )
    if m_in_app:
        verb = m_in_app.group(1).strip().lower()
        auto_play = verb in ("pon", "pone", "ponme", "reproduce", "escucha", "escuchar")
        search_query = m_in_app.group(2).strip()
        app_query = re.sub(r"^(?:el|la|los|las)\s+", "", m_in_app.group(3).strip(), flags=re.IGNORECASE)
        if _GENERIC_MUSIC_QUERY_RE.match(_normalize(search_query)):
            search_query = ""
    else:
        m_open_and_play = re.match(
            r"^(?:abre|abrir|abreme|inicia|lanza|ejecuta)\s+(.+?)\s+y\s+(pon|pone|ponme|reproduce|busca)\s+(.+)$",
            clean,
            flags=re.IGNORECASE,
        )
        if m_open_and_play:
            app_query = re.sub(r"^(?:el|la)\s+", "", m_open_and_play.group(1).strip(), flags=re.IGNORECASE)
            auto_play = m_open_and_play.group(2).strip().lower() != "busca"
            search_query = m_open_and_play.group(3).strip()
            if _GENERIC_MUSIC_QUERY_RE.match(_normalize(search_query)):
                search_query = ""
        else:
            m_direct = re.match(
                r"^(abre|abrir|abreme|lanza|inicia|ejecuta|pon|pone|ponme|reproduce|escucha)\s+(?:la\s+app\s+(?:de\s+)?|la\s+aplicaci[oó]n\s+(?:de\s+)?|el\s+|la\s+)?(.+?)(?:\s+por\s+favor)?$",
                clean,
                flags=re.IGNORECASE,
            )
            if m_direct:
                verb = m_direct.group(1).strip().lower()
                auto_play = verb in ("pon", "pone", "ponme", "reproduce", "escucha")
                app_query = m_direct.group(2).strip()

    if _is_daniel_rock_music_request(norm_clean, app_query=app_query, search_query=search_query):
        app_query = "musica_daniel"
        search_query = clean
        auto_play = True

    if not app_query:
        return None

    resolved = resolve_app(app_query, search_query=search_query, auto_play=auto_play)
    if resolved is None:
        return None

    return {
        "action": "open_app",
        "prompt": stripped,
        "target_hint": "",
        "app_query": app_query,
        "search_query": search_query,
        "auto_play": auto_play,
        "display": resolved["display"],
    }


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
