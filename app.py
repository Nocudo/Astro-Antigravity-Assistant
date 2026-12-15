"""Antigravity Desktop Assistant — Ultra-fast Win32 orb & minimalist HUD for Antigravity Desktop."""

from __future__ import annotations

import argparse
import ctypes
import ctypes.wintypes as wt
import hashlib
import json
import logging
import os
import site
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

# Ensure project root and local .venv site-packages (including .pth & pywin32 DLLs) are loaded cleanly
PROJECT_ROOT = Path(__file__).resolve().parent
VENV_SITE = PROJECT_ROOT / ".venv" / "Lib" / "site-packages"
if VENV_SITE.exists():
    site.addsitedir(str(VENV_SITE))
    _pywin32_sys32 = VENV_SITE / "pywin32_system32"
    if _pywin32_sys32.exists():
        try:
            os.add_dll_directory(str(_pywin32_sys32))
        except Exception:
            pass
        os.environ["PATH"] = str(_pywin32_sys32) + os.pathsep + os.environ.get("PATH", "")
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

APP_USER_MODEL_ID = "Nocudo.AntigravityAssistant.1"
try:
    ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_USER_MODEL_ID)
except Exception:
    pass

from PIL import Image
import psutil
import pystray
import webview

from backend.antigravity_bridge import open_conversation_in_antigravity, send_prompt_to_antigravity
from backend.app_launcher import launch_local_app
from backend.assets_gen import ensure_assets
from backend.audio_input import VoiceDictationEngine
from backend.config import APP_DISPLAY_NAME, ConfigManager, get_config_dir
from backend.monitor import AntigravityMonitor
from backend.notifier import AlertNotifier
from backend.startup import (
    GlobalHotkeyListener,
    SingleInstanceGuard,
    focus_existing_assistant_window,
    is_startup_enabled,
    set_startup_enabled,
    write_startup_launcher,
)
from backend.tts import SpeechSynthesizer
from backend.updater import check_and_install_update, spawn_updated_instance
from backend.version import APP_VERSION
from backend.voice_commands import build_spoken_status, parse_voice_command
from backend.wake_assistant import WakeWordAssistant, ensure_vosk_model, is_vosk_model_ready

logging.basicConfig(
    filename=str(get_config_dir() / "assistant.log"),
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    encoding="utf-8",
)
LOG = logging.getLogger("antigravity_assistant")


def _log_unhandled_exception(exc_type, exc_val, exc_tb):
    if issubclass(exc_type, KeyboardInterrupt):
        return
    LOG.critical("Unhandled fatal exception in Astro", exc_info=(exc_type, exc_val, exc_tb))


sys.excepthook = _log_unhandled_exception

# Logical pixel sizes (pywebview create_window uses logical pixels; Win32 uses physical pixels)
ORB_LOGICAL = 58
DEFAULT_W_LOGICAL = 344
DEFAULT_H_LOGICAL = 480

# Win32 SetWindowPos flags
HWND_TOPMOST = -1
HWND_NOTOPMOST = -2
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOZORDER = 0x0004
SWP_NOACTIVATE = 0x0010
SWP_FRAMECHANGED = 0x0020
SWP_SHOWWINDOW = 0x0040


def _get_physical_work_area() -> tuple[int, int, int, int]:
    """Return usable primary monitor work area in physical pixels."""
    user32 = ctypes.windll.user32
    # Get primary monitor handle (MONITOR_DEFAULTTOPRIMARY = 1)
    pt = wt.POINT(0, 0)
    hmon = user32.MonitorFromPoint(pt, 1)

    class MONITORINFO(ctypes.Structure):
        _fields_ = [
            ("cbSize", wt.DWORD),
            ("rcMonitor", wt.RECT),
            ("rcWork", wt.RECT),
            ("dwFlags", wt.DWORD),
        ]

    mi = MONITORINFO()
    mi.cbSize = ctypes.sizeof(MONITORINFO)
    if hmon and user32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
        r = mi.rcWork
        if (r.right - r.left) > 300:
            return r.left, r.top, r.right, r.bottom

    rect = wt.RECT()
    if user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(rect), 0) and (rect.right - rect.left) > 300:
        return rect.left, rect.top, rect.right, rect.bottom
    return 0, 0, 1920, 1020


def _find_own_main_hwnd() -> int | None:
    """Locate our own pywebview top-level window HWND via pure Win32."""
    my_pid = os.getpid()
    user32 = ctypes.windll.user32
    found: list[int] = []
    WNDENUMPROC = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)

    def _cb(hwnd: int, _lp: int) -> bool:
        pid = wt.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value == my_pid and user32.IsWindowVisible(hwnd):
            length = user32.GetWindowTextLengthW(hwnd)
            if length > 0:
                buf = ctypes.create_unicode_buffer(length + 1)
                user32.GetWindowTextW(hwnd, buf, length + 1)
                if APP_DISPLAY_NAME.lower() in buf.value.lower():
                    found.append(hwnd)
                    return False
        return True

    user32.EnumWindows(WNDENUMPROC(_cb), 0)
    return found[0] if found else None


def _get_hwnd_scale(hwnd: int | None) -> float:
    if hwnd:
        try:
            dpi = ctypes.windll.user32.GetDpiForWindow(wt.HWND(hwnd))
            if dpi and dpi >= 72:
                return float(dpi) / 96.0
        except Exception:
            pass
    return 1.25


def _get_hwnd_rect(hwnd: int | None) -> tuple[int, int, int, int] | None:
    """Return (x, y, width, height) in physical pixels via Win32 GetWindowRect."""
    if not hwnd:
        return None
    rect = wt.RECT()
    if ctypes.windll.user32.GetWindowRect(wt.HWND(hwnd), ctypes.byref(rect)):
        return rect.left, rect.top, max(1, rect.right - rect.left), max(1, rect.bottom - rect.top)
    return None


def _apply_win11_rounded_corners(hwnd: int | None) -> None:
    """Apply crisp Windows 11 DWM rounded corners (DWMWA_WINDOW_CORNER_PREFERENCE = 33, DWMWCP_ROUND = 2)."""
    if not hwnd:
        return
    try:
        pref = ctypes.c_int(2)
        ctypes.windll.dwmapi.DwmSetWindowAttribute(
            wt.HWND(hwnd),
            wt.DWORD(33),
            ctypes.byref(pref),
            ctypes.sizeof(pref),
        )
    except Exception:
        pass


_CACHED_HICONS: list[int] = []


def _apply_window_icon_and_aumid(hwnd: int | None, ico_path: Path, window_obj: Any = None) -> None:
    """Set Win32 WM_SETICON, Window Class Icon, WinForms Form.Icon, and Shell IPropertyStore AUMID on HWND."""
    if not hwnd or not ico_path.exists():
        return
    ico_str = str(ico_path.resolve())
    user32 = ctypes.windll.user32

    # 1. Set WinForms Form.Icon directly if available
    if window_obj is not None:
        try:
            import System.Drawing  # type: ignore

            native_form = getattr(window_obj, "native", None)
            if native_form is not None:
                native_form.Icon = System.Drawing.Icon(ico_str)
        except Exception:
            pass

    # 2. Load Win32 HICON handles (big 64x64 + small 16x16) and apply via WM_SETICON + SetClassLongPtrW
    try:
        IMAGE_ICON = 1
        LR_LOADFROMFILE = 0x0010
        WM_SETICON = 0x0080
        ICON_SMALL = 0
        ICON_BIG = 1
        GCLP_HICON = -14
        GCLP_HICONSM = -34

        user32.LoadImageW.argtypes = [wt.HINSTANCE, wt.LPCWSTR, wt.UINT, ctypes.c_int, ctypes.c_int, wt.UINT]
        user32.LoadImageW.restype = wt.HANDLE
        hicon_big = user32.LoadImageW(None, ico_str, IMAGE_ICON, 64, 64, LR_LOADFROMFILE)
        hicon_sm = user32.LoadImageW(None, ico_str, IMAGE_ICON, 16, 16, LR_LOADFROMFILE)
        if hicon_big:
            _CACHED_HICONS.append(hicon_big)
            user32.SendMessageW(wt.HWND(hwnd), WM_SETICON, ICON_BIG, hicon_big)
            try:
                user32.SetClassLongPtrW(wt.HWND(hwnd), GCLP_HICON, hicon_big)
            except Exception:
                pass
        if hicon_sm:
            _CACHED_HICONS.append(hicon_sm)
            user32.SendMessageW(wt.HWND(hwnd), WM_SETICON, ICON_SMALL, hicon_sm)
            try:
                user32.SetClassLongPtrW(wt.HWND(hwnd), GCLP_HICONSM, hicon_sm)
            except Exception:
                pass
    except Exception:
        pass

    # 3. Stamp HWND IPropertyStore with exact AppUserModelID and Relaunch properties so Windows 11 merges Taskbar icons
    try:
        import pythoncom
        from win32com.propsys import propsys, pscon

        try:
            pythoncom.CoInitialize()
        except Exception:
            pass

        real_pyw = Path(sys.executable).resolve()
        if real_pyw.name.lower() == "python.exe":
            sib = real_pyw.with_name("pythonw.exe")
            if sib.exists():
                real_pyw = sib
        app_py = (PROJECT_ROOT / "app.py").resolve()
        relaunch_cmd = f'"{real_pyw}" "{app_py}"'

        store = propsys.SHGetPropertyStoreForWindow(hwnd, propsys.IID_IPropertyStore)
        store.SetValue(
            pscon.PKEY_AppUserModel_ID,
            propsys.PROPVARIANTType(APP_USER_MODEL_ID, pythoncom.VT_LPWSTR),
        )
        store.SetValue(
            pscon.PKEY_AppUserModel_RelaunchCommand,
            propsys.PROPVARIANTType(relaunch_cmd, pythoncom.VT_LPWSTR),
        )
        store.SetValue(
            pscon.PKEY_AppUserModel_RelaunchDisplayNameResource,
            propsys.PROPVARIANTType(APP_DISPLAY_NAME, pythoncom.VT_LPWSTR),
        )
        store.SetValue(
            pscon.PKEY_AppUserModel_RelaunchIconResource,
            propsys.PROPVARIANTType(f"{ico_str},0", pythoncom.VT_LPWSTR),
        )
        store.Commit()
        del store
    except Exception as exc:
        LOG.warning("Failed to set HWND IPropertyStore AUMID: %s", exc)


def sync_shortcuts_aumid_and_icon(ico_path: Path) -> None:
    """Ensure local Antigravity Assistant.lnk points directly to real pythonw.exe with matching AUMID & icon.

    Note: Never modify Windows' internal User Pinned\\TaskBar folder directly, as Explorer caches Taskband
    binary entries in the registry and in-place edits invalidate the pinned item.
    """
    try:
        import pythoncom
        import win32com.client
        from win32com.propsys import propsys, pscon
        from win32com.shell import shell, shellcon

        try:
            pythoncom.CoInitialize()
        except Exception:
            pass

        real_pyw = Path(sys.executable).resolve()
        if real_pyw.name.lower() == "python.exe":
            sib = real_pyw.with_name("pythonw.exe")
            if sib.exists():
                real_pyw = sib

        app_py = (PROJECT_ROOT / "app.py").resolve()
        ico_str = f"{ico_path.resolve()},0"
        local_lnk = PROJECT_ROOT / "Antigravity Assistant.lnk"

        ws = win32com.client.Dispatch("WScript.Shell")
        sc = ws.CreateShortcut(str(local_lnk))
        sc.TargetPath = str(real_pyw)
        sc.Arguments = f'"{app_py}"'
        sc.WorkingDirectory = str(PROJECT_ROOT)
        sc.IconLocation = ico_str
        sc.WindowStyle = 1
        sc.Description = "Antigravity Assistant"
        sc.Save()

        store = propsys.SHGetPropertyStoreFromParsingName(
            str(local_lnk), None, shellcon.GPS_READWRITE, propsys.IID_IPropertyStore
        )
        store.SetValue(
            pscon.PKEY_AppUserModel_ID,
            propsys.PROPVARIANTType(APP_USER_MODEL_ID, pythoncom.VT_LPWSTR),
        )
        store.Commit()
        del store

        shell.SHChangeNotify(shellcon.SHCNE_UPDATEITEM, shellcon.SHCNF_PATHW, str(local_lnk), None)
    except Exception as exc:
        LOG.warning("sync_shortcuts_aumid_and_icon error: %s", exc)


def _clamp_physical_rect(x: int | None, y: int | None, w: int, h: int) -> tuple[int, int, int, int]:
    wl, wt_y, wr, wb = _get_physical_work_area()
    avail_w = max(240, wr - wl)
    avail_h = max(160, wb - wt_y)
    cw = min(max(48, int(w)), avail_w - 8)
    ch = min(max(48, int(h)), avail_h - 8)
    if x is None or y is None:
        cx = wr - cw - 16
        cy = wt_y + 22
    else:
        cx = max(wl + 4, min(int(x), wr - cw - 4))
        cy = max(wt_y + 4, min(int(y), wb - ch - 4))
    return cx, cy, cw, ch


