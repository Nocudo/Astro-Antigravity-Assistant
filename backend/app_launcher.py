"""Standalone local app & PWA launcher (opens native windows or Chrome --app windows, never inside Antigravity)."""

from __future__ import annotations

import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import unicodedata
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable


def normalize_app_text(text: str) -> str:
    s = (text or "").strip().lower()
    s = "".join(
        ch for ch in unicodedata.normalize("NFD", s) if unicodedata.category(ch) != "Mn"
    )
    s = re.sub(r"[¿?¡!.,;:()\"']+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


_BROWSER_CANDIDATES: tuple[Path, ...] = (
    Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Google" / "Chrome" / "Application" / "chrome.exe",
    Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "Google" / "Chrome" / "Application" / "chrome.exe",
    Path(os.environ.get("LOCALAPPDATA", "")) / "Google" / "Chrome" / "Application" / "chrome.exe",
    Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "Microsoft" / "Edge" / "Application" / "msedge.exe",
    Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Microsoft" / "Edge" / "Application" / "msedge.exe",
    Path(os.environ.get("LOCALAPPDATA", "")) / "BraveSoftware" / "Brave-Browser" / "Application" / "brave.exe",
)

APP_CATALOG: tuple[dict[str, Any], ...] = (
    {
        "display": "YouTube Music",
        "aliases": ("youtube music", "yt music", "musica de youtube", "musica youtube", "la musica"),
        "shortcuts": ("youtube music",),
        "web_url": "https://music.youtube.com",
        "search_url": "https://music.youtube.com/search?q={q}",
    },
    {
        "display": "YouTube",
        "aliases": ("youtube", "yt", "yutub", "yutu"),
        "shortcuts": ("youtube",),
        "web_url": "https://www.youtube.com",
        "search_url": "https://www.youtube.com/results?search_query={q}",
    },
    {
        "display": "WhatsApp",
        "aliases": ("whatsapp", "whatsapp web", "wasap", "wasa"),
        "shortcuts": ("whatsapp", "whatsapp web"),
        "uwp_family": "5319275A.WhatsAppDesktop_cv1g1gvanyjgm",
        "uwp_id": "5319275A.WhatsAppDesktop_cv1g1gvanyjgm!App",
        "web_url": "https://web.whatsapp.com",
    },
    {
        "display": "Spotify",
        "aliases": ("spotify",),
        "shortcuts": ("spotify",),
        "uwp_family": "SpotifyAB.SpotifyMusic_zpdnekdrzrea0",
        "uwp_id": "SpotifyAB.SpotifyMusic_zpdnekdrzrea0!Spotify",
        "web_url": "https://open.spotify.com",
        "search_url": "https://open.spotify.com/search/{q}",
    },
    {
        "display": "Discord",
        "aliases": ("discord",),
        "shortcuts": ("discord",),
        "web_url": "https://discord.com/app",
    },
    {
        "display": "Netflix",
        "aliases": ("netflix",),
        "shortcuts": ("netflix",),
        "uwp_family": "4DF9E0F8.Netflix_mcm4njqhnhss8",
        "uwp_id": "4DF9E0F8.Netflix_mcm4njqhnhss8!Netflix.App",
        "web_url": "https://www.netflix.com",
    },
    {
        "display": "Twitch",
        "aliases": ("twitch",),
        "shortcuts": ("twitch",),
        "web_url": "https://www.twitch.tv",
    },
    {
        "display": "Gmail",
        "aliases": ("gmail", "correo", "correo electronico", "mi correo"),
        "shortcuts": ("gmail",),
        "web_url": "https://mail.google.com",
    },
    {
        "display": "Google Drive",
        "aliases": ("google drive", "drive"),
        "shortcuts": ("google drive",),
        "web_url": "https://drive.google.com",
    },
    {
        "display": "Google Calendar",
        "aliases": ("google calendar", "calendario", "mi calendario"),
        "shortcuts": ("google calendar",),
        "web_url": "https://calendar.google.com",
    },
    {
        "display": "GitHub",
        "aliases": ("github", "git hub"),
        "shortcuts": ("github",),
        "web_url": "https://github.com",
    },
    {
        "display": "ChatGPT",
        "aliases": ("chatgpt", "chat gpt"),
        "shortcuts": ("chatgpt",),
        "web_url": "https://chatgpt.com",
    },
    {
        "display": "Gemini",
        "aliases": ("gemini",),
        "shortcuts": ("gemini",),
        "web_url": "https://gemini.google.com",
    },
    {
        "display": "Google Chrome",
        "aliases": ("chrome", "google chrome", "navegador"),
        "shortcuts": ("google chrome",),
        "exe": ("chrome.exe",),
    },
    {
        "display": "Microsoft Edge",
        "aliases": ("edge", "microsoft edge"),
        "shortcuts": ("microsoft edge",),
        "exe": ("msedge.exe",),
    },
    {
        "display": "Visual Studio Code",
        "aliases": ("visual studio code", "vs code", "vscode", "code"),
        "shortcuts": ("visual studio code",),
        "exe": ("code.cmd", "code.exe"),
    },
    {
        "display": "Calculadora",
        "aliases": ("calculadora", "calc"),
        "exe": ("calc.exe",),
    },
    {
        "display": "Bloc de notas",
        "aliases": ("bloc de notas", "notepad", "notas"),
        "exe": ("notepad.exe",),
    },
    {
        "display": "Terminal",
        "aliases": ("terminal", "consola", "powershell", "cmd"),
        "exe": ("wt.exe", "powershell.exe"),
    },
    {
        "display": "Explorador de archivos",
        "aliases": ("explorador", "explorador de archivos", "archivos", "mis archivos", "carpetas"),
        "exe": ("explorer.exe",),
    },
    {
        "display": "Configuración de Windows",
        "aliases": ("configuracion de windows", "ajustes de windows"),
        "uri": "ms-settings:",
    },
    {
        "display": "Word",
        "aliases": ("word", "microsoft word"),
        "shortcuts": ("word",),
    },
    {
        "display": "Excel",
        "aliases": ("excel", "microsoft excel"),
        "shortcuts": ("excel",),
    },
    {
        "display": "PowerPoint",
        "aliases": ("powerpoint", "power point", "microsoft powerpoint"),
        "shortcuts": ("powerpoint",),
    },
    {
        "display": "FreeCAD",
        "aliases": ("freecad", "free cad"),
        "shortcuts": ("freecad",),
    },
    {
        "display": "AutoCAD",
        "aliases": ("autocad", "auto cad"),
        "shortcuts": ("autocad 2027 - english", "autocad"),
    },
    {
        "display": "DaVinci Resolve",
        "aliases": ("davinci resolve", "davinci", "resolve"),
        "shortcuts": ("davinci resolve",),
    },
    {
        "display": "UltiMaker Cura",
        "aliases": ("ultimaker cura", "cura"),
        "shortcuts": ("ultimaker cura",),
    },
    {
        "display": "Wireshark",
        "aliases": ("wireshark",),
        "shortcuts": ("wireshark",),
    },
    {
        "display": "Audacity",
        "aliases": ("audacity",),
        "shortcuts": ("audacity",),
    },
    {
        "display": "AmpliTube 5",
        "aliases": ("amplitube", "amplitube 5"),
        "shortcuts": ("amplitube 5", "amplitube"),
    },
    {
        "display": "Escenario Guitarra",
        "aliases": ("escenario guitarra", "escenario", "consola guitarra"),
        "shortcuts": ("escenario guitarra",),
    },
    {
        "display": "Cantar con Diadema",
        "aliases": ("cantar con diadema", "diadema", "cantar"),
        "shortcuts": ("cantar con diadema",),
    },
    {
        "display": "Arduino IDE",
        "aliases": ("arduino", "arduino ide"),
        "shortcuts": ("arduino ide", "arduino"),
    },
    {
        "display": "Cisco Packet Tracer",
        "aliases": ("packet tracer", "cisco packet tracer"),
        "shortcuts": ("cisco packet tracer", "packet tracer"),
    },
)

_IGNORE_SHORTCUT_WORDS = (
    "uninstall",
    "desinstalar",
    "help",
    "ayuda",
    "documentation",
    "reset",
    "migrate",
    "export",
    "import",
    "attach",
    "manual",
)

_SHORTCUT_CACHE: dict[str, Any] = {"ts": 0.0, "map": {}}


def find_chromium_browser() -> Path | None:
    for cand in _BROWSER_CANDIDATES:
        if str(cand) and cand.is_file():
            return cand
    for exe in ("chrome.exe", "msedge.exe", "brave.exe"):
        found = shutil.which(exe)
        if found:
            return Path(found)
    return None


def _scan_shortcuts(force: bool = False) -> dict[str, Path]:
    now = time.time()
    if not force and _SHORTCUT_CACHE["map"] and (now - float(_SHORTCUT_CACHE["ts"])) < 60.0:
        return dict(_SHORTCUT_CACHE["map"])

    roots = [
        Path(os.environ.get("APPDATA", "")) / "Microsoft" / "Windows" / "Start Menu" / "Programs",
        Path(os.environ.get("PROGRAMDATA", r"C:\ProgramData")) / "Microsoft" / "Windows" / "Start Menu" / "Programs",
        Path.home() / "Desktop",
    ]
    found: dict[str, Path] = {}
    for root in roots:
        if not root.exists():
            continue
        try:
            for lnk in root.rglob("*.lnk"):
                norm_name = normalize_app_text(lnk.stem)
                if not norm_name or any(bad in norm_name for bad in _IGNORE_SHORTCUT_WORDS):
                    continue
                # Keep first clean hit (Start Menu User -> ProgramData -> Desktop), skip numbered "(1)" copies
                if norm_name not in found and not re.search(r"\b\d+$", lnk.stem) or norm_name not in found:
                    found[norm_name] = lnk
        except Exception:
            continue

    _SHORTCUT_CACHE["ts"] = now
    _SHORTCUT_CACHE["map"] = found
    return dict(found)


def _is_uwp_installed(family_name: str) -> bool:
    if not family_name:
        return False
    pkg_dir = Path(os.environ.get("LOCALAPPDATA", "")) / "Packages" / family_name
    return pkg_dir.exists()


def _find_exe(names: tuple[str, ...]) -> str | None:
    for name in names:
        hit = shutil.which(name)
        if hit:
            return hit
        for cand in _BROWSER_CANDIDATES:
            if cand.name.lower() == name.lower() and cand.is_file():
                return str(cand)
    return None


def _find_catalog_entry(norm_query: str) -> dict[str, Any] | None:
    if not norm_query:
        return None
    for entry in APP_CATALOG:
        if norm_query in entry.get("aliases", ()):
            return entry
    return None


_MUSICA_RESOLVER_PATH = (
    Path.home() / ".gemini" / "config" / "skills" / "musica" / "scripts" / "resolve_rock_playlist.py"
)


def _load_musica_resolver() -> Any | None:
    sys_modules_key = "daniel_musica_resolver"
    cached = sys.modules.get(sys_modules_key)
    if cached is not None:
        return cached
    if not _MUSICA_RESOLVER_PATH.is_file():
        return None
    spec = importlib.util.spec_from_file_location(sys_modules_key, _MUSICA_RESOLVER_PATH)
    if spec is None or spec.loader is None:
        return None
    module = importlib.util.module_from_spec(spec)
    sys.modules[sys_modules_key] = module
    spec.loader.exec_module(module)
    return module


_ESCENARIO_ROOT = Path.home() / ".gemini" / "antigravity" / "scratch" / "escenario_guitarra"
_ESCENARIO_APP_PATH = _ESCENARIO_ROOT / "app.py"
_AMPLITUBE_EXE_PATH = Path(r"C:\Program Files\IK Multimedia\AmpliTube 5\AmpliTube 5.exe")
_GUITAR_CONVO_TITLE = "AmpliTube Chocolate Pedal Connection Fix"


def _resolve_stage_pythonw() -> str:
    candidates = (
        Path.home() / "AppData" / "Local" / "Programs" / "Python" / "Python313" / "pythonw.exe",
        Path.home() / "AppData" / "Local" / "Python" / "pythoncore-3.14-64" / "pythonw.exe",
        Path(sys.executable).with_name("pythonw.exe"),
    )
    for cand in candidates:
        if cand.is_file():
            return str(cand)
    which_pw = shutil.which("pythonw")
    return which_pw or sys.executable


def _load_escenario_fast_boot() -> Any | None:
    if not _ESCENARIO_ROOT.exists():
        return None
    if str(_ESCENARIO_ROOT) not in sys.path:
        sys.path.insert(0, str(_ESCENARIO_ROOT))
    try:
        import core.fast_boot as fb  # type: ignore[import-not-found]

        return fb
    except Exception:
        return None


def _resolve_daniel_guitar_mode_spec() -> dict[str, Any] | None:
    if not _ESCENARIO_APP_PATH.is_file():
        return None
    return {
        "display": "Modo Guitarra",
        "kind": "daniel_guitar_mode",
        "target": _resolve_stage_pythonw(),
        "args": [str(_ESCENARIO_APP_PATH)],
        "escenario_app": str(_ESCENARIO_APP_PATH),
        "pythonw_exe": _resolve_stage_pythonw(),
        "amplitube_exe": str(_AMPLITUBE_EXE_PATH),
    }


def _sync_antigravity_and_warm_tile_bg(esc_hwnd: int) -> None:
    """Keep Antigravity minimized off AmpliTube pedals and ensure warm Escenario tiling."""
    import ctypes

    try:
        from backend.antigravity_bridge import (
            _get_window_title,
            find_antigravity_window,
            open_conversation_in_antigravity,
        )

        agy_hwnd = find_antigravity_window()
        if agy_hwnd:
            user32 = ctypes.windll.user32
            if not user32.IsIconic(agy_hwnd):
                user32.ShowWindow(agy_hwnd, 6)  # SW_MINIMIZE
                time.sleep(0.18)
            title = _get_window_title(agy_hwnd).lower()
            is_miguel2 = os.environ.get("COMPUTERNAME", "").strip().upper() == "MIGUEL2"
            if is_miguel2 and "amplitube chocolate" not in title:
                open_conversation_in_antigravity(_GUITAR_CONVO_TITLE, focus=False)
                agy_after = find_antigravity_window()
                if agy_after and not user32.IsIconic(agy_after):
                    user32.ShowWindow(agy_after, 6)
    except Exception:
        pass

    if esc_hwnd:
        fb = _load_escenario_fast_boot()
        if fb is not None:
            from integrations.window_layout import find_window_by_title_substring, tile_with_amplitube  # type: ignore[import-not-found]

            deadline = time.monotonic() + 25.0
            while time.monotonic() < deadline:
                if find_window_by_title_substring(
                    "amplitube 5",
                    min_width=fb.AMP_MIN_MAIN_WIDTH,
                    min_height=fb.AMP_MIN_MAIN_HEIGHT,
                ):
                    tile_with_amplitube(esc_hwnd, minimize_cantar=True)
                    time.sleep(1.0)
                    tile_with_amplitube(esc_hwnd, minimize_cantar=True)
                    break
                time.sleep(0.45)


def _launch_daniel_guitar_mode(
    spec: dict[str, Any],
    close_cantar_fn: Callable[[], Any] | None = None,
    prepare_amp_fn: Callable[[], Any] | None = None,
    is_escenario_open_fn: Callable[[], int] | None = None,
    focus_hwnd_fn: Callable[[int], Any] | None = None,
    signal_tile_fn: Callable[[int], Any] | None = None,
    popen_fn: Callable[..., Any] = subprocess.Popen,
    background_sync_fn: Callable[[], Any] | None = None,
) -> dict[str, Any]:
    """Launch AmpliTube 5 and Escenario Guitarra immediately in parallel without blocking."""
    fb = _load_escenario_fast_boot()

    if close_cantar_fn is not None:
        close_cantar_fn()
    elif fb is not None:
        fb.close_standalone_cantar_fast()

    if prepare_amp_fn is not None:
        prepare_amp_fn()
    elif fb is not None:
        fb.prepare_and_launch_amplitube_if_needed()
    elif _AMPLITUBE_EXE_PATH.is_file():
        popen_fn([str(_AMPLITUBE_EXE_PATH)], cwd=str(_AMPLITUBE_EXE_PATH.parent), close_fds=True)

    if is_escenario_open_fn is not None:
        esc_hwnd = int(is_escenario_open_fn() or 0)
    elif fb is not None:
        import ctypes

        esc_hwnd = int(ctypes.windll.user32.FindWindowW(None, fb.WINDOW_TITLE) or 0)
    else:
        esc_hwnd = 0

    if esc_hwnd:
        if focus_hwnd_fn is not None:
            focus_hwnd_fn(esc_hwnd)
        elif fb is not None:
            from integrations.window_layout import restore_and_focus_window  # type: ignore[import-not-found]

            restore_and_focus_window(esc_hwnd)

        if signal_tile_fn is not None:
            signal_tile_fn(esc_hwnd)
        elif fb is not None:
            from integrations.window_layout import find_window_by_title_substring, tile_with_amplitube  # type: ignore[import-not-found]

            if find_window_by_title_substring(
                "amplitube 5",
                min_width=fb.AMP_MIN_MAIN_WIDTH,
                min_height=fb.AMP_MIN_MAIN_HEIGHT,
            ):
                tile_with_amplitube(esc_hwnd, minimize_cantar=True)
            fb.request_running_stage_tile()
    else:
        esc_app = str(spec["escenario_app"])
        popen_fn(
            [str(spec["pythonw_exe"]), esc_app],
            cwd=str(Path(esc_app).parent),
            close_fds=True,
        )

    if background_sync_fn is not None:
        background_sync_fn()
    else:
        threading.Thread(
            target=_sync_antigravity_and_warm_tile_bg,
            args=(esc_hwnd,),
            daemon=True,
        ).start()

    return {
        "ok": True,
        "display": spec["display"],
        "kind": "daniel_guitar_mode",
        "message": "Abriendo tu modo guitarra con AmpliTube 5 y Escenario Guitarra",
    }


def _resolve_daniel_music_spec(search_query: str = "") -> dict[str, Any] | None:
    try:
        resolver = _load_musica_resolver()
    except Exception:
        return None
    if resolver is None or not resolver.has_daniel_chrome_profile():
        return None
    chrome_exe = resolver.resolve_chrome_executable()
    if not chrome_exe or not Path(chrome_exe).is_file():
        browser = find_chromium_browser()
        if browser is None:
            return None
        chrome_exe = str(browser)
    return {
        "display": "YouTube Rock (Daniel)",
        "kind": "daniel_youtube_rock",
        "target": chrome_exe,
        "args": [],
        "search_query": search_query,
    }


def _launch_daniel_youtube_rock(spec: dict[str, Any]) -> dict[str, Any]:
    resolver = _load_musica_resolver()
    if resolver is None:
        return {"ok": False, "error": "No encontré el selector de listas de rock."}
    res = resolver.resolve_rock_selection(
        query=str(spec.get("search_query") or ""),
        fetcher=lambda u: resolver.fetch_html(u, timeout_sec=3.0),
    )
    subprocess.Popen(
        [res["chrome_executable"], f"--profile-directory={res['profile_dir']}", res["url"]],
        close_fds=True,
    )
    return {
        "ok": True,
        "display": spec["display"],
        "kind": "daniel_youtube_rock",
        "message": "Abriendo YouTube en tu Chrome de Daniel con música de rock",
    }


_BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


def _fetch_html(url: str, timeout_sec: float = 3.5) -> str:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": _BROWSER_UA,
            "Accept-Language": "es-ES,es;q=0.9,en;q=0.8",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
        return resp.read().decode("utf-8", errors="ignore")


def _decode_ytm_search_json(html: str) -> dict[str, Any] | None:
    match = re.search(r"initialData\.push\(\{path:\s*'\\/search'.*?data:\s*'((?:\\.|[^'\\])*)'\}\)", html)
    if not match:
        return None
    try:
        escaped = re.sub(r"\\x([0-9a-fA-F]{2})", r"\\u00\1", match.group(1).replace("\\'", "'").replace('"', '\\"'))
        inner = json.loads(f'"{escaped}"')
        parsed = json.loads(inner)
        return parsed if isinstance(parsed, dict) else None
    except Exception:
        return None


def _decode_yt_initial_data(html: str) -> dict[str, Any] | None:
    marker = "var ytInitialData = "
    pos = html.find(marker)
    if pos == -1:
        return None
    try:
        parsed, _ = json.JSONDecoder().raw_decode(html, pos + len(marker))
        return parsed if isinstance(parsed, dict) else None
    except Exception:
        return None


def _collect_media_endpoints(data: dict[str, Any]) -> list[tuple[str, str | None, str | None]]:
    found: list[tuple[str, str | None, str | None]] = []

    def walk(node: Any) -> None:
        if len(found) >= 12:
            return
        if isinstance(node, dict):
            we = node.get("watchEndpoint")
            if isinstance(we, dict) and we.get("videoId"):
                found.append(("watch", str(we["videoId"]), str(we.get("playlistId") or "") or None))
                return
            wpe = node.get("watchPlaylistEndpoint")
            if isinstance(wpe, dict) and wpe.get("playlistId"):
                found.append(("playlist", None, str(wpe["playlistId"])))
                return
            vr = node.get("videoRenderer")
            if isinstance(vr, dict) and vr.get("videoId"):
                found.append(("watch", str(vr["videoId"]), None))
                return
            lvm = node.get("lockupViewModel")
            if isinstance(lvm, dict) and lvm.get("contentId"):
                cid = str(lvm["contentId"])
                if len(cid) == 11 and not cid.startswith("PL"):
                    found.append(("watch", cid, None))
                return
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for child in node:
                walk(child)

    walk(data)
    return found


def _first_playlist_video(playlist_id: str, fetcher: Callable[[str], str]) -> str | None:
    try:
        pl_html = fetcher(f"https://www.youtube.com/playlist?list={playlist_id}")
        pl_data = _decode_yt_initial_data(pl_html)
        if not pl_data:
            return None
        for kind, vid, _ in _collect_media_endpoints(pl_data):
            if kind == "watch" and vid:
                return vid
    except Exception:
        return None
    return None


def _pick_watch_url_from_endpoints(
    endpoints: list[tuple[str, str | None, str | None]],
    base_host: str,
    radio_prefix: str,
    fetcher: Callable[[str], str],
) -> str | None:
    for kind, vid, pid in endpoints:
        if kind == "playlist" and pid and not pid.startswith("RDAT"):
            first_vid = _first_playlist_video(pid, fetcher)
            if first_vid:
                return f"{base_host}/watch?v={first_vid}&list={pid}"
        if kind == "watch" and vid:
            list_id = pid or f"{radio_prefix}{vid}"
            return f"{base_host}/watch?v={vid}&list={list_id}"
    return None


def _resolve_media_autoplay_url(
    search_query: str,
    service: str = "youtube_music",
    fetcher: Callable[[str], str] = _fetch_html,
) -> str:
    """Resolve a direct watch?v=...&list=... URL so YouTube / YouTube Music starts playing immediately."""
    clean_q = (search_query or "").strip() or "Rock clásico en español e inglés"
    encoded_q = urllib.parse.quote_plus(clean_q)
    is_ytm = service == "youtube_music"
    base_host = "https://music.youtube.com" if is_ytm else "https://www.youtube.com"
    radio_prefix = "RDAMVM" if is_ytm else "RD"
    fallback_url = (
        f"https://music.youtube.com/search?q={encoded_q}"
        if is_ytm
        else f"https://www.youtube.com/results?search_query={encoded_q}"
    )

    if is_ytm:
        try:
            ytm_data = _decode_ytm_search_json(fetcher(f"https://music.youtube.com/search?q={encoded_q}"))
            if ytm_data:
                picked = _pick_watch_url_from_endpoints(
                    _collect_media_endpoints(ytm_data), base_host, radio_prefix, fetcher
                )
                if picked:
                    return picked
        except Exception:
            pass

    try:
        yt_data = _decode_yt_initial_data(fetcher(f"https://www.youtube.com/results?search_query={encoded_q}"))
        if yt_data:
            picked = _pick_watch_url_from_endpoints(
                _collect_media_endpoints(yt_data), base_host, radio_prefix, fetcher
            )
            if picked:
                return picked
    except Exception:
        pass

    return fallback_url


def resolve_app(app_query: str, search_query: str = "", auto_play: bool = False) -> dict[str, Any] | None:
    """Resolve an app name + optional search query into a standalone launcher spec (never Antigravity internal)."""
    norm_q = normalize_app_text(app_query)
    if not norm_q or len(norm_q) < 2:
        return None

    clean_search = (search_query or "").strip()
    if norm_q in ("modo_guitarra", "modo guitarra", "modo tocar guitarra", "sesion de guitarra", "sesion guitarra"):
        guitar_spec = _resolve_daniel_guitar_mode_spec()
        if guitar_spec is not None:
            return guitar_spec
    if norm_q in ("musica_daniel", "musica daniel", "rock daniel"):
        daniel_spec = _resolve_daniel_music_spec(clean_search)
        if daniel_spec is not None:
            return daniel_spec
        norm_q = "youtube music"
        clean_search = ""
        auto_play = True

    shortcuts = _scan_shortcuts()
    browser = find_chromium_browser()
    entry = _find_catalog_entry(norm_q)

    if entry is not None:
        display = str(entry["display"])
        if auto_play and display in ("YouTube Music", "YouTube") and browser is not None:
            service = "youtube_music" if display == "YouTube Music" else "youtube"
            label = f"{display}: {clean_search[:32]}" if clean_search else display
            return {
                "display": label,
                "kind": f"{service}_autoplay",
                "target": str(browser),
                "args": [],
                "search_query": clean_search,
                "service": service,
            }
        if clean_search and entry.get("search_url") and browser is not None:
            url = str(entry["search_url"]).format(q=urllib.parse.quote_plus(clean_search))
            return {
                "display": f"{display}: {clean_search[:32]}",
                "kind": "chrome_app",
                "target": str(browser),
                "args": [f"--app={url}"],
            }

        for sc_name in entry.get("shortcuts", ()):
            if sc_name in shortcuts:
                return {
                    "display": display,
                    "kind": "shortcut",
                    "target": str(shortcuts[sc_name]),
                    "args": [],
                }

        uwp_fam = str(entry.get("uwp_family") or "")
        uwp_id = str(entry.get("uwp_id") or "")
        if uwp_id and _is_uwp_installed(uwp_fam):
            return {
                "display": display,
                "kind": "uwp",
                "target": f"shell:AppsFolder\\{uwp_id}",
                "args": [],
            }

        exes = entry.get("exe") or ()
        exe_hit = _find_exe(tuple(exes))
        if exe_hit:
            return {
                "display": display,
                "kind": "exe",
                "target": exe_hit,
                "args": [],
            }

        if entry.get("uri"):
            return {
                "display": display,
                "kind": "uri",
                "target": str(entry["uri"]),
                "args": [],
            }

        web_url = str(entry.get("web_url") or "")
        if web_url:
            if browser is not None:
                return {
                    "display": display,
                    "kind": "chrome_app",
                    "target": str(browser),
                    "args": [f"--app={web_url}"],
                }
            return {
                "display": display,
                "kind": "uri",
                "target": web_url,
                "args": [],
            }
        return None

    # Fallback: match exact Start Menu / Desktop shortcut (len >= 3 so noise words never match)
    if len(norm_q) >= 3 and norm_q in shortcuts:
        lnk = shortcuts[norm_q]
        return {
            "display": lnk.stem,
            "kind": "shortcut",
            "target": str(lnk),
            "args": [],
        }
    return None


def launch_local_app(app_query: str, search_query: str = "", auto_play: bool = False) -> dict[str, Any]:
    """Launch the resolved application in its own standalone window (never inside Antigravity)."""
    spec = resolve_app(app_query, search_query=search_query, auto_play=auto_play)
    if spec is None:
        return {"ok": False, "error": f"No encontré la aplicación «{app_query}»."}

    kind = spec["kind"]
    target = spec["target"]
    args = spec.get("args") or []
    display = spec["display"]

    try:
        if kind == "daniel_guitar_mode":
            return _launch_daniel_guitar_mode(spec)
        if kind == "daniel_youtube_rock":
            return _launch_daniel_youtube_rock(spec)
        if kind in ("youtube_music_autoplay", "youtube_autoplay"):
            url = _resolve_media_autoplay_url(
                str(spec.get("search_query") or ""),
                service=str(spec.get("service") or "youtube_music"),
            )
            subprocess.Popen([target, f"--app={url}"], close_fds=True)
            return {
                "ok": True,
                "display": display,
                "kind": kind,
                "message": f"Reproduciendo {display}",
            }
        if kind in ("shortcut", "uri"):
            os.startfile(target)
        elif kind == "uwp":
            subprocess.Popen(["explorer.exe", target], close_fds=True)
        else:
            subprocess.Popen([target, *args], close_fds=True)
        return {
            "ok": True,
            "display": display,
            "kind": kind,
            "message": f"Abriendo {display}",
        }
    except Exception as exc:
        return {"ok": False, "error": f"No pude abrir {display}: {exc}"}
