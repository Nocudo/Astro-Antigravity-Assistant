"""Standalone local app & PWA launcher (opens native windows or Chrome --app windows, never inside Antigravity)."""

from __future__ import annotations

import importlib.util
import os
import re
import shutil
import subprocess
import time
import unicodedata
import urllib.parse
from pathlib import Path
from typing import Any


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
    import sys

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


def resolve_app(app_query: str, search_query: str = "") -> dict[str, Any] | None:
    """Resolve an app name + optional search query into a standalone launcher spec (never Antigravity internal)."""
    norm_q = normalize_app_text(app_query)
    if not norm_q or len(norm_q) < 2:
        return None

    clean_search = (search_query or "").strip()
    if norm_q in ("musica_daniel", "musica daniel", "rock daniel"):
        daniel_spec = _resolve_daniel_music_spec(clean_search)
        if daniel_spec is not None:
            return daniel_spec
        norm_q = "youtube music"
        clean_search = ""

    shortcuts = _scan_shortcuts()
    browser = find_chromium_browser()
    entry = _find_catalog_entry(norm_q)

    if entry is not None:
        display = str(entry["display"])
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


def launch_local_app(app_query: str, search_query: str = "") -> dict[str, Any]:
    """Launch the resolved application in its own standalone window (never inside Antigravity)."""
    spec = resolve_app(app_query, search_query=search_query)
    if spec is None:
        return {"ok": False, "error": f"No encontré la aplicación «{app_query}»."}

    kind = spec["kind"]
    target = spec["target"]
    args = spec.get("args") or []
    display = spec["display"]

    try:
        if kind == "daniel_youtube_rock":
            return _launch_daniel_youtube_rock(spec)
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