def _get_own_process_tree_pids() -> set[int]:
    my_pid = os.getpid()
    pids = {my_pid}
    try:
        me = psutil.Process(my_pid)
        for ch in me.children(recursive=True):
            pids.add(ch.pid)
    except Exception:
        pass
    return pids


def _compute_snapshot_hash(snap: dict[str, Any]) -> str:
    parts: list[Any] = [snap.get("summary")]
    for c in (snap.get("conversations") or [])[:40]:
        parts.append(
            (
                c.get("id"),
                c.get("state"),
                c.get("model_phase"),
                c.get("status_badge"),
                c.get("step_count"),
                c.get("activity"),
                c.get("sub_activity"),
                c.get("has_plan"),
                c.get("plan_needs_review"),
                [(s.get("status"), s.get("title")) for s in (c.get("steps") or [])],
                [(a.get("id"), a.get("is_running"), a.get("step_count"), a.get("activity")) for a in (c.get("agents") or [])],
            )
        )
    raw = json.dumps(parts, ensure_ascii=False, separators=(",", ":")).encode("utf-8", errors="ignore")
    return hashlib.md5(raw).hexdigest()


class AssistantApp:
    """Orchestrates the pywebview HUD & Orb using pure Win32 geometry and zero cross-thread CLR calls."""

    def __init__(self) -> None:
        self.assets = ensure_assets(PROJECT_ROOT / "assets")
        sync_shortcuts_aumid_and_icon(self.assets["icon_ico"])
        self.config = ConfigManager()
        self.monitor = AntigravityMonitor(
            include_cli=bool(self.config.get("include_cli_conversations", False))
        )
        self.notifier = AlertNotifier(self.assets)
        self.voice = VoiceDictationEngine()
        # Pre-cache input microphones BEFORE starting CLR/WebView2 so opening Settings is 0ms & crash-free!
        self._cached_audio_devices: list[dict[str, Any]] = self.voice.list_input_devices()
        self.tts = SpeechSynthesizer()
        self.wake = WakeWordAssistant(
            on_command_text=self._handle_wake_command,
            on_play_sound=self._play_wake_sound,
            wake_word=str(self.config.get("wake_word") or "astro"),
            language=str(self.config.get("voice_language") or "es-CO"),
            device_index=self.config.get("audio_device_index"),
            require_prefix=bool(self.config.get("wake_require_prefix", False)),
        )
        self.guard = SingleInstanceGuard()

        self.window: webview.Window | None = None
        self.tray: pystray.Icon | None = None
        self.hotkey = GlobalHotkeyListener(self.toggle_orb_or_show)

        self._hwnd: int | None = None
        self._scale: float = 1.25
        self._lock = threading.Lock()
        self._mode_lock = threading.Lock()
        self._stop_event = threading.Event()
        self._quitting = False
        self._visible = True
        self._ui_loaded = False
        self._modal_open = False
        self._orb_mode = bool(self.config.get("orb_mode", False))
        self._suppress_blur_until: float = 0.0
        self._last_snapshot_hash: str = ""
        self._revision: int = 0
        self._pending_ui_action: dict[str, Any] | None = None
        self._own_pids: set[int] = {os.getpid()}
        self._own_pids_refreshed_at: float = 0.0
        self._update_lock = threading.Lock()
        self._updating = False

        # Physical coordinates cache
        self._panel_rect_phys: tuple[int, int, int, int] | None = None
        self._orb_pos_phys: tuple[int, int] | None = None

        self._snapshot: dict[str, Any] = {
            "timestamp": time.time(),
            "summary": {
                "running_count": 0,
                "attention_count": 0,
                "active_agents": 0,
                "projects_count": 0,
                "conversations_count": 0,
            },
            "projects": [],
            "conversations": [],
            "recent_completions": [],
        }

    def _get_snapshot_copy(self) -> dict[str, Any]:
        with self._lock:
            return dict(self._snapshot)

    # ==================== BACKGROUND MONITOR LOOP ====================
    def _monitor_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                self.monitor.include_cli = bool(self.config.get("include_cli_conversations", False))
                snap, events = self.monitor.poll()
                snap_hash = _compute_snapshot_hash(snap)

                with self._lock:
                    self._snapshot = snap
                    if snap_hash != self._last_snapshot_hash:
                        self._revision += 1
                        self._last_snapshot_hash = snap_hash

                sound_on = bool(self.config.get("sound_enabled", True))
                toast_on = bool(self.config.get("toast_enabled", True))
                notify_att = bool(self.config.get("notify_on_attention", True))

                for ev in events:
                    if ev.get("kind") == "attention" and not notify_att:
                        continue
                    self.notifier.notify_event(ev, sound_enabled=sound_on, toast_enabled=toast_on)
            except Exception as exc:
                LOG.warning("Monitor poll error: %s", exc)

            interval = max(0.45, float(self.config.get("poll_interval_ms", 600)) / 1000.0)
            self._stop_event.wait(interval)

    # ==================== FAST AUTO-COLLAPSE TO ORB ON BLUR (< 65ms) ====================
    def _focus_watch_loop(self) -> None:
        """Polls Win32 foreground window every 45ms and snaps immediately to floating icon orb on unfocus."""
        user32 = ctypes.windll.user32
        blur_since: float | None = None

        while not self._stop_event.is_set():
            try:
                now = time.time()
                if (now - self._own_pids_refreshed_at) > 4.0:
                    self._own_pids = _get_own_process_tree_pids()
                    self._own_pids_refreshed_at = now

                should_watch = (
                    self._ui_loaded
                    and self._hwnd is not None
                    and self._visible
                    and not self._quitting
                    and not self._orb_mode
                    and bool(self.config.get("auto_collapse_on_blur", True))
                    and not self._modal_open
                    and not self.voice.is_recording
                    and not self.wake.is_actively_listening
                    and now >= self._suppress_blur_until
                )

                if not should_watch:
                    blur_since = None
                else:
                    fg = user32.GetForegroundWindow()
                    if fg == self._hwnd:
                        blur_since = None
                    else:
                        fg_pid = wt.DWORD()
                        if fg:
                            user32.GetWindowThreadProcessId(fg, ctypes.byref(fg_pid))
                        if fg and fg_pid.value not in self._own_pids:
                            if blur_since is None:
                                blur_since = now
                            elif (now - blur_since) >= 0.055:
                                blur_since = None
                                self.set_orb_mode(True)
                        else:
                            blur_since = None
            except Exception:
                blur_since = None

            self._stop_event.wait(0.045)

    # ==================== ATOMIC WIN32 ORB <-> PANEL SWITCH ====================
    def _ensure_hwnd(self) -> int | None:
        if not self._hwnd:
            self._hwnd = _find_own_main_hwnd()
            if self._hwnd:
                self._scale = _get_hwnd_scale(self._hwnd)
        return self._hwnd

    def _apply_topmost_win32(self, on_top: bool) -> None:
        hwnd = self._ensure_hwnd()
        if not hwnd:
            return
        z = HWND_TOPMOST if on_top else HWND_NOTOPMOST
        ctypes.windll.user32.SetWindowPos(
            wt.HWND(hwnd),
            wt.HWND(z),
            0,
            0,
            0,
            0,
            SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE,
        )

    def set_orb_mode(self, orb: bool) -> dict[str, Any]:
        """Instant single-call Win32 SetWindowPos switch between 58x58 Orb and 344x480 Panel."""
        with self._mode_lock:
            target_orb = bool(orb)
            hwnd = self._ensure_hwnd()
            scale = self._scale
            orb_px = int(round(ORB_LOGICAL * scale))
            def_w_px = int(round(DEFAULT_W_LOGICAL * scale))
            def_h_px = int(round(DEFAULT_H_LOGICAL * scale))

            cur_rect = _get_hwnd_rect(hwnd)
            if cur_rect:
                cx, cy, cw, ch = cur_rect
                if not self._orb_mode and cw > orb_px + 30:
                    self._panel_rect_phys = (cx, cy, cw, ch)
                    # Anchor orb at the top-right corner of the panel
                    self._orb_pos_phys = (cx + cw - orb_px, cy)
                elif self._orb_mode:
                    self._orb_pos_phys = (cx, cy)

            self._orb_mode = target_orb
            cfg = self.config.set("orb_mode", target_orb)
            on_top = bool(cfg.get("always_on_top", True))
            z_hwnd = HWND_TOPMOST if on_top else HWND_NOTOPMOST

            if hwnd:
                if target_orb:
                    ox, oy = self._orb_pos_phys if self._orb_pos_phys else (None, None)
                    nx, ny, nw, nh = _clamp_physical_rect(ox, oy, orb_px, orb_px)
                    self._orb_pos_phys = (nx, ny)
                    ctypes.windll.user32.SetWindowPos(
                        wt.HWND(hwnd),
                        wt.HWND(z_hwnd),
                        nx,
                        ny,
                        nw,
                        nh,
                        SWP_SHOWWINDOW | SWP_NOACTIVATE,
                    )
                else:
                    self._suppress_blur_until = time.time() + 0.45
                    if self._panel_rect_phys:
                        _, _, pw, ph = self._panel_rect_phys
                    else:
                        pw, ph = def_w_px, def_h_px
                    if self._orb_pos_phys:
                        ox, oy = self._orb_pos_phys
                        px, py = ox + orb_px - pw, oy
                    elif self._panel_rect_phys:
                        px, py = self._panel_rect_phys[0], self._panel_rect_phys[1]
                    else:
                        px, py = None, None

                    nx, ny, nw, nh = _clamp_physical_rect(px, py, pw, ph)
                    self._panel_rect_phys = (nx, ny, nw, nh)
                    ctypes.windll.user32.SetWindowPos(
                        wt.HWND(hwnd),
                        wt.HWND(z_hwnd),
                        nx,
                        ny,
                        nw,
                        nh,
                        SWP_SHOWWINDOW,
                    )
                    focus_existing_assistant_window(APP_DISPLAY_NAME)
                    self._visible = True

            with self._lock:
                self._revision += 1
            return {"ok": True, "orb_mode": self._orb_mode, "config": cfg}

    def show_window(self, expand: bool = True) -> None:
        hwnd = self._ensure_hwnd()
        if not hwnd:
            return
        self._suppress_blur_until = time.time() + 0.5
        ctypes.windll.user32.ShowWindow(wt.HWND(hwnd), 5)  # SW_SHOW
        self._visible = True
        if expand and self._orb_mode:
            self.set_orb_mode(False)
        else:
            self._apply_topmost_win32(bool(self.config.get("always_on_top", True)))
            focus_existing_assistant_window(APP_DISPLAY_NAME)

    def hide_window(self) -> None:
        hwnd = self._ensure_hwnd()
        if not hwnd:
            return
        ctypes.windll.user32.ShowWindow(wt.HWND(hwnd), 0)  # SW_HIDE
        self._visible = False

    def toggle_orb_or_show(self) -> None:
        if not self._visible:
            self.show_window(expand=True)
        elif self._orb_mode:
            self.set_orb_mode(False)
        else:
            self.set_orb_mode(True)

    # ==================== HANDS-FREE WAKE-WORD ROUTING ("ASTRO") ====================
    def _play_wake_sound(self, kind: str) -> None:
        if bool(self.config.get("sound_enabled", True)):
            self.notifier.play_sound(kind)

    def _speak_astro(self, text: str) -> None:
        if not bool(self.config.get("tts_enabled", True)):
            return
        self.wake.mute_for(12.0)
        self.tts.speak(
            text,
            on_start=lambda: self.wake.mute_for(12.0),
            on_end=lambda: self.wake.set_mute_for(0.6),
        )

    def _handle_wake_command(self, raw_text: str) -> None:
        cmd = parse_voice_command(raw_text, wake_word=str(self.config.get("wake_word") or "astro"))
        action = cmd["action"]
        prompt = cmd["prompt"]
        LOG.info("Astro voice command: raw=%r -> action=%s prompt=%r", raw_text, action, prompt)

        if action == "cancel":
            self._play_wake_sound("cancel")
            self.wake.set_transient_message("Cancelado", 2.2)
            return

        if action == "status":
            with self._lock:
                snap = self._snapshot
            summary_txt = build_spoken_status(snap)
            self._play_wake_sound("sent")
            self.wake.set_transient_message(summary_txt, 5.5)
            self._speak_astro(summary_txt)
            return

        if action == "open_plan":
            with self._lock:
                convs = list((self._snapshot or {}).get("conversations") or [])
            best = next((c for c in convs if c.get("has_plan")), convs[0] if convs else None)
            if best:
                self.show_window(expand=True)
                with self._lock:
                    self._pending_ui_action = {"type": "open_plan", "conversation_id": best["id"]}
                    self._revision += 1
                self._play_wake_sound("sent")
                self.wake.set_transient_message(f"Abriendo plan: {best['title'][:36]}", 3.5)
                self._speak_astro("Abriendo el plan")
            else:
                self._play_wake_sound("cancel")
                self.wake.set_transient_message("No hay ningún plan disponible", 3.0)
                self._speak_astro("No encontré un plan abierto.")
            return

        if action == "expand_ui":
            self._play_wake_sound("sent")
            self.show_window(expand=True)
            self.wake.set_transient_message("Astro abierto", 2.2)
            return

        if action == "collapse_ui":
            self._play_wake_sound("sent")
            self.set_orb_mode(True)
            return

        if action == "focus_antigravity":
            self._play_wake_sound("sent")
            res = open_conversation_in_antigravity("")
            self.wake.set_transient_message(res.get("message") or "Antigravity enfocado", 3.0)
            return

        if action == "open_app":
            res = launch_local_app(
                cmd.get("app_query") or "",
                search_query=cmd.get("search_query") or "",
                auto_play=bool(cmd.get("auto_play")),
            )
            LOG.info("Astro local app launch: %s -> %s", cmd.get("display"), res)
            if res.get("ok"):
                self._play_wake_sound("sent")
                msg = str(res.get("message") or f"Abriendo {cmd.get('display')}")
                self.wake.set_transient_message(f"✓ {msg}", 3.5)
                self._speak_astro(msg)
            else:
                self._play_wake_sound("cancel")
                self.wake.set_transient_message(res.get("error") or "No pude abrir la aplicación", 3.5)
            return

        if action == "new_chat":
            if not prompt:
                res = open_conversation_in_antigravity("", new_conversation=True, focus=False)
                LOG.info("Astro bridge result (open new chat): %s", res)
                if res.get("ok"):
                    self._play_wake_sound("sent")
                    self.wake.set_transient_message("Listo para nuevo chat en Antigravity", 3.0)
                else:
                    self._play_wake_sound("cancel")
                    self.wake.set_transient_message(res.get("error") or "No pude abrir nuevo chat", 3.5)
                return
            self._suppress_blur_until = time.time() + 1.4
            res = send_prompt_to_antigravity(
                prompt=prompt,
                new_conversation=True,
                auto_send=bool(self.config.get("wake_auto_send", True)),
            )
            LOG.info("Astro bridge result: %s", res)
            if res.get("ok") and not res.get("fallback_clipboard"):
                self._play_wake_sound("sent")
                self.wake.set_transient_message(f"✓ Nueva conversación en Antigravity: {prompt[:40]}", 4.0)
            else:
                self._play_wake_sound("cancel")
                self.wake.set_transient_message(res.get("error") or "No pude enviar el mensaje", 4.0)
                self._speak_astro("No pude enviar el mensaje a Antigravity.")
            return

        use_new_conv = False if action == "send_current" else bool(self.config.get("wake_new_conversation", True))
        self._suppress_blur_until = time.time() + 1.4
        res = send_prompt_to_antigravity(
            prompt=prompt,
            new_conversation=use_new_conv,
            auto_send=bool(self.config.get("wake_auto_send", True)),
        )
        LOG.info("Astro bridge result: %s", res)
        if res.get("ok") and not res.get("fallback_clipboard"):
            self._play_wake_sound("sent")
            prefix = "✓ Nueva conversación en Antigravity: " if res.get("new_conversation") else "✓ Enviado al chat: "
            self.wake.set_transient_message(f"{prefix}{prompt[:42]}", 4.0)
        else:
            self._play_wake_sound("cancel")
            self.wake.set_transient_message(res.get("error") or "No pude enviar el mensaje", 4.0)
            self._speak_astro("No pude enviar el mensaje a Antigravity.")

    # ==================== SYSTEM TRAY ====================
    def _start_tray(self) -> None:
        try:
            img = Image.open(self.assets["icon_png"])
        except Exception:
            img = Image.new("RGBA", (64, 64), (56, 189, 248, 255))

        def _show(_icon: Any, _item: Any) -> None:
            self.show_window(expand=True)

        def _toggle_orb(_icon: Any, _item: Any) -> None:
            if not self._visible:
                self.show_window(expand=False)
            self.set_orb_mode(not self._orb_mode)

        def _toggle_autoblur(_icon: Any, _item: Any) -> None:
            nxt = not bool(self.config.get("auto_collapse_on_blur", True))
            self.config.set("auto_collapse_on_blur", nxt)
            with self._lock:
                self._revision += 1

        def _toggle_ontop(_icon: Any, _item: Any) -> None:
            nxt = not bool(self.config.get("always_on_top", True))
            self.config.set("always_on_top", nxt)
            self._apply_topmost_win32(nxt)
            with self._lock:
                self._revision += 1

        def _toggle_sound(_icon: Any, _item: Any) -> None:
            nxt = not bool(self.config.get("sound_enabled", True))
            self.config.set("sound_enabled", nxt)
            with self._lock:
                self._revision += 1

        def _toggle_wake(_icon: Any, _item: Any) -> None:
            nxt = not bool(self.config.get("wake_word_enabled", True))
            self.config.set("wake_word_enabled", nxt)
            if nxt:
                self.wake.start()
            else:
                self.wake.stop()
            with self._lock:
                self._revision += 1

        def _toggle_startup(_icon: Any, _item: Any) -> None:
            set_startup_enabled(not is_startup_enabled(), PROJECT_ROOT)
            with self._lock:
                self._revision += 1

        def _open_agy(_icon: Any, _item: Any) -> None:
            threading.Thread(target=open_conversation_in_antigravity, args=("",), daemon=True).start()

        def _check_updates(_icon: Any, _item: Any) -> None:
            self._check_updates_async(manual=True)

        def _quit(_icon: Any, _item: Any) -> None:
            self.shutdown()

        menu = pystray.Menu(
            pystray.MenuItem("Abrir Antigravity Assistant", _show, default=True),
            pystray.MenuItem(
                "Modo icono flotante",
                _toggle_orb,
                checked=lambda _item: self._orb_mode,
            ),
            pystray.MenuItem(
                "Minimizar a icono al desenfocar",
                _toggle_autoblur,
                checked=lambda _item: bool(self.config.get("auto_collapse_on_blur", True)),
            ),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem(
                "Siempre por encima",
                _toggle_ontop,
                checked=lambda _item: bool(self.config.get("always_on_top", True)),
            ),
            pystray.MenuItem(
                "Escucha por voz \"Astro\"",
                _toggle_wake,
                checked=lambda _item: bool(self.config.get("wake_word_enabled", True)),
            ),
            pystray.MenuItem(
                "Sonido al terminar",
                _toggle_sound,
                checked=lambda _item: bool(self.config.get("sound_enabled", True)),
            ),
            pystray.MenuItem(
                "Abrir al iniciar Windows",
                _toggle_startup,
                checked=lambda _item: is_startup_enabled(),
            ),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Buscar actualizaciones", _check_updates),
            pystray.MenuItem("Enfocar Antigravity Desktop", _open_agy),
            pystray.MenuItem("Salir completamente", _quit),
        )

        self.tray = pystray.Icon("antigravity_assistant", img, APP_DISPLAY_NAME, menu)
        threading.Thread(target=self.tray.run, name="TrayThread", daemon=True).start()

    # ==================== AUTO-UPDATE VIA GITHUB ====================
    def _check_updates_async(self, manual: bool = False) -> None:
        def _worker() -> None:
            with self._update_lock:
                if self._updating or self._quitting:
                    return
                self._updating = True
            try:
                res = check_and_install_update(PROJECT_ROOT, force=manual)
                status = res.get("status")
                ver = str(res.get("version") or APP_VERSION)
                if status == "updated":
                    self.wake.set_transient_message(f"✓ Actualizado a v{ver}. Reiniciando...", 4.0)
                    self.notifier.notify_event(
                        {
                            "kind": "completed",
                            "title": f"Astro actualizado a v{ver}",
                            "project_name": "Actualización GitHub",
                            "summary": "Reiniciando automáticamente con la nueva versión.",
                        },
                        sound_enabled=bool(self.config.get("sound_enabled", True)),
                        toast_enabled=bool(self.config.get("toast_enabled", True)),
                    )
                    time.sleep(0.85)
                    self.shutdown(restart_after_update=True)
                    return
                if manual:
                    if status == "up_to_date":
                        self._play_wake_sound("sent")
                        self.wake.set_transient_message(f"✓ Astro está al día (v{ver})", 3.2)
                    else:
                        self._play_wake_sound("cancel")
                        self.wake.set_transient_message("No pude comprobar actualizaciones en GitHub", 3.2)
            finally:
                with self._update_lock:
                    self._updating = False

        threading.Thread(target=_worker, name="UpdateCheckWorker", daemon=True).start()

    # ==================== CLEAN SHUTDOWN ====================
    def shutdown(self, restart_after_update: bool = False) -> None:
        if self._quitting:
            return
        self._quitting = True
        self._stop_event.set()
        try:
            self.wake.stop()
        except Exception:
            pass
        try:
            self.tts.stop()
        except Exception:
            pass
        try:
            self.voice.cancel()
        except Exception:
            pass
        try:
            self.hotkey.stop()
        except Exception:
            pass
        if self.tray:
            try:
                self.tray.stop()
            except Exception:
                pass
        self.guard.release()
        if restart_after_update:
            try:
                spawn_updated_instance(PROJECT_ROOT)
            except Exception as exc:
                LOG.warning("Failed to spawn updated Astro instance: %s", exc)
        os._exit(0)

    # ==================== JS <-> PYTHON BRIDGE API ====================
    def build_js_api(self) -> Any:
        app = self

        class JsApi:
            def get_state(self) -> dict[str, Any]:
                with app._lock:
                    snap = app._snapshot
                    rev = app._revision
                    pending_action = app._pending_ui_action
                    app._pending_ui_action = None
                cfg = app.config.all()
                cfg["orb_mode"] = app._orb_mode
                return {
                    "revision": rev,
                    "orb_mode": app._orb_mode,
                    "snapshot": snap,
                    "config": cfg,
                    "startup_enabled": is_startup_enabled(),
                    "app_version": APP_VERSION,
                    "audio_devices": app._cached_audio_devices,
                    "wake_status": app.wake.get_status(),
                    "pending_ui_action": pending_action,
                }

            def update_config(self, patch: dict[str, Any]) -> dict[str, Any]:
                patch = patch or {}
                cfg = app.config.update(patch)
                if "always_on_top" in patch:
                    app._apply_topmost_win32(bool(cfg.get("always_on_top", True)))
                if "wake_word_enabled" in patch:
                    if bool(cfg.get("wake_word_enabled", True)):
                        app.wake.start()
                    else:
                        app.wake.stop()
                if "audio_device_index" in patch:
                    app.wake.set_device_index(cfg.get("audio_device_index"))
                if "voice_language" in patch:
                    app.wake.set_language(str(cfg.get("voice_language") or "es-CO"))
                if "wake_require_prefix" in patch:
                    app.wake.set_require_prefix(bool(cfg.get("wake_require_prefix", False)))
                with app._lock:
                    app._revision += 1
                cfg["orb_mode"] = app._orb_mode
                return {"ok": True, "config": cfg}

            def set_orb_mode(self, orb: bool) -> dict[str, Any]:
                return app.set_orb_mode(bool(orb))

            def set_modal_open(self, is_open: bool) -> dict[str, Any]:
                app._modal_open = bool(is_open)
                if not is_open:
                    app._suppress_blur_until = time.time() + 0.35
                return {"ok": True}

            def suppress_blur(self, seconds: float = 1.2) -> dict[str, Any]:
                app._suppress_blur_until = max(app._suppress_blur_until, time.time() + float(seconds))
                return {"ok": True}

            def get_window_pos(self) -> dict[str, int]:
                rect = _get_hwnd_rect(app._ensure_hwnd())
                if not rect:
                    return {"x": 0, "y": 0}
                return {"x": rect[0], "y": rect[1]}

            def move_window(self, x: int, y: int) -> dict[str, Any]:
                hwnd = app._ensure_hwnd()
                rect = _get_hwnd_rect(hwnd)
                if not hwnd or not rect:
                    return {"ok": False}
                _, _, cw, ch = rect
                nx, ny, _, _ = _clamp_physical_rect(int(x), int(y), cw, ch)
                on_top = bool(app.config.get("always_on_top", True))
                z_hwnd = HWND_TOPMOST if on_top else HWND_NOTOPMOST
                ctypes.windll.user32.SetWindowPos(
                    wt.HWND(hwnd),
                    wt.HWND(z_hwnd),
                    nx,
                    ny,
                    0,
                    0,
                    SWP_NOSIZE | SWP_SHOWWINDOW | (SWP_NOACTIVATE if app._orb_mode else 0),
                )
                if app._orb_mode:
                    app._orb_pos_phys = (nx, ny)
                else:
                    app._panel_rect_phys = (nx, ny, cw, ch)
                return {"ok": True, "x": nx, "y": ny}

            def set_startup(self, enabled: bool) -> dict[str, Any]:
                ok, msg = set_startup_enabled(bool(enabled), PROJECT_ROOT)
                return {"ok": ok, "enabled": is_startup_enabled(), "message": msg}

            def read_artifact(self, path_str: str) -> dict[str, Any]:
                return app.monitor.read_artifact(path_str)

            def open_path(self, path_str: str, reveal_in_explorer: bool = False) -> dict[str, Any]:
                p = Path(path_str)
                if not p.exists():
                    return {"ok": False, "error": "Ruta no encontrada"}
                try:
                    if reveal_in_explorer and p.is_file():
                        subprocess.Popen(["explorer", "/select,", str(p)], close_fds=True)
                    else:
                        os.startfile(str(p))
                    return {"ok": True}
                except Exception as exc:
                    return {"ok": False, "error": str(exc)}

            def open_conversation(self, title: str = "") -> dict[str, Any]:
                return open_conversation_in_antigravity(title)

            def send_prompt(
                self,
                prompt: str,
                target_title: str = "",
                new_conversation: bool = False,
                auto_send: bool = True,
                target_id: str = "",
            ) -> dict[str, Any]:
                if not target_title and not target_id and not new_conversation:
                    parsed = parse_voice_command(prompt, wake_word=str(app.config.get("wake_word") or "astro"))
                    if parsed.get("action") == "open_app":
                        res = launch_local_app(
                            parsed.get("app_query") or "",
                            search_query=parsed.get("search_query") or "",
                            auto_play=bool(parsed.get("auto_play")),
                        )
                        LOG.info("HUD local app launch: %s -> %s", parsed.get("display"), res)
                        return res
                app._suppress_blur_until = time.time() + 1.2
                return send_prompt_to_antigravity(
                    prompt=prompt,
                    target_title=target_title,
                    new_conversation=bool(new_conversation),
                    auto_send=bool(auto_send),
                    target_id=str(target_id or ""),
                )

            def start_voice(self) -> dict[str, Any]:
                app._suppress_blur_until = time.time() + 1.5
                app.wake.pause()
                dev = app.config.get("audio_device_index")
                res = app.voice.start(device_index=dev)
                if not res.get("ok"):
                    app.wake.resume()
                return res

            def get_voice_level(self) -> float:
                return float(app.voice.current_level)

            def cancel_voice(self) -> dict[str, Any]:
                res = app.voice.cancel()
                app.wake.resume()
                return res

            def stop_voice(self) -> dict[str, Any]:
                app._suppress_blur_until = time.time() + 1.5
                lang = str(app.config.get("voice_language") or "es-CO")
                res = app.voice.stop_and_transcribe(language=lang)
                app.wake.resume()
                return res

            def test_alert(self) -> dict[str, Any]:
                app.notifier.notify_event(
                    {
                        "kind": "completed",
                        "title": "Prueba de Antigravity Assistant",
                        "project_name": "Sistema",
                        "summary": "Sonido y notificación de Windows funcionando correctamente.",
                    },
                    sound_enabled=bool(app.config.get("sound_enabled", True)),
                    toast_enabled=bool(app.config.get("toast_enabled", True)),
                )
                return {"ok": True}

            def check_updates(self) -> dict[str, Any]:
                app._check_updates_async(manual=True)
                return {"ok": True, "message": "Buscando actualizaciones en GitHub..."}

            def quit_app(self) -> dict[str, Any]:
                threading.Thread(target=app.shutdown, daemon=True).start()
                return {"ok": True}

        return JsApi()

    # ==================== START APPLICATION ====================
    def run(self, from_startup: bool = False, post_update: bool = False) -> int:
        if not self.guard.acquire(wait_sec=2.0 if post_update else 0.0):
            if not from_startup and not post_update:
                focus_existing_assistant_window(APP_DISPLAY_NAME)
            return 0

        threading.Thread(target=self._monitor_loop, name="MonitorLoop", daemon=True).start()
        threading.Thread(target=self._focus_watch_loop, name="FocusWatchLoop", daemon=True).start()
        self.hotkey.start()
        self._start_tray()
        if bool(self.config.get("wake_word_enabled", True)):
            self.wake.start()
        if post_update:
            if is_startup_enabled():
                try:
                    write_startup_launcher(PROJECT_ROOT)
                except Exception:
                    pass
            self.wake.set_transient_message(f"✓ Astro actualizado a v{APP_VERSION}", 4.0)
        elif bool(self.config.get("auto_update_enabled", True)):
            upd_timer = threading.Timer(1.2, self._check_updates_async, kwargs={"manual": False})
            upd_timer.daemon = True
            upd_timer.start()

        cfg = self.config.all()
        self._orb_mode = False
        self.config.set("orb_mode", False)

        self._suppress_blur_until = time.time() + 1.6
        ui_index = (PROJECT_ROOT / "ui" / "index.html").resolve()
        LOG.info("Starting Antigravity Assistant UI (%dx%d)", DEFAULT_W_LOGICAL, DEFAULT_H_LOGICAL)

        self.window = webview.create_window(
            title=APP_DISPLAY_NAME,
            url=str(ui_index),
            js_api=self.build_js_api(),
            width=DEFAULT_W_LOGICAL,
            height=DEFAULT_H_LOGICAL,
            min_size=(48, 48),
            resizable=True,
            frameless=True,
            easy_drag=False,
            shadow=True,
            on_top=bool(cfg.get("always_on_top", True)),
            background_color="#0A0E14",
            text_select=True,
        )

        def _on_shown() -> None:
            LOG.info("Window shown event fired")
            try:
                hwnd = self._ensure_hwnd()
                _apply_win11_rounded_corners(hwnd)
                _apply_window_icon_and_aumid(hwnd, self.assets["icon_ico"], self.window)
                if hwnd:
                    scale = self._scale
                    pw = int(round(DEFAULT_W_LOGICAL * scale))
                    ph = int(round(DEFAULT_H_LOGICAL * scale))
                    nx, ny, nw, nh = _clamp_physical_rect(None, None, pw, ph)
                    self._panel_rect_phys = (nx, ny, nw, nh)
                    orb_px = int(round(ORB_LOGICAL * scale))
                    self._orb_pos_phys = (nx + nw - orb_px, ny)
                    z = HWND_TOPMOST if bool(self.config.get("always_on_top", True)) else HWND_NOTOPMOST
                    ctypes.windll.user32.SetWindowPos(
                        wt.HWND(hwnd),
                        wt.HWND(z),
                        nx,
                        ny,
                        nw,
                        nh,
                        SWP_SHOWWINDOW,
                    )
                    focus_existing_assistant_window(APP_DISPLAY_NAME)
            except Exception as exc:
                LOG.warning("on_shown setup error: %s", exc)

        def _on_loaded() -> None:
            LOG.info("Window loaded event fired")
            self._ui_loaded = True
            self._own_pids = _get_own_process_tree_pids()

        def _on_closed() -> None:
            if not self._quitting:
                self.shutdown()

        self.window.events.shown += _on_shown
        self.window.events.loaded += _on_loaded
        self.window.events.closed += _on_closed

        try:
            webview.start(
                gui="edgechromium",
                http_server=True,
                debug=False,
                icon=str(self.assets["icon_ico"]),
            )
        except Exception as exc:
            LOG.exception("Fatal error starting pywebview: %s", exc)
            raise
        self.shutdown()
        return 0


