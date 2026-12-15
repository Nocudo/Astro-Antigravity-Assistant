"""Hands-free voice command parsing and spoken status summary builder for Astro."""

from __future__ import annotations

import re
import unicodedata
from typing import Any

from backend.app_launcher import resolve_app

_AI_TASK_HINT_RE = re.compile(
    r"\b(?:resume|resumen|analiza|analizar|explica|explicar|corrige|corregir|arregla|arreglar|"
    r"programa|programar|crea|crear|escribe|escribir|archivo|codigo|script|servidor|proyecto|"
    r"bug|error|descarga|descargar|traduce|traducir|compara|comparar|refactoriza|refactorizar|"
    r"configura|configurar|configures|modifica|modificar|cambia|cambiar|mejora|mejorar|"
    r"optimiza|optimizar|acelera|acelerar|revisa|revisar|verifica|verificar|prueba|probar|"
    r"instala|instalar|actualiza|actualizar|guarda|guardar|recuerda|recordar|"
    r"como\s+funciona|por\s+que|cada\s+vez)\b",
    re.IGNORECASE,
)
_DANIEL_GUITAR_MODE_RE = re.compile(
    r"(?:^|\b)(?:(?:el|mi|al)\s+)?modo\s+(?:de\s+|para\s+)?(?:tocar\s+)?guitarra\b|"
    r"(?:^|\b)(?:mi\s+)?sesion\s+(?:de\s+)?guitarra\b|"
    r"^(?:(?:vamos\s+a|quiero|voy\s+a|a)\s+)?tocar(?:\s+la)?\s+guitarra(?:\s+(?:ahora|ya|hoy|un\s+rato))?$|"
    r"(?:^|\b)(?:abre|abrir|abreme|inicia|lanza|pon|ponme)\s+(?:el\s+|la\s+)?guitarra$|"
    r"\bamplitube\b.*\b(?:reproductor|escenario|conversacion\s+de\s+guitarra)\b|"
    r"\bescenario\s+guitarra\b.*\bamplitube\b",
    re.IGNORECASE,
)
_GENERIC_MUSIC_QUERY_RE = re.compile(
    r"^(?:la\s+|una?\s+|algo\s+de\s+)?m[uú]sica(?:\s+por\s+favor)?$",
    re.IGNORECASE,
)
_PLAY_VERBS = (
    "pon",
    "pone",
    "ponme",
    "ponnos",
    "ponga",
    "pongame",
    "coloca",
    "colocame",
    "reproduce",
    "reproducir",
    "escucha",
    "escuchar",
    "toca",
    "tocame",
)
_PLAY_VERB_RE_ALT = "|".join((*_PLAY_VERBS, r"col[oó]came", r"t[oó]came", r"p[oó]ngame", r"reprod[uú]ceme"))
_DANIEL_MUSIC_INTENT_RE = re.compile(
    rf"^(?:(?:{_PLAY_VERB_RE_ALT}|abre|abreme|abrir|inicia|lanza)\s+|con\s+(?=(?:(?:el|la|mi|algo\s+de|una?\s+lista\s+de)\s+)*(?:musica|rock)\b))?"
    r"(?:(?:el|la|mi|algo\s+de|una?\s+lista\s+de)\s+)*"
    r"(?:musica(?:\s+(?:de\s+)?rock)?|rock)"
    r"(?:\s+(?:clasic[ao]|variad[ao]|alternativ[ao]|suave|pesado|de\s+los\s+\d+s?|en\s+espanol|en\s+ingles|e\s+ingles|y\s+en\s+ingles|y\s+en\s+espanol|espanol|ingles|latino))*"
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


def _is_daniel_guitar_mode_request(norm_clean: str) -> bool:
    """Return True when the utterance asks to launch/activate Daniel's guitar mode rig."""
    if not norm_clean or "guitarra" not in norm_clean and "amplitube" not in norm_clean:
        return False
    if any(
        bad in norm_clean
        for bad in (
            "youtube",
            "spotify",
            "musica",
            "rock",
            "tutorial",
            "cancion",
            "pista",
            "acordes",
            "partitura",
            "tablatura",
            "clase",
        )
    ):
        return False
    return bool(_DANIEL_GUITAR_MODE_RE.search(norm_clean))


def _is_daniel_rock_music_request(
    norm_clean: str,
    app_query: str = "",
    search_query: str = "",
    auto_play: bool = True,
) -> bool:
    """Return True when the utterance asks for music/rock without targeting Spotify or YouTube Music."""
    if any(other in norm_clean for other in ("spotify", "youtube music", "yt music", "reproductor")):
        return False
    if _DANIEL_MUSIC_INTENT_RE.match(norm_clean):
        return True
    norm_app = _normalize(app_query)
    norm_search = _normalize(search_query)
    if auto_play and norm_app in ("youtube", "chrome", "google chrome", "google"):
        if not norm_search or _DANIEL_MUSIC_INTENT_RE.match(norm_search):
            return any(tok in norm_clean for tok in ("musica", "rock"))
    return False


def _split_in_app_clause(clean: str) -> tuple[bool, str, str] | None:
    """Split '<play/search verb> <query> en <app>' from right to left so inner 'en' clauses stay in query."""
    m_head = re.match(
        rf"^({_PLAY_VERB_RE_ALT}|busca|buscar"
        r"|con(?=\s+(?:(?:el|la|mi|algo\s+de|una?\s+lista\s+de)\s+)*(?:m[uú]sica|rock)\b))\s+(.+)$",
        clean,
        flags=re.IGNORECASE,
    )
    if not m_head:
        return None
    verb = _normalize(m_head.group(1))
    auto_play = verb in _PLAY_VERBS or verb == "con"
    body = m_head.group(2).strip()
    splits = list(re.finditer(r"\s+en\s+", body, flags=re.IGNORECASE))
    for sep in reversed(splits):
        cand_query = body[: sep.start()].strip()
        cand_app = re.sub(r"^(?:el|la|los|las)\s+", "", body[sep.end() :].strip(), flags=re.IGNORECASE)
        if cand_query and cand_app and resolve_app(cand_app) is not None:
            return auto_play, cand_query, cand_app
    return None


def match_open_app_command(stripped: str) -> dict[str, Any] | None:
    """Detect requests to open standalone local/web apps (e.g. YouTube, Daniel's rock music, WhatsApp)."""
    clean = (stripped or "").strip().rstrip(".!?")
    clean = re.sub(r"\s+por\s+favor$", "", clean, flags=re.IGNORECASE).strip()
    if not clean:
        return None
    norm_clean = _normalize(clean)
    if _AI_TASK_HINT_RE.search(norm_clean):
        return None

    app_query = ""
    search_query = ""
    auto_play = False

    in_app = _split_in_app_clause(clean)
    if in_app is not None:
        auto_play, search_query, app_query = in_app
        if _GENERIC_MUSIC_QUERY_RE.match(_normalize(search_query)):
            search_query = ""
    else:
        m_open_and_play = re.match(
            rf"^(?:abre|abrir|abreme|inicia|lanza|ejecuta)\s+(.+?)\s+y\s+({_PLAY_VERB_RE_ALT}|busca|buscar)\s+(.+)$",
            clean,
            flags=re.IGNORECASE,
        )
        if m_open_and_play:
            app_query = re.sub(r"^(?:el|la)\s+", "", m_open_and_play.group(1).strip(), flags=re.IGNORECASE)
            auto_play = _normalize(m_open_and_play.group(2)) in _PLAY_VERBS
            search_query = m_open_and_play.group(3).strip()
            if _GENERIC_MUSIC_QUERY_RE.match(_normalize(search_query)):
                search_query = ""
        else:
            m_direct = re.match(
                rf"^(abre|abrir|abreme|lanza|inicia|ejecuta|{_PLAY_VERB_RE_ALT})\s+(?:la\s+app\s+(?:de\s+)?|la\s+aplicaci[oó]n\s+(?:de\s+)?|el\s+|la\s+)?(.+)$",
                clean,
                flags=re.IGNORECASE,
            )
            if m_direct:
                verb = _normalize(m_direct.group(1))
                auto_play = verb in _PLAY_VERBS
                app_query = m_direct.group(2).strip()

    if _is_daniel_rock_music_request(
        norm_clean,
        app_query=app_query,
        search_query=search_query,
        auto_play=auto_play if app_query else True,
    ):
        app_query = "musica_daniel"
        search_query = clean
        auto_play = True
    elif _is_daniel_guitar_mode_request(norm_clean) and (
        in_app is None
        or _normalize(app_query) in ("modo guitarra", "modo tocar guitarra", "sesion de guitarra", "sesion guitarra")
    ):
        app_query = "modo_guitarra"
        search_query = ""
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