def run_self_test() -> int:
    print("=== Antigravity Assistant Self-Test ===")
    assets = ensure_assets(PROJECT_ROOT / "assets")
    assert all(p.exists() for p in assets.values()), f"Missing assets: {assets}"
    print("[OK] Assets:", {k: p.name for k, p in assets.items()})

    for rel in ("ui/index.html", "ui/styles.css", "ui/app.js"):
        fp = PROJECT_ROOT / rel
        assert fp.exists() and fp.stat().st_size > 200, f"Missing UI file: {rel}"
    print("[OK] UI files present")

    mon = AntigravityMonitor(include_cli=False)
    snap, _ = mon.poll()
    assert snap["summary"]["projects_count"] >= 1
    assert len(snap["conversations"]) >= 1
    h1 = _compute_snapshot_hash(snap)
    snap_mod = json.loads(json.dumps(snap))
    if snap_mod["conversations"]:
        snap_mod["conversations"][0]["steps"] = [{"title": "Paso test", "status": "in_progress"}]
    h2 = _compute_snapshot_hash(snap_mod)
    assert h1 != h2, "Snapshot hash must change on individual task status update!"
    print(f"[OK] Monitor polled {snap['summary']['projects_count']} projects, {snap['summary']['conversations_count']} convs ({snap['summary']['running_count']} running) | hash sensitivity OK")

    ve = VoiceDictationEngine()
    devs = ve.list_input_devices()
    print(f"[OK] Microphones pre-cached ({len(devs)}): {[d['name'] for d in devs]}")

    # Verify every listed microphone actually opens cleanly at 16 kHz and never gets hijacked by BOMGE guitar input
    import sounddevice as sd
    from backend.audio_input import resolve_preferred_voice_device, select_voice_input_devices

    assert len(devs) >= 1, "Expected at least one usable 16 kHz microphone on this PC"
    assert any(d.get("is_default") for d in devs), f"Expected active default microphone flagged in {devs}"
    for d in devs:
        sd.check_input_settings(device=d["index"], samplerate=ve.SAMPLE_RATE, channels=ve.CHANNELS, dtype="int16")

    fake_apis = [
        {"name": "MME", "default_input_device": 1},
        {"name": "Windows DirectSound", "default_input_device": 7},
        {"name": "Windows WASAPI", "default_input_device": 14},
    ]
    fake_devs = [
        {"name": "Asignador de sonido Microsoft - Input", "hostapi": 0, "max_input_channels": 2},
        {"name": "Micrófono (2- BOMGE USB Audio D", "hostapi": 0, "max_input_channels": 2},
        {"name": "Micrófono (Realtek(R) Audio)", "hostapi": 0, "max_input_channels": 2},
        {"name": "Micrófono (2- BOMGE USB Audio Device)", "hostapi": 2, "max_input_channels": 2},
        {"name": "Micrófono (Realtek(R) Audio)", "hostapi": 2, "max_input_channels": 2},
    ]
    # Simulate Windows WASAPI rejecting 16 kHz while MME accepts 16 kHz
    listed_fake = select_voice_input_devices(
        fake_devs,
        fake_apis,
        default_in=1,
        can_open_fn=lambda idx: fake_devs[idx]["hostapi"] != 2,
    )
    assert all(item["api"] == "MME" for item in listed_fake), f"Must skip 16kHz-incompatible WASAPI: {listed_fake}"
    picked_auto = resolve_preferred_voice_device(
        fake_devs,
        fake_apis,
        default_in=1,
        explicit_device=None,
        can_open_fn=lambda idx: fake_devs[idx]["hostapi"] != 2,
    )
    assert picked_auto == 2, f"Must prefer Realtek voice mic over BOMGE guitar input (got {picked_auto})"
    assert resolve_preferred_voice_device(
        fake_devs,
        fake_apis,
        default_in=1,
        explicit_device=1,
        can_open_fn=lambda _idx: True,
    ) == 1, "Explicit user device selection must always be honored"
    only_bomge = [fake_devs[1]]
    assert resolve_preferred_voice_device(
        only_bomge,
        fake_apis,
        default_in=0,
        explicit_device=None,
        can_open_fn=lambda _idx: True,
    ) is None, "When BOMGE is the only input device, must fall back to default"
    print("[OK] 16kHz microphone listing & BOMGE guitar-input avoidance verified")

    # Verify Antigravity cold-launch bridge wait budget allows Electron UI mount
    from backend.antigravity_bridge import (
        _chat_input_wait_schedule,
        _ensure_uia_ready,
        _find_new_convo_button,
        _read_chat_input_text,
    )

    warm_tries, warm_sleep = _chat_input_wait_schedule(just_launched=False)
    cold_tries, cold_sleep = _chat_input_wait_schedule(just_launched=True)
    assert warm_tries * warm_sleep <= 2.0, f"Warm launch wait should stay fast, got {warm_tries}*{warm_sleep}"
    assert cold_tries * cold_sleep >= 10.0, f"Cold launch wait must cover Electron startup, got {cold_tries}*{cold_sleep}"

    # Verify Chromium UIA stale CurrentValue vs live DocumentRange resolution
    class _FakeTextRange:
        def __init__(self, text: str) -> None:
            self._text = text

        def GetText(self, _limit: int = -1) -> str:
            return self._text

    class _FakeTextIface:
        def __init__(self, text: str) -> None:
            self.DocumentRange = _FakeTextRange(text)

    class _FakeValIface:
        def __init__(self, val: str) -> None:
            self.CurrentValue = val

    class _FakeComposer:
        def __init__(self, val: str, doc_text: str | None) -> None:
            self.iface_value = _FakeValIface(val)
            if doc_text is not None:
                self.iface_text = _FakeTextIface(doc_text)

    assert _read_chat_input_text(_FakeComposer("xz", "\n")) == "", "Cleared DocumentRange must override stale CurrentValue"
    assert _read_chat_input_text(_FakeComposer("", "Abre modo guitarra\n")) == "Abre modo guitarra"
    assert _read_chat_input_text(_FakeComposer("hola", None)) == "hola"

    # Verify lazy Chromium UIA wake-up runs unfiltered descendants() + non-zero alpha escalation when filtered controls are empty
    class _FakeRect:
        def __init__(self, l: int, t: int, r: int, b: int) -> None:
            self.left, self.top, self.right, self.bottom = l, t, r, b

        def width(self) -> int:
            return self.right - self.left

        def height(self) -> int:
            return self.bottom - self.top

    class _FakeInfo:
        def __init__(self, control_type: str, class_name: str = "", automation_id: str = "") -> None:
            self.control_type = control_type
            self.class_name = class_name
            self.automation_id = automation_id

    class _FakeElem:
        def __init__(self, text: str, ctype: str, rect: _FakeRect, cls: str = "") -> None:
            self._text = text
            self.element_info = _FakeInfo(ctype, class_name=cls)
            self._rect = rect

        def window_text(self) -> str:
            return self._text

        def rectangle(self) -> _FakeRect:
            return self._rect

        def is_enabled(self) -> bool:
            return True

    class _FakeLazyWin:
        def __init__(self, require_non_zero_alpha: bool = False) -> None:
            self.unfiltered_calls = 0
            self.alpha_escalated = False
            self.require_non_zero_alpha = require_non_zero_alpha
            self.woken = False

        def descendants(self, **kwargs: Any) -> list[Any]:
            ctype = kwargs.get("control_type")
            if ctype is None:
                self.unfiltered_calls += 1
                if not self.require_non_zero_alpha or self.alpha_escalated:
                    self.woken = True
                    return [
                        _FakeElem("New Conversation", "Button", _FakeRect(8, 38, 46, 62)),
                        _FakeElem("Message input", "ComboBox", _FakeRect(289, 921, 1240, 961)),
                    ]
                return []
            if not self.woken:
                # Include unrelated window button before RootWebArea wakes to ensure it does not short-circuit
                if ctype == "Button":
                    return [_FakeElem("Minimize", "Button", _FakeRect(1184, 1, 1212, 29))]
                return []
            if ctype == "Button":
                return [_FakeElem("New Conversation", "Button", _FakeRect(8, 38, 46, 62))]
            if ctype == "ComboBox":
                return [_FakeElem("Message input", "ComboBox", _FakeRect(289, 921, 1240, 961))]
            return []

    class _FakeSession:
        def __init__(self, win: _FakeLazyWin) -> None:
            self.was_iconic = True
            self.win = win
            self.alpha_calls = 0

        def reassert_background(self) -> None:
            pass

        def ensure_non_zero_alpha(self) -> None:
            self.alpha_calls += 1
            self.win.alpha_escalated = True

    lazy_win = _FakeLazyWin(require_non_zero_alpha=True)
    lazy_session = _FakeSession(lazy_win)
    assert _ensure_uia_ready(0, lazy_win, (0, 0, 1280, 1020), lazy_session, notify_fn=lambda _h: None)
    assert lazy_win.unfiltered_calls >= 1 and lazy_session.alpha_calls == 1

    # Verify Hyperlink fallback for New Conversation
    class _FakeHyperlinkWin:
        def descendants(self, **kwargs: Any) -> list[Any]:
            if kwargs.get("control_type") == "Hyperlink":
                return [_FakeElem("New Conversation", "Hyperlink", _FakeRect(8, 70, 248, 102))]
            return []

    assert _find_new_convo_button(_FakeHyperlinkWin(), (0, 0, 1280, 1020)) is not None

    # Verify foreground recovery runs when API and silent background delivery both fail
    import backend.antigravity_bridge as agy_bridge

    orig_state = agy_bridge._ensure_antigravity_window_state
    orig_api = agy_bridge._send_prompt_via_api
    orig_silent = agy_bridge._send_prompt_silent
    orig_fg = agy_bridge._send_prompt_foreground
    fg_calls: list[dict[str, Any]] = []
    try:
        agy_bridge._ensure_antigravity_window_state = lambda **_kw: (99999, False)
        agy_bridge._send_prompt_via_api = lambda **_kw: None
        agy_bridge._send_prompt_silent = lambda **_kw: (None, True)

        def _fake_fg(**kw: Any) -> dict[str, Any]:
            fg_calls.append(kw)
            return {"ok": True, "sent": True, "new_conversation": True, "fallback_clipboard": False, "background": False}

        agy_bridge._send_prompt_foreground = _fake_fg
        rec_res = agy_bridge.send_prompt_to_antigravity("Abre modo guitarra", new_conversation=True, background=True)
        assert rec_res.get("ok") is True and len(fg_calls) == 1
        assert fg_calls[0]["already_clicked_new_convo"] is True

        # Empty prompt boundary and total-failure clipboard fallback
        empty_res = agy_bridge.send_prompt_to_antigravity("   ", background=True)
        assert empty_res.get("ok") is False

        agy_bridge._send_prompt_foreground = lambda **_kw: {"ok": False, "new_conversation": False, "fallback_clipboard": True}
        fail_res = agy_bridge.send_prompt_to_antigravity("Prueba fallo", background=True)
        assert fail_res.get("ok") is False and fail_res.get("fallback_clipboard") is True

        # API-first delivery must succeed even when window is minimized/missing UIA (hwnd=None)
        agy_bridge._ensure_antigravity_window_state = lambda **_kw: (None, False)
        agy_bridge._send_prompt_via_api = lambda **_kw: {
            "ok": True,
            "sent": True,
            "new_conversation": True,
            "fallback_clipboard": False,
            "background": True,
            "transport": "api",
        }
        api_first_res = agy_bridge.send_prompt_to_antigravity("Pon modo guitarra", new_conversation=True, background=True)
        assert api_first_res.get("ok") is True and api_first_res.get("transport") == "api"
    finally:
        agy_bridge._ensure_antigravity_window_state = orig_state
        agy_bridge._send_prompt_via_api = orig_api
        agy_bridge._send_prompt_silent = orig_silent
        agy_bridge._send_prompt_foreground = orig_fg

    # Verify narrow/collapsed-sidebar (<640px) chat input detection without w_left + 120 rejection
    from backend.antigravity_bridge import _find_chat_input

    class _FakeNarrowComposer(_FakeElem):
        def descendants(self, **_kw: Any) -> list[Any]:
            return []

    class _FakeNarrowWin:
        def descendants(self, **kwargs: Any) -> list[Any]:
            if kwargs.get("control_type") == "ComboBox":
                # Simulated 638x487 window where sidebar collapsed and composer starts at w_left + 20
                return [_FakeNarrowComposer("Message input", "ComboBox", _FakeRect(653, 410, 1255, 455), cls="cursor-text")]
            return []

    narrow_box = _find_chat_input(_FakeNarrowWin(), (633, 0, 1271, 487))
    assert narrow_box is not None, "Must find Message input even in narrow (<640px) collapsed-sidebar window"

    # Verify direct Antigravity Connect HTTP+JSON API client (hub selection, state parsing, HTTP RPCs, title resolution)
    import http.server
    import tempfile
    from backend.antigravity_api import (
        LiveHubInfo,
        _select_live_hub_from_files,
        match_conversation_id,
        read_auto_execution_policy,
        read_last_selected_model,
        read_send_message_shortcut,
        resolve_default_project_id,
        resolve_effective_model,
        send_existing_conversation_prompt,
        send_new_conversation_prompt,
    )

    with tempfile.TemporaryDirectory() as tmpdir:
        td = Path(tmpdir)
        dead_hub = td / "hub_11111.json"
        live_hub_file = td / "hub_22222.json"
        dead_hub.write_text(json.dumps({"pid": 999999, "httpPort": 11111, "httpsPort": 11110, "csrfToken": "dead"}), encoding="utf-8")
        live_hub_file.write_text(json.dumps({"pid": 4242, "httpPort": 22222, "httpsPort": 22221, "csrfToken": "tok-live"}), encoding="utf-8")
        picked_hub = _select_live_hub_from_files([dead_hub, live_hub_file], ls_pids={4242: 100}, agy_pids={100})
        assert picked_hub is not None and picked_hub.http_port == 22222 and picked_hub.csrf_token == "tok-live"
        assert _select_live_hub_from_files([dead_hub], ls_pids={4242: 100}, agy_pids={100}) is None

        pbtxt = td / "antigravity_state.pbtxt"
        pbtxt.write_text('agent_onboarding_completed: AGENT_ONBOARDING_STATE_COMPLETED\nlast_selected_agent_model:  MODEL_PLACEHOLDER_M528\n', encoding="utf-8")
        assert read_last_selected_model(pbtxt) == "MODEL_PLACEHOLDER_M528"

        cfg_p = td / "config.json"
        cfg_p.write_text(json.dumps({"userSettings": {"autoExecutionPolicy": "CASCADE_COMMANDS_AUTO_EXECUTION_EAGER"}}), encoding="utf-8")
        assert read_auto_execution_policy(cfg_p) == "CASCADE_COMMANDS_AUTO_EXECUTION_EAGER"

        app_st = td / "app_storage.json"
        app_st.write_text(json.dumps({"sendMessageShortcut": "modEnter", "new-convo-last-selected-project": "missing-proj"}), encoding="utf-8")
        assert read_send_message_shortcut(app_st) == "modEnter"
        assert resolve_default_project_id(app_storage_path=app_st, projects_dir=td) == "outside-of-project"

        # Spin up a local mock Connect RPC server to verify model validation, CreateConversation fallback, and SendUserCascadeMessage
        seen_calls: list[tuple[str, str, dict[str, Any]]] = []

        class _MockHubHandler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *_args: Any) -> None:
                return

            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(length).decode("utf-8") or "{}")
                tok_hdr = self.headers.get("x-antigravity-csrf-token", "")
                seen_calls.append((self.path, tok_hdr, body))
                if self.path.endswith("/GetCascadeModelConfigData"):
                    resp = {
                        "defaultOverrideModelConfig": {"modelOrAlias": {"model": "MODEL_PLACEHOLDER_M532"}},
                        "clientModelConfigs": [{"modelOrAlias": {"model": "MODEL_PLACEHOLDER_M528"}}],
                    }
                    code = 200
                elif self.path.endswith("/CreateConversation"):
                    if body.get("model") == "BAD_MODEL":
                        resp = {"code": "invalid_argument", "message": "bad model"}
                        code = 400
                    else:
                        resp = {"conversation": {"id": "conv-created-123"}}
                        code = 200
                elif self.path.endswith("/SendUserCascadeMessage"):
                    resp = {}
                    code = 200
                else:
                    resp = {}
                    code = 404
                raw = json.dumps(resp).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _MockHubHandler)
        srv_thread = threading.Thread(target=srv.serve_forever, daemon=True)
        srv_thread.start()
        try:
            mock_hub = LiveHubInfo(pid=4242, http_port=srv.server_address[1], https_port=0, csrf_token="secret-csrf")
            assert resolve_effective_model(mock_hub, state_path=pbtxt) == "MODEL_PLACEHOLDER_M528"

            # Verify CreateConversation retries without model if a model ID is rejected
            retried_res = send_new_conversation_prompt(mock_hub, "Pon modo guitarra", model="BAD_MODEL", project_id="outside-of-project")
            assert retried_res is not None and retried_res["ok"] is True and retried_res["conversation_id"] == "conv-created-123"
            assert any(c[0].endswith("/CreateConversation") and "model" not in c[2] for c in seen_calls)

            # Verify SendUserCascadeMessage attaches cascadeId, text item, model, and CSRF header
            existing_res = send_existing_conversation_prompt(
                mock_hub,
                cascade_id="437aaf8a-63a7-42aa-8a9a-953f554d827b",
                prompt="Sigue aquí",
                model="MODEL_PLACEHOLDER_M528",
                auto_execution_policy="CASCADE_COMMANDS_AUTO_EXECUTION_EAGER",
            )
            assert existing_res is not None and existing_res["ok"] is True and existing_res["new_conversation"] is False
            msg_call = next(c for c in seen_calls if c[0].endswith("/SendUserCascadeMessage"))
            assert msg_call[1] == "secret-csrf"
            assert msg_call[2]["cascadeId"] == "437aaf8a-63a7-42aa-8a9a-953f554d827b"
            assert msg_call[2]["items"] == [{"text": "Sigue aquí"}]
        finally:
            srv.shutdown()
            srv.server_close()

        convs_sample = [
            {"id": "c-1", "annotations": {"title": "Modo Guitarra"}, "state": {}},
            {"id": "c-2", "annotations": {"title": "Astro Antigravity Message Error Fix"}, "state": {}},
        ]
        assert match_conversation_id(convs_sample, target_id="c-1") == ("c-1", False)
        assert match_conversation_id(convs_sample, window_title="Astro Antigravity Message...") == ("c-2", False)
        assert match_conversation_id(convs_sample, window_title="Antigravity") == (None, True)

    print("[OK] Antigravity cold-launch bridge wait schedule & Chromium UIA wake-up verified")

    # Verify Astro voice commands & TTS & Vosk model
    assert parse_voice_command("Astro revisa los logs")["action"] == "send_prompt"
    assert parse_voice_command("oye astro cómo vas")["action"] == "status"
    assert parse_voice_command("Astro ver plan")["action"] == "open_plan"
    assert parse_voice_command("Astro cancelar")["action"] == "cancel"
    assert parse_voice_command("no no")["action"] == "cancel"
    assert parse_voice_command("Astro nuevo chat haz un script")["action"] == "new_chat"
    assert parse_voice_command("Astro continuamos en este chat revisa esto")["action"] == "send_current"
    assert parse_voice_command("Astro continuemos en ese chat prueba")["action"] == "send_current"
    assert parse_voice_command("Astro continuamos con el proyecto")["action"] == "send_prompt"

    # Daniel music routing assertions (must target Daniel's Chrome Profile + YouTube rock, never YouTube Music)
    for music_phrase in (
        "Astro pon música",
        "Astro ponme música por favor",
        "Astro abre música",
        "Astro pon música de rock",
        "Astro pon una lista de música de rock en español e inglés",
        "Astro pon música en YouTube",
        "Astro abre YouTube y pon música de rock",
    ):
        parsed_music = parse_voice_command(music_phrase)
        assert parsed_music["action"] == "open_app", f"Expected open_app for {music_phrase!r}, got {parsed_music}"
        assert parsed_music["app_query"] == "musica_daniel", (
            f"Expected musica_daniel for {music_phrase!r}, got {parsed_music}"
        )

    yt_other = parse_voice_command("Astro busca tutorial de guitarra en YouTube")
    assert yt_other["action"] == "open_app" and yt_other["app_query"].lower() == "youtube"
    assert yt_other["search_query"] == "tutorial de guitarra"

    spotify_cmd = parse_voice_command("Astro abre Spotify")
    assert spotify_cmd["action"] == "open_app" and spotify_cmd["display"] == "Spotify"

    yt_music_cmd = parse_voice_command("Astro abre YouTube Music")
    assert yt_music_cmd["action"] == "open_app" and yt_music_cmd["display"] == "YouTube Music"

    rule_cfg = parse_voice_command("Astro cada vez que te pida música abre Chrome y YouTube")
    assert rule_cfg["action"] == "send_prompt", f"Rule definition must go to Antigravity, got {rule_cfg}"

    from backend.app_launcher import resolve_app

    daniel_spec = resolve_app("musica_daniel")
    assert daniel_spec is not None and daniel_spec["kind"] == "daniel_youtube_rock", (
        f"Expected daniel_youtube_rock spec on MIGUEL2, got {daniel_spec}"
    )

    ytm_play = parse_voice_command("Astro pon Rock clásico en YouTube music")
    assert ytm_play["action"] == "open_app" and ytm_play.get("auto_play") is True, (
        f"Expected auto_play=True for YouTube Music play request, got {ytm_play}"
    )
    ytm_play_spec = resolve_app(
        ytm_play["app_query"],
        search_query=ytm_play["search_query"],
        auto_play=bool(ytm_play.get("auto_play")),
    )
    assert ytm_play_spec is not None and ytm_play_spec["kind"] == "youtube_music_autoplay", (
        f"Expected youtube_music_autoplay spec, got {ytm_play_spec}"
    )

    ytm_search = parse_voice_command("Astro busca Rock clásico en YouTube music")
    assert ytm_search["action"] == "open_app" and ytm_search.get("auto_play") is False
    ytm_search_spec = resolve_app(
        ytm_search["app_query"],
        search_query=ytm_search["search_query"],
        auto_play=bool(ytm_search.get("auto_play")),
    )
    assert ytm_search_spec is not None and ytm_search_spec["kind"] == "chrome_app"
    assert "/search?q=" in ytm_search_spec["args"][0]

    ytm_generic = parse_voice_command("Astro pon música en YouTube music")
    assert ytm_generic["action"] == "open_app" and ytm_generic.get("auto_play") is True
    ytm_generic_spec = resolve_app(
        ytm_generic["app_query"],
        search_query=ytm_generic["search_query"],
        auto_play=bool(ytm_generic.get("auto_play")),
    )
    assert ytm_generic_spec is not None and ytm_generic_spec["kind"] == "youtube_music_autoplay"

    yt_artist_play = parse_voice_command("Astro pon Soda Stereo en YouTube")
    assert yt_artist_play["action"] == "open_app" and yt_artist_play.get("auto_play") is True
    yt_artist_spec = resolve_app(
        yt_artist_play["app_query"],
        search_query=yt_artist_play["search_query"],
        auto_play=bool(yt_artist_play.get("auto_play")),
    )
    assert yt_artist_spec is not None and yt_artist_spec["kind"] == "youtube_autoplay"

    from backend.app_launcher import _resolve_media_autoplay_url

    ytm_url = _resolve_media_autoplay_url("Rock clásico", service="youtube_music")
    assert ytm_url.startswith("https://music.youtube.com/watch?v="), f"Expected direct YT Music watch URL, got {ytm_url}"
    yt_url = _resolve_media_autoplay_url("Soda Stereo De Música Ligera", service="youtube")
    assert yt_url.startswith("https://www.youtube.com/watch?v="), f"Expected direct YT watch URL, got {yt_url}"

    # Real voice phrases & ASR homophones logged from microphone tests
    for extra_rock_phrase in (
        "Oye Astro pon rock clásico",
        "Oye Astro con rock clásico",
        "Oye Astro coloca rock clásico en youtube",
        "Oye Astro toca música de rock de los 80",
        "Oye Astro reproduce rock en español en YouTube",
    ):
        extra_parsed = parse_voice_command(extra_rock_phrase)
        assert extra_parsed["action"] == "open_app" and extra_parsed["app_query"] == "musica_daniel", (
            f"Expected musica_daniel for {extra_rock_phrase!r}, got {extra_parsed}"
        )
        assert extra_parsed.get("auto_play") is True

    coloca_ytm = parse_voice_command("Oye Astro coloca Metallica en YouTube music")
    assert coloca_ytm["action"] == "open_app" and coloca_ytm["display"].startswith("YouTube Music:")
    assert coloca_ytm.get("auto_play") is True and coloca_ytm["search_query"] == "Metallica"

    multi_en_ytm = parse_voice_command("Astro pon rock clásico en inglés en youtube music")
    assert multi_en_ytm["action"] == "open_app", f"Expected open_app for multi-en YTM, got {multi_en_ytm}"
    assert multi_en_ytm["search_query"] == "rock clásico en inglés", f"Got search_query={multi_en_ytm}"
    assert multi_en_ytm["display"] == "YouTube Music: rock clásico en inglés"
    assert multi_en_ytm.get("auto_play") is True

    multi_en_homophone = parse_voice_command("Astro con rock clásico en inglés en youtube music por favor")
    assert multi_en_homophone["action"] == "open_app"
    assert multi_en_homophone["search_query"] == "rock clásico en inglés"
    assert multi_en_homophone["display"] == "YouTube Music: rock clásico en inglés"

    multi_en_spotify = parse_voice_command("Astro coloca música en español en Spotify")
    assert multi_en_spotify["action"] == "open_app"
    assert multi_en_spotify["search_query"] == "música en español"
    assert multi_en_spotify["display"] == "Spotify: música en español"

    multi_en_daniel = parse_voice_command("Astro pon rock en español en youtube")
    assert multi_en_daniel["action"] == "open_app" and multi_en_daniel["app_query"] == "musica_daniel"
    assert multi_en_daniel.get("auto_play") is True

    con_guard = parse_voice_command("Oye Astro con ese archivo revisa el bug")
    assert con_guard["action"] == "send_prompt", f"'con ese archivo' must not match music, got {con_guard}"

    # Daniel fast guitar-mode routing assertions (direct local launch without Antigravity LLM roundtrip)
    for guitar_phrase in (
        "Astro modo guitarra",
        "Astro pon modo guitarra",
        "Astro abre modo guitarra de manera rápida por favor",
        "Oye Astro activa el modo guitarra",
        "Astro modo tocar guitarra",
        "Astro pon el pc en modo tocar guitarra",
        "Astro inicia mi sesión de guitarra",
        "Astro abre mi sesión de guitarra",
        "Astro sesión de guitarra",
        "Astro vamos a tocar guitarra",
        "Astro abre amplitube, el reproductor y mi conversación de guitarra",
        "Astro abre guitarra",
        "Astro quiero abrir modo guitarra",
        "Astro te solicito abrir modo guitarra",
        "Astro vamos a tocar guitarra hoy",
    ):
        parsed_g = parse_voice_command(guitar_phrase)
        assert parsed_g["action"] == "open_app", f"Expected open_app for {guitar_phrase!r}, got {parsed_g}"
        assert parsed_g["app_query"] == "modo_guitarra", f"Expected modo_guitarra for {guitar_phrase!r}, got {parsed_g}"

    for guitar_neg_phrase in (
        "Astro abre tutorial de guitarra",
        "Astro busca acordes de guitarra",
    ):
        parsed_gn = parse_voice_command(guitar_neg_phrase)
        assert parsed_gn.get("app_query") != "modo_guitarra", f"Tutorial/chords must not hijack to guitar mode: {parsed_gn}"

    for guitar_ai_phrase in (
        "Astro puedes configurar el modo guitarra de manera que abra rápidamente",
        "Astro arregla el modo guitarra",
        "Astro por qué no abre el modo guitarra",
        "Astro como funciona el modo guitarra",
    ):
        parsed_ai = parse_voice_command(guitar_ai_phrase)
        assert parsed_ai["action"] == "send_prompt", f"Task/question must go to Antigravity for {guitar_ai_phrase!r}, got {parsed_ai}"

    rock_guitar_music = parse_voice_command("Astro pon música de guitarra")
    assert rock_guitar_music.get("app_query") != "modo_guitarra", f"Music must not hijack to guitar mode: {rock_guitar_music}"
    amp_only = parse_voice_command("Astro abre AmpliTube")
    assert amp_only["action"] == "open_app" and amp_only["display"] == "AmpliTube 5"
    escenario_only = parse_voice_command("Astro abre Escenario Guitarra")
    assert escenario_only["action"] == "open_app" and escenario_only["display"] == "Escenario Guitarra"

    guitar_spec = resolve_app("modo_guitarra")
    assert guitar_spec is not None and guitar_spec["kind"] == "daniel_guitar_mode", f"Expected daniel_guitar_mode, got {guitar_spec}"
    assert guitar_spec["display"] == "Modo Guitarra"
    assert Path(guitar_spec["escenario_app"]).name == "app.py"
    assert Path(guitar_spec["pythonw_exe"]).exists()

    from backend.app_launcher import _launch_daniel_guitar_mode

    g_calls: list[list[str]] = []
    g_bg: list[str] = []
    g_res = _launch_daniel_guitar_mode(
        guitar_spec,
        close_cantar_fn=lambda: g_bg.append("close_cantar"),
        prepare_amp_fn=lambda: g_bg.append("prepare_amp") or True,
        is_escenario_open_fn=lambda: 0,
        popen_fn=lambda cmd, **_kw: g_calls.append(list(cmd)),
        background_sync_fn=lambda: g_bg.append("bg_sync"),
    )
    assert g_res.get("ok") is True and "Escenario Guitarra" in str(g_res.get("message", ""))
    assert len(g_calls) == 1 and str(guitar_spec["escenario_app"]) in g_calls[0]
    assert "close_cantar" in g_bg and "prepare_amp" in g_bg and "bg_sync" in g_bg

    # Also test warm path when Escenario Guitarra is already open
    g_calls.clear()
    g_bg.clear()
    g_warm = _launch_daniel_guitar_mode(
        guitar_spec,
        close_cantar_fn=lambda: g_bg.append("close_cantar"),
        prepare_amp_fn=lambda: g_bg.append("prepare_amp") or False,
        is_escenario_open_fn=lambda: 12345,
        focus_hwnd_fn=lambda hwnd: g_bg.append(f"focus:{hwnd}"),
        signal_tile_fn=lambda hwnd: g_bg.append(f"tile:{hwnd}"),
        popen_fn=lambda cmd, **_kw: g_calls.append(list(cmd)),
        background_sync_fn=lambda: g_bg.append("bg_sync"),
    )
    assert g_warm.get("ok") is True and g_calls == []
    assert "focus:12345" in g_bg and "tile:12345" in g_bg

    print("[OK] Astro voice command parser assertions passed")

    tts = SpeechSynthesizer()
    tts.stop()
    print("[OK] SpeechSynthesizer initialized cleanly")

    model_dir = ensure_vosk_model()
    assert is_vosk_model_ready(model_dir), f"Vosk model not ready at {model_dir}"
    print(f"[OK] Vosk offline model ready: {model_dir.name}")

    # Verify stalled audio stream watchdog closes dead streams and drains stale queue frames cleanly
    wake_probe = WakeWordAssistant(on_command_text=lambda _t: None)
    assert wake_probe.STALL_TIMEOUT_SEC > 0
    closed_flag = {"stopped": False, "closed": False}

    class _StalledStream:
        def stop(self) -> None:
            closed_flag["stopped"] = True

        def close(self) -> None:
            closed_flag["closed"] = True

    wake_probe._stream = _StalledStream()
    wake_probe._audio_queue.put_nowait(b"\x00")
    wake_probe._recover_stalled_stream()
    assert closed_flag["stopped"] and closed_flag["closed"], "Stalled stream must be stopped and closed"
    assert wake_probe._stream is None, "Stream reference must clear so _open_stream reopens"
    assert wake_probe._audio_queue.empty(), "Stale frames must be drained on recovery"
    print("[OK] WakeWordAssistant stalled-stream recovery verified")

    # Verify 60Hz hum filter, symmetric AGC, and quiet-speech wake verification
    import math
    import numpy as np
    from backend.wake_assistant import _StreamingHighPassFilter, _normalize_wake_samples, _stage1_stream_gain

    hpf = _StreamingHighPassFilter(cutoff_hz=100.0, sample_rate=16000)
    t_idx = np.arange(3200, dtype=np.float32) / 16000.0
    hum_60 = (np.sin(2.0 * math.pi * 60.0 * t_idx) * 0.015 * 32768.0).astype(np.int16)
    hum_in_rms = float(np.sqrt(np.mean((hum_60.astype(np.float32) / 32768.0) ** 2)))
    hum_filtered = hpf.process(hum_60)
    hum_out_rms = float(np.sqrt(np.mean((hum_filtered.astype(np.float32) / 32768.0) ** 2)))
    assert hum_out_rms <= hum_in_rms * 0.35, f"60Hz hum must be attenuated >=9dB (in={hum_in_rms:.5f}, out={hum_out_rms:.5f})"

    speech_400 = (np.sin(2.0 * math.pi * 400.0 * t_idx) * 0.050 * 32768.0).astype(np.int16)
    speech_in_rms = float(np.sqrt(np.mean((speech_400.astype(np.float32) / 32768.0) ** 2)))
    hpf.reset()
    speech_filtered = hpf.process(speech_400)
    speech_out_rms = float(np.sqrt(np.mean((speech_filtered.astype(np.float32) / 32768.0) ** 2)))
    assert speech_out_rms >= speech_in_rms * 0.85, f"400Hz speech must pass cleanly (in={speech_in_rms:.5f}, out={speech_out_rms:.5f})"

    quiet_samples = (np.sin(2.0 * math.pi * 400.0 * t_idx) * 0.050 * 32768.0).astype(np.int16)
    quiet_in_rms = float(np.sqrt(np.mean((quiet_samples.astype(np.float32) / 32768.0) ** 2)))
    boosted = _normalize_wake_samples(quiet_samples, peak_rms=quiet_in_rms, noise_floor=0.004)
    boosted_rms = float(np.sqrt(np.mean((boosted.astype(np.float32) / 32768.0) ** 2)))
    assert boosted_rms >= 0.11, f"Quiet clear speech must normalize to ~0.13 (in={quiet_in_rms:.4f}, out={boosted_rms:.4f})"

    far_samples = (np.sin(2.0 * math.pi * 400.0 * t_idx) * 0.020 * 32768.0).astype(np.int16)
    far_in_rms = float(np.sqrt(np.mean((far_samples.astype(np.float32) / 32768.0) ** 2)))
    far_boosted = _normalize_wake_samples(far_samples, peak_rms=far_in_rms, noise_floor=0.004)
    far_boosted_rms = float(np.sqrt(np.mean((far_boosted.astype(np.float32) / 32768.0) ** 2)))
    assert far_boosted_rms >= 0.10, f"Far-field 0.014 RMS wake speech must normalize >=0.10 (in={far_in_rms:.4f}, out={far_boosted_rms:.4f})"

    quiet_room_gain = _stage1_stream_gain(noise_floor=0.0042, current_gain=2.4)
    noisy_room_gain = _stage1_stream_gain(noise_floor=0.025, current_gain=1.0)
    assert quiet_room_gain >= 2.2 and noisy_room_gain <= 1.05, f"Expected quiet boost and noisy backoff, got {quiet_room_gain}, {noisy_room_gain}"

    noise_only = (np.sin(2.0 * math.pi * 400.0 * t_idx) * 0.006 * 32768.0).astype(np.int16)
    unboosted = _normalize_wake_samples(noise_only, peak_rms=0.008, noise_floor=0.006)
    unboosted_rms = float(np.sqrt(np.mean((unboosted.astype(np.float32) / 32768.0) ** 2)))
    assert unboosted_rms < 0.012, f"Sub-threshold ambient noise must never be amplified (got rms={unboosted_rms:.4f})"

    assert wake_probe.WAKE_RING_CHUNKS >= 30, "wake_ring must retain >=3.0s so far-field prefixes + trailing words fit"
    overdriven = (np.sin(2.0 * math.pi * 400.0 * t_idx) * 0.50 * 32768.0).astype(np.int16)
    over_in_rms = float(np.sqrt(np.mean((overdriven.astype(np.float32) / 32768.0) ** 2)))
    attenuated = _normalize_wake_samples(overdriven, peak_rms=over_in_rms, noise_floor=0.01)
    attenuated_rms = float(np.sqrt(np.mean((attenuated.astype(np.float32) / 32768.0) ** 2)))
    assert attenuated_rms <= 0.13, f"Overdriven mic must still be attenuated cleanly (got rms={attenuated_rms:.4f})"

    # Negative/positive boundary checks on Stage-2 fallback (no false triggers on partial/normal chatter)
    assert wake_probe._match_wake_fallback(["ya", "dentro", "de", "poco"], "ya dentro de poco", 0.06, 0.004, 0.85, 0.90, True) is None
    assert wake_probe._match_wake_fallback(["ya", "dentro"], "ya dentro", 0.06, 0.004, 0.85, 0.85, False) is None
    assert wake_probe._match_wake_fallback(["maestro"], "maestro", 0.06, 0.004, 0.85, 0.95, True) is None
    assert wake_probe._match_wake_fallback(["hola"], "hola", 0.025, 0.004, 0.85, 0.85, True) is None
    assert wake_probe._match_wake_fallback(["hola"], "hola", 0.025, 0.004, 0.85, 0.95, False) is None
    assert wake_probe._match_wake_fallback(["hola", "como", "estas"], "hola como estas", 0.04, 0.004, 0.85, 0.99, True) is None
    ok_fb = wake_probe._match_wake_fallback(["ya", "dentro"], "ya dentro", 0.020, 0.004, 0.85, 0.90, True)
    assert ok_fb is not None and ok_fb[0] is True
    ok_prefix_fb = wake_probe._match_wake_fallback(["hola"], "hola", 0.020, 0.004, 0.85, 0.96, True)
    assert ok_prefix_fb is not None and ok_prefix_fb[0] is True
    ok_bare_fb = wake_probe._match_wake_fallback([], "", 0.018, 0.004, 0.85, 0.95, True)
    assert ok_bare_fb is not None and ok_bare_fb[0] is True
    ok_hola_trop = wake_probe._match_wake_fallback(["hola", "trop"], "hola trop", 0.15, 0.004, 0.85, 1.00, True)
    assert ok_hola_trop is not None and ok_hola_trop[0] is True
    assert wake_probe._match_wake_fallback(["hola", "trop"], "hola trop", 0.15, 0.004, 0.85, 0.70, True) is None
    print("[OK] WakeWordAssistant 60Hz hum filter, far-field AGC, stream gain, ring budget, and fallback guards verified")

    # Verify command VAD hysteresis, extended pause/max budgets, and peak-safe command PCM normalization
    from backend.wake_assistant import _compute_cmd_thresholds, _normalize_command_pcm

    assert wake_probe.CMD_SILENCE_TIMEOUT_SEC >= 1.75, "Command silence timeout must tolerate brief natural pauses"
    assert wake_probe.CMD_MAX_DURATION_SEC >= 18.0, "Command max duration must support multi-clause sentences"
    quiet_start, quiet_keep = _compute_cmd_thresholds(wake_voice_rms=0.022, bg_median=0.0045, noise_floor=0.0040)
    assert 0.0085 <= quiet_start <= 0.011, f"Expected far-field quiet start threshold, got {quiet_start}"
    assert 0.0068 <= quiet_keep < quiet_start, f"Expected hysteresis keep < start above noise floor, got keep={quiet_keep} start={quiet_start}"
    noisy_start, noisy_keep = _compute_cmd_thresholds(wake_voice_rms=0.060, bg_median=0.045, noise_floor=0.035)
    assert noisy_keep >= 0.045 and noisy_keep <= noisy_start, f"Expected noisy keep >= bg_median and <= start, got keep={noisy_keep} start={noisy_start}"

    quiet_cmd = (np.sin(2.0 * math.pi * 400.0 * np.arange(8000, dtype=np.float32) / 16000.0) * 0.042 * 32768.0).astype(np.int16)
    far_cmd = (np.sin(2.0 * math.pi * 400.0 * np.arange(8000, dtype=np.float32) / 16000.0) * 0.022 * 32768.0).astype(np.int16)
    burst_cmd = quiet_cmd.copy()
    burst_cmd[:1600] = (np.sin(2.0 * math.pi * 400.0 * np.arange(1600, dtype=np.float32) / 16000.0) * 0.30 * 32768.0).astype(np.int16)
    norm_quiet = np.frombuffer(_normalize_command_pcm(quiet_cmd.tobytes(), noise_floor=0.004), dtype=np.int16)
    norm_quiet_rms = float(np.sqrt(np.mean((norm_quiet.astype(np.float32) / 32768.0) ** 2)))
    assert norm_quiet_rms >= 0.10, f"Quiet command PCM must normalize toward ~0.14 RMS (got {norm_quiet_rms:.4f})"
    norm_far = np.frombuffer(_normalize_command_pcm(far_cmd.tobytes(), noise_floor=0.004), dtype=np.int16)
    norm_far_rms = float(np.sqrt(np.mean((norm_far.astype(np.float32) / 32768.0) ** 2)))
    assert norm_far_rms >= 0.11, f"Far-field 0.015 RMS command PCM must normalize >=0.11 (got {norm_far_rms:.4f})"
    norm_burst = np.frombuffer(_normalize_command_pcm(burst_cmd.tobytes(), noise_floor=0.004), dtype=np.int16)
    norm_burst_tail_rms = float(np.sqrt(np.mean((norm_burst[1600:].astype(np.float32) / 32768.0) ** 2)))
    norm_burst_peak = float(np.max(np.abs(norm_burst.astype(np.float32))) / 32768.0)
    assert norm_burst_tail_rms >= 0.065 and norm_burst_peak <= 0.94, f"Burst+soft-tail must boost tail without clipping (tail={norm_burst_tail_rms:.4f}, peak={norm_burst_peak:.4f})"
    norm_noise = np.frombuffer(_normalize_command_pcm(noise_only.tobytes(), noise_floor=0.004), dtype=np.int16)
    norm_noise_rms = float(np.sqrt(np.mean((norm_noise.astype(np.float32) / 32768.0) ** 2)))
    assert norm_noise_rms < 0.010, f"Ambient noise-only command PCM must not be boosted (got {norm_noise_rms:.4f})"
    quiet_room_speech = (np.sin(2.0 * math.pi * 400.0 * np.arange(8000, dtype=np.float32) / 16000.0) * 0.0078 * 32768.0).astype(np.int16)
    norm_qr = np.frombuffer(_normalize_command_pcm(quiet_room_speech.tobytes(), noise_floor=0.0022), dtype=np.int16)
    norm_qr_rms = float(np.sqrt(np.mean((norm_qr.astype(np.float32) / 32768.0) ** 2)))
    assert norm_qr_rms >= 0.040, f"Soft 0.0055 RMS speech in 0.0022 quiet room must receive 8x boost (got {norm_qr_rms:.4f})"
    norm_over = np.frombuffer(_normalize_command_pcm(overdriven.tobytes(), noise_floor=0.01), dtype=np.int16)
    norm_over_rms = float(np.sqrt(np.mean((norm_over.astype(np.float32) / 32768.0) ** 2)))
    assert norm_over_rms <= 0.135, f"Overdriven command PCM must be attenuated cleanly (got {norm_over_rms:.4f})"

    # Verify continuous post-wake speech handover, pre-chime queue rescue, quiet far-field VAD, and TTS unmute
    from backend.wake_assistant import (
        _StreamingHighPassFilter as _WakeHpf,
        _collect_pre_chime_speech,
        _extract_post_wake_samples,
        _should_rescue_quiet_command,
    )

    t_2s = np.arange(32000, dtype=np.float32) / 16000.0
    cont_buf = (np.sin(2.0 * math.pi * 400.0 * t_2s) * 0.002 * 32768.0).astype(np.int16)
    cont_buf[14400:28800] = (np.sin(2.0 * math.pi * 400.0 * t_2s[:14400]) * 0.025 * 32768.0).astype(np.int16)
    wake_words = [
        {"word": "hola", "start": 0.15, "end": 0.42, "conf": 0.95},
        {"word": "astro", "start": 0.45, "end": 0.78, "conf": 0.96},
        {"word": "abre", "start": 0.92, "end": 1.35, "conf": 0.92},
    ]
    post_tail = _extract_post_wake_samples(
        cont_buf,
        words=wake_words,
        wake_end_sec=0.78,
        wake_word="astro",
        min_speech_rms=0.006,
    )
    assert post_tail is not None and post_tail.size >= 14000, f"Continuous speech after 'astro' must be preserved, got {None if post_tail is None else post_tail.size}"

    paused_buf = (np.sin(2.0 * math.pi * 400.0 * t_2s[:22400]) * 0.0018 * 32768.0).astype(np.int16)
    paused_words = [
        {"word": "hola", "start": 0.15, "end": 0.42, "conf": 0.95},
        {"word": "astro", "start": 0.45, "end": 0.78, "conf": 0.96},
    ]
    assert _extract_post_wake_samples(
        paused_buf,
        words=paused_words,
        wake_end_sec=0.78,
        wake_word="astro",
        min_speech_rms=0.006,
    ) is None, "Silent pause after 'astro' must not inject phantom pre-roll"

    # Pre-chime queue chunks recorded during Stage-2 verification must be retained when they contain speech
    q_hpf = _WakeHpf(cutoff_hz=100.0, sample_rate=16000)
    speech_chunk = (np.sin(2.0 * math.pi * 400.0 * np.arange(1600, dtype=np.float32) / 16000.0) * 0.022 * 32768.0).astype(np.int16)
    silent_chunk = (np.sin(2.0 * math.pi * 400.0 * np.arange(1600, dtype=np.float32) / 16000.0) * 0.0018 * 32768.0).astype(np.int16)
    wake_probe._drain_audio_queue()
    wake_probe._audio_queue.put_nowait(speech_chunk)
    wake_probe._audio_queue.put_nowait(silent_chunk)
    kept_pre = _collect_pre_chime_speech(
        wake_probe._audio_queue,
        q_hpf,
        speech_thresh=0.006,
        force_keep=False,
    )
    assert len(kept_pre) == 2, f"Speech arriving during Stage-2 verification must not be drained away (got {len(kept_pre)})"

    wake_probe._drain_audio_queue()
    wake_probe._audio_queue.put_nowait(silent_chunk)
    kept_silent = _collect_pre_chime_speech(
        wake_probe._audio_queue,
        q_hpf,
        speech_thresh=0.006,
        force_keep=False,
    )
    assert kept_silent == [], f"Pure silence in pre-chime queue must not start capture (got {len(kept_silent)})"

    soft_start, soft_keep = _compute_cmd_thresholds(wake_voice_rms=0.0097, bg_median=0.0025, noise_floor=0.0025)
    assert soft_start <= 0.0068 and soft_keep <= 0.0055, f"Quiet far-field wake (0.0097) needs lower start/keep floors, got start={soft_start}, keep={soft_keep}"

    soft_cmd = (np.sin(2.0 * math.pi * 400.0 * np.arange(8000, dtype=np.float32) / 16000.0) * 0.0065 * 32768.0).astype(np.int16)
    assert _should_rescue_quiet_command(soft_cmd, noise_floor=0.0025, decoded_words=[{"word": "abre"}]) is True
    room_silence = (np.sin(2.0 * math.pi * 400.0 * np.arange(8000, dtype=np.float32) / 16000.0) * 0.0018 * 32768.0).astype(np.int16)
    assert _should_rescue_quiet_command(room_silence, noise_floor=0.0025, decoded_words=[]) is False
    hum_only = (np.sin(2.0 * math.pi * 60.0 * np.arange(8000, dtype=np.float32) / 16000.0) * 0.020 * 32768.0).astype(np.int16)
    assert _should_rescue_quiet_command(hum_only, noise_floor=0.0025, decoded_words=[]) is False

    wake_probe.mute_for(12.0)
    wake_probe.set_mute_for(0.2)
    assert wake_probe._mute_until <= time.time() + 0.5, "set_mute_for after TTS end must release long 12s safety mute"

    print("[OK] Command VAD hysteresis and peak-safe PCM normalization verified")

    from backend.startup import build_startup_command, get_launcher_vbs_path

    startup_cmd = build_startup_command(PROJECT_ROOT)
    vbs_file = get_launcher_vbs_path()
    assert vbs_file.exists() and "launch_astro.vbs" in startup_cmd, f"Unexpected startup cmd: {startup_cmd}"
    vbs_txt = vbs_file.read_text(encoding="ascii", errors="ignore")
    assert "app.py" in vbs_txt and "--from-startup" in vbs_txt, "VBS launcher missing app.py or --from-startup"
    print(f"[OK] Windows startup enabled: {is_startup_enabled()}")

    # Verify GitHub auto-updater (SHA validation, Zip-Slip rejection, syntax gate, atomic install, .venv preservation)
    import io
    import zipfile
    from backend.updater import (
        check_and_install_update,
        is_valid_sha,
        resolve_effective_local_sha,
        safe_extract_zip,
        validate_github_https_url,
    )
    from backend.version import APP_VERSION, GITHUB_BRANCH, GITHUB_OWNER, GITHUB_REPO

    assert APP_VERSION and GITHUB_OWNER == "Nocudo" and GITHUB_REPO == "Astro-Antigravity-Assistant"
    assert GITHUB_BRANCH == "main"
    sha_v1 = "1" * 40
    sha_v2 = "2" * 40
    sha_bad_py = "3" * 40
    assert is_valid_sha(sha_v1) and not is_valid_sha("not-a-sha") and not is_valid_sha("A" * 40)
    assert validate_github_https_url("https://github.com/Nocudo/Astro-Antigravity-Assistant/archive/main.zip")
    try:
        validate_github_https_url("http://evil.example.com/archive.zip")
        raise AssertionError("Must reject non-GitHub or insecure HTTP URLs")
    except ValueError:
        pass

    with tempfile.TemporaryDirectory() as u_tmp:
        ut = Path(u_tmp)
        repo_dir = ut / "install"
        (repo_dir / "backend").mkdir(parents=True)
        (repo_dir / "ui").mkdir(parents=True)
        (repo_dir / ".venv").mkdir()
        (repo_dir / "models").mkdir()
        (repo_dir / "app.py").write_text("print('v1')\n", encoding="utf-8")
        (repo_dir / "requirements.txt").write_text("pywebview>=6.0\n", encoding="utf-8")
        (repo_dir / "backend" / "__init__.py").write_text("", encoding="utf-8")
        (repo_dir / "backend" / "version.py").write_text('APP_VERSION = "1.0.0"\n', encoding="utf-8")
        (repo_dir / "backend" / "obsolete.py").write_text("# old file\n", encoding="utf-8")
        (repo_dir / "ui" / "index.html").write_text("<html>v1</html>\n", encoding="utf-8")
        (repo_dir / ".venv" / "keep.txt").write_text("keep-venv", encoding="utf-8")
        (repo_dir / "models" / "keep.bin").write_text("keep-model", encoding="utf-8")
        (repo_dir / "custom_local.lnk").write_text("shortcut", encoding="utf-8")
        state_file = ut / "update_state.json"

        assert resolve_effective_local_sha(repo_dir, {"installed_sha": sha_v1, "base_git_head": None, "project_root": str(repo_dir.resolve())}, None) == sha_v1
        assert resolve_effective_local_sha(repo_dir, {"installed_sha": sha_v1, "base_git_head": "a" * 40, "project_root": str(repo_dir.resolve())}, "b" * 40) == "b" * 40
        assert resolve_effective_local_sha(repo_dir, {"installed_sha": sha_v2, "base_git_head": "a" * 40, "project_root": str(repo_dir.resolve())}, "a" * 40) == sha_v2

        # Zip-Slip traversal protection
        slip_zip = ut / "slip.zip"
        with zipfile.ZipFile(slip_zip, "w") as zf:
            zf.writestr("Astro-root/../../escaped.txt", "pwned")
        try:
            safe_extract_zip(slip_zip, ut / "slip_out")
            raise AssertionError("safe_extract_zip must reject path traversal")
        except ValueError:
            pass

        def _build_archive_bytes(sha: str, app_src: str, ver: str, include_new: bool = True) -> bytes:
            bio = io.BytesIO()
            prefix = f"Nocudo-Astro-Antigravity-Assistant-{sha[:7]}"
            with zipfile.ZipFile(bio, "w") as zf:
                zf.writestr(f"{prefix}/app.py", app_src)
                zf.writestr(f"{prefix}/requirements.txt", "pywebview>=6.0\n")
                zf.writestr(f"{prefix}/backend/__init__.py", "")
                zf.writestr(f"{prefix}/backend/version.py", f'APP_VERSION = "{ver}"\n')
                if include_new:
                    zf.writestr(f"{prefix}/backend/new_feature.py", "VALUE = 42\n")
                zf.writestr(f"{prefix}/ui/index.html", f"<html>{ver}</html>\n")
            return bio.getvalue()

        mock_remote = {"sha": sha_bad_py, "archive": _build_archive_bytes(sha_bad_py, "def broken(:\n", "9.9.9")}

        class _MockGhHandler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *_args: Any) -> None:
                return

            def do_GET(self) -> None:
                if self.path.endswith("/commits/main"):
                    body = json.dumps({"sha": mock_remote["sha"], "commit": {"message": "Update test"}}).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                elif self.path.endswith(f"/{mock_remote['sha']}.zip"):
                    blob = mock_remote["archive"]
                    self.send_response(200)
                    self.send_header("Content-Type", "application/zip")
                    self.send_header("Content-Length", str(len(blob)))
                    self.end_headers()
                    self.wfile.write(blob)
                else:
                    self.send_response(404)
                    self.end_headers()

        gh_srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _MockGhHandler)
        threading.Thread(target=gh_srv.serve_forever, daemon=True).start()
        try:
            gh_base = f"http://127.0.0.1:{gh_srv.server_address[1]}"
            # 1) Corrupted upstream Python must fail syntax check and NOT overwrite live files
            bad_res = check_and_install_update(
                project_root=repo_dir,
                state_path=state_file,
                staging_root=ut / "staging",
                commits_url=f"{gh_base}/repos/Nocudo/Astro-Antigravity-Assistant/commits/main",
                archive_url_template=f"{gh_base}/Nocudo/Astro-Antigravity-Assistant/archive/{{sha}}.zip",
                allow_untrusted_urls=True,
                prev_files_seed=["app.py", "backend/obsolete.py"],
            )
            assert bad_res["ok"] is False and bad_res["status"] == "error"
            assert (repo_dir / "app.py").read_text(encoding="utf-8") == "print('v1')\n"

            # 2) Valid upstream update applies atomically, preserves .venv/models/.lnk, removes obsolete tracked file
            mock_remote["sha"] = sha_v2
            mock_remote["archive"] = _build_archive_bytes(sha_v2, "print('v2')\n", "1.2.0")
            ok_res = check_and_install_update(
                project_root=repo_dir,
                state_path=state_file,
                staging_root=ut / "staging",
                commits_url=f"{gh_base}/repos/Nocudo/Astro-Antigravity-Assistant/commits/main",
                archive_url_template=f"{gh_base}/Nocudo/Astro-Antigravity-Assistant/archive/{{sha}}.zip",
                allow_untrusted_urls=True,
                force=True,
                prev_files_seed=["app.py", "backend/obsolete.py"],
            )
            assert ok_res["ok"] is True and ok_res["status"] == "updated", f"Expected updated, got {ok_res}"
            assert ok_res["version"] == "1.2.0"
            assert (repo_dir / "app.py").read_text(encoding="utf-8") == "print('v2')\n"
            assert (repo_dir / "backend" / "new_feature.py").is_file()
            assert not (repo_dir / "backend" / "obsolete.py").exists()
            assert (repo_dir / ".venv" / "keep.txt").read_text(encoding="utf-8") == "keep-venv"
            assert (repo_dir / "models" / "keep.bin").read_text(encoding="utf-8") == "keep-model"
            assert (repo_dir / "custom_local.lnk").read_text(encoding="utf-8") == "shortcut"

            # 3) Immediate second check sees sha_v2 already installed -> up_to_date
            again_res = check_and_install_update(
                project_root=repo_dir,
                state_path=state_file,
                staging_root=ut / "staging",
                commits_url=f"{gh_base}/repos/Nocudo/Astro-Antigravity-Assistant/commits/main",
                archive_url_template=f"{gh_base}/Nocudo/Astro-Antigravity-Assistant/archive/{{sha}}.zip",
                allow_untrusted_urls=True,
            )
            assert again_res["ok"] is True and again_res["status"] == "up_to_date", f"Expected up_to_date, got {again_res}"
        finally:
            gh_srv.shutdown()
            gh_srv.server_close()

    print("[OK] GitHub auto-updater integrity, Zip-Slip, syntax gate, and atomic apply verified")
    print("=== ALL SELF-TESTS PASSED ===")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=APP_DISPLAY_NAME)
    parser.add_argument("--enable-startup", action="store_true", help="Activar inicio automático con Windows")
    parser.add_argument("--disable-startup", action="store_true", help="Quitar del inicio automático de Windows")
    parser.add_argument("--status-startup", action="store_true", help="Consultar si inicia con Windows")
    parser.add_argument("--self-test", action="store_true", help="Ejecutar pruebas automáticas sin ventana")
    parser.add_argument("--from-startup", action="store_true", help="Lanzado automáticamente al iniciar Windows")
    parser.add_argument("--post-update", action="store_true", help="Reinicio automático tras aplicar actualización")
    parser.add_argument("--check-update", action="store_true", help="Buscar e instalar actualización desde GitHub")
    args = parser.parse_args()

    if args.enable_startup:
        ok, msg = set_startup_enabled(True, PROJECT_ROOT)
        print(msg)
        return 0 if ok else 1
    if args.disable_startup:
        ok, msg = set_startup_enabled(False, PROJECT_ROOT)
        print(msg)
        return 0 if ok else 1
    if args.status_startup:
        print("ENABLED" if is_startup_enabled() else "DISABLED")
        return 0
    if args.check_update:
        res = check_and_install_update(PROJECT_ROOT, force=True)
        print(json.dumps(res, ensure_ascii=False))
        return 0 if res.get("ok") else 1
    if args.self_test:
        return run_self_test()

    return AssistantApp().run(from_startup=args.from_startup, post_update=args.post_update)


if __name__ == "__main__":
    raise SystemExit(main())
