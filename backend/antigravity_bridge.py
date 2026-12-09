"""Bridge to the normal Antigravity Desktop App (Antigravity.exe) via Win32 & UI Automation (no CLI)."""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import logging
import os
import subprocess
import threading
import time
from pathlib import Path
from typing import Any

import psutil
import win32clipboard
import win32con
import win32gui

LOG = logging.getLogger("antigravity_assistant.bridge")

ANTIGRAVITY_EXE = Path.home() / "AppData" / "Local" / "Programs" / "antigravity" / "Antigravity.exe"

# Win32 SendInput structures + silent background PostMessage constants
INPUT_KEYBOARD = 1
KEYEVENTF_KEYUP = 0x0002
VK_CONTROL = 0x11
VK_RETURN = 0x0D
VK_V = 0x56
VK_N = 0x4E

GWL_EXSTYLE = -20
WS_EX_LAYERED = 0x00080000
WS_EX_NOACTIVATE = 0x08000000
LWA_ALPHA = 0x02

SW_SHOWNOACTIVATE = 4
SW_SHOW = 5
SW_MINIMIZE = 6
SW_SHOWMINNOACTIVE = 7
SW_RESTORE = 9
HWND_BOTTOM = 1
GW_HWNDPREV = 3

SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOACTIVATE = 0x0010

WM_ACTIVATE = 0x0006
WM_SETFOCUS = 0x0007
WM_GETOBJECT = 0x003D
WM_KEYDOWN = 0x0100
WM_KEYUP = 0x0101
WM_CHAR = 0x0102
WM_LBUTTONDOWN = 0x0201
WM_LBUTTONUP = 0x0202
MK_LBUTTON = 0x0001
OBJID_CLIENT = -4
SMTO_ABORTIFHUNG = 0x0002

STARTF_USESHOWWINDOW = 0x00000001


class _KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wt.WORD),
        ("wScan", wt.WORD),
        ("dwFlags", wt.DWORD),
        ("time", wt.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class _MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wt.LONG),
        ("dy", wt.LONG),
        ("mouseData", wt.DWORD),
        ("dwFlags", wt.DWORD),
        ("time", wt.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("ki", _KEYBDINPUT), ("mi", _MOUSEINPUT)]


class _INPUT(ctypes.Structure):
    _fields_ = [("type", wt.DWORD), ("union", _INPUTUNION)]


def _send_key_combo(*vks: int) -> None:
    user32 = ctypes.windll.user32
    events: list[_INPUT] = []
    for vk in vks:
        events.append(_INPUT(type=INPUT_KEYBOARD, union=_INPUTUNION(ki=_KEYBDINPUT(wVk=vk, dwFlags=0))))
    for vk in reversed(vks):
        events.append(
            _INPUT(type=INPUT_KEYBOARD, union=_INPUTUNION(ki=_KEYBDINPUT(wVk=vk, dwFlags=KEYEVENTF_KEYUP)))
        )
    arr = (_INPUT * len(events))(*events)
    user32.SendInput(len(events), ctypes.byref(arr), ctypes.sizeof(_INPUT))


def _click_screen_point(x: int, y: int) -> None:
    user32 = ctypes.windll.user32
    user32.SetCursorPos(int(x), int(y))
    time.sleep(0.03)
    user32.mouse_event(0x0002, 0, 0, 0, 0)  # MOUSEEVENTF_LEFTDOWN
    time.sleep(0.02)
    user32.mouse_event(0x0004, 0, 0, 0, 0)  # MOUSEEVENTF_LEFTUP


def _get_clipboard_text() -> str | None:
    try:
        win32clipboard.OpenClipboard()
        try:
            if win32clipboard.IsClipboardFormatAvailable(win32con.CF_UNICODETEXT):
                return str(win32clipboard.GetClipboardData(win32con.CF_UNICODETEXT))
        finally:
            win32clipboard.CloseClipboard()
    except Exception:
        pass
    return None


def _set_clipboard_text(text: str) -> bool:
    for _ in range(4):
        try:
            win32clipboard.OpenClipboard()
            try:
                win32clipboard.EmptyClipboard()
                win32clipboard.SetClipboardData(win32con.CF_UNICODETEXT, text)
                return True
            finally:
                win32clipboard.CloseClipboard()
        except Exception:
            time.sleep(0.04)
    return False


def _get_antigravity_pids() -> set[int]:
    pids: set[int] = set()
    my_pid = os.getpid()
    for p in psutil.process_iter(["pid", "name"]):
        try:
            name = (p.info.get("name") or "").lower()
            if name == "antigravity.exe" and p.info["pid"] != my_pid:
                pids.add(int(p.info["pid"]))
        except Exception:
            continue
    return pids


def find_antigravity_window() -> int | None:
    """Locate the main visible window HWND of the Antigravity Desktop App."""
    pids = _get_antigravity_pids()
    if not pids:
        return None

    user32 = ctypes.windll.user32
    WNDENUMPROC = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
    candidates: list[tuple[int, int]] = []  # (area, hwnd)

    def _cb(hwnd: int, _lp: int) -> bool:
        pid = wt.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value not in pids:
            return True
        if not user32.IsWindowVisible(hwnd):
            return True
        cls = ctypes.create_unicode_buffer(128)
        user32.GetClassNameW(hwnd, cls, 128)
        if cls.value != "Chrome_WidgetWin_1":
            return True
        if user32.IsIconic(hwnd) and user32.GetWindowTextLengthW(hwnd) > 0:
            candidates.append((100_000, hwnd))
            return True
        rect = wt.RECT()
        user32.GetWindowRect(hwnd, ctypes.byref(rect))
        w = rect.right - rect.left
        h = rect.bottom - rect.top
        if w >= 280 and h >= 200:
            candidates.append((w * h, hwnd))
        return True

    user32.EnumWindows(WNDENUMPROC(_cb), 0)
    if not candidates:
        return None
    candidates.sort(reverse=True)
    return candidates[0][1]


def is_antigravity_running() -> bool:
    return find_antigravity_window() is not None or bool(_get_antigravity_pids())


def _ensure_antigravity_window_state(
    launch_if_closed: bool = True,
    start_minimized: bool = False,
) -> tuple[int | None, bool]:
    """Return (hwnd, just_launched) for the main Antigravity Desktop window."""
    hwnd = find_antigravity_window()
    if hwnd:
        return hwnd, False
    if not launch_if_closed or not ANTIGRAVITY_EXE.exists():
        return None, False
    try:
        si = None
        if start_minimized:
            si = subprocess.STARTUPINFO()
            si.dwFlags |= STARTF_USESHOWWINDOW
            si.wShowWindow = SW_SHOWMINNOACTIVE
        subprocess.Popen([str(ANTIGRAVITY_EXE)], startupinfo=si, close_fds=True)
    except Exception:
        return None, False
    deadline = time.time() + 10.0
    while time.time() < deadline:
        time.sleep(0.35)
        hwnd = find_antigravity_window()
        if hwnd:
            return hwnd, True
    return None, False


def ensure_antigravity_window(launch_if_closed: bool = True, start_minimized: bool = False) -> int | None:
    hwnd, _ = _ensure_antigravity_window_state(
        launch_if_closed=launch_if_closed,
        start_minimized=start_minimized,
    )
    return hwnd


def _chat_input_wait_schedule(just_launched: bool) -> tuple[int, float]:
    """Return (attempts, delay_sec) to wait for the Electron chat composer to mount."""
    if just_launched:
        return 28, 0.50
    return 5, 0.25


def _wait_for_chat_input(
    win: Any,
    win_rect: tuple[int, int, int, int],
    just_launched: bool,
) -> tuple[Any | None, tuple[int, int, int, int]]:
    attempts, delay = _chat_input_wait_schedule(just_launched)
    cur_rect = win_rect
    for attempt in range(attempts):
        chat_input = _find_chat_input(win, cur_rect)
        if chat_input is not None:
            return chat_input, cur_rect
        if attempt < attempts - 1:
            time.sleep(delay)
            try:
                wr = win.rectangle()
                cur_rect = (wr.left, wr.top, wr.right, wr.bottom)
            except Exception:
                pass
    return None, cur_rect


def _ensure_dpi_aware() -> None:
    try:
        ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    except Exception:
        pass


def _restore_foreground_quietly(target_hwnd: int) -> None:
    """Restore foreground to the user's prior active window without un-minimizing anything."""
    if not target_hwnd:
        return
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    try:
        if not user32.IsWindow(target_hwnd) or user32.IsIconic(target_hwnd):
            return
        fg = user32.GetForegroundWindow()
        if fg == target_hwnd:
            return
        fg_tid = user32.GetWindowThreadProcessId(fg, None) if fg else 0
        cur_tid = kernel32.GetCurrentThreadId()
        tgt_tid = user32.GetWindowThreadProcessId(target_hwnd, None)
        att_fg = bool(user32.AttachThreadInput(cur_tid, fg_tid, True)) if (fg_tid and fg_tid != cur_tid) else False
        att_tgt = bool(user32.AttachThreadInput(cur_tid, tgt_tid, True)) if (tgt_tid and tgt_tid != cur_tid) else False
        try:
            user32.SetForegroundWindow(target_hwnd)
        finally:
            if att_tgt:
                user32.AttachThreadInput(cur_tid, tgt_tid, False)
            if att_fg:
                user32.AttachThreadInput(cur_tid, fg_tid, False)
    except Exception:
        pass


def _list_render_hwnds(hwnd: int) -> list[tuple[int, wt.RECT]]:
    """Return all Chrome_RenderWidgetHostHWND children and their screen rects."""
    _ensure_dpi_aware()
    user32 = ctypes.windll.user32
    WNDENUMPROC = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
    matches: list[tuple[int, wt.RECT]] = []

    def _cb(ch: int, _lp: int) -> bool:
        cls = ctypes.create_unicode_buffer(128)
        user32.GetClassNameW(ch, cls, 128)
        if cls.value == "Chrome_RenderWidgetHostHWND":
            rect = wt.RECT()
            user32.GetWindowRect(ch, ctypes.byref(rect))
            matches.append((ch, rect))
        return True

    user32.EnumChildWindows(hwnd, WNDENUMPROC(_cb), 0)
    return matches


def _find_render_hwnd(hwnd: int, screen_x: int | None = None, screen_y: int | None = None) -> int:
    """Locate the Chrome_RenderWidgetHostHWND covering (screen_x, screen_y) inside Antigravity."""
    entries = _list_render_hwnds(hwnd)
    if screen_x is not None and screen_y is not None:
        for ch, rect in entries:
            if rect.left <= screen_x <= rect.right and rect.top <= screen_y <= rect.bottom:
                return ch
    return entries[0][0] if entries else hwnd


def _notify_chromium_accessibility(hwnd: int) -> None:
    """Nudge Chromium/Electron HWND and render hosts with WM_GETOBJECT(OBJID_CLIENT) to wake AXTree."""
    user32 = ctypes.windll.user32
    targets = [hwnd, *(ch for ch, _ in _list_render_hwnds(hwnd))]
    for target in targets:
        try:
            res = ctypes.c_size_t()
            user32.SendMessageTimeoutW(
                target,
                WM_GETOBJECT,
                0,
                OBJID_CLIENT,
                SMTO_ABORTIFHUNG,
                220,
                ctypes.byref(res),
            )
        except Exception:
            continue


class _SilentWindowSession:
    """Temporarily exposes a minimized Chromium window behind all windows with zero focus steal."""

    def __init__(self, hwnd: int) -> None:
        self.hwnd = hwnd
        self.user32 = ctypes.windll.user32
        self.was_iconic = False
        self.fg_before = 0
        self.agy_was_fg = False
        self.orig_exstyle = 0
        self.prev_z = 0
        self._non_zero_alpha = False

    def __enter__(self) -> "_SilentWindowSession":
        _ensure_dpi_aware()
        u32 = self.user32
        self.was_iconic = bool(u32.IsIconic(self.hwnd))
        self.fg_before = int(u32.GetForegroundWindow() or 0)
        self.agy_was_fg = (self.fg_before == self.hwnd)
        self.orig_exstyle = int(u32.GetWindowLongW(self.hwnd, GWL_EXSTYLE))
        self.prev_z = 0 if self.was_iconic else int(u32.GetWindow(self.hwnd, GW_HWNDPREV) or 0)

        if self.was_iconic:
            u32.SetWindowLongW(
                self.hwnd,
                GWL_EXSTYLE,
                self.orig_exstyle | WS_EX_LAYERED | WS_EX_NOACTIVATE,
            )
            u32.SetLayeredWindowAttributes(self.hwnd, 0, 0, LWA_ALPHA)
            u32.ShowWindow(self.hwnd, SW_SHOWNOACTIVATE)
            u32.SetWindowPos(
                self.hwnd,
                HWND_BOTTOM,
                0,
                0,
                0,
                0,
                SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE,
            )
            self._wait_for_render_host()
        elif not self.agy_was_fg:
            u32.SetWindowLongW(self.hwnd, GWL_EXSTYLE, self.orig_exstyle | WS_EX_NOACTIVATE)
        return self

    def _wait_for_render_host(self, timeout_sec: float = 0.90) -> None:
        """Wait briefly for minimized Chromium to re-attach Chrome_RenderWidgetHostHWND."""
        deadline = time.time() + timeout_sec
        time.sleep(0.24)
        while time.time() < deadline:
            if _list_render_hwnds(self.hwnd):
                break
            time.sleep(0.06)
        self.reassert_background()

    def ensure_non_zero_alpha(self) -> None:
        """Escalate from alpha=0 to visually imperceptible alpha=1 if Chromium withholds UIA at 0."""
        if not self.was_iconic or self._non_zero_alpha:
            return
        self.user32.SetLayeredWindowAttributes(self.hwnd, 0, 1, LWA_ALPHA)
        self._non_zero_alpha = True
        self.reassert_background()

    def reassert_background(self) -> None:
        """Undo any internal focus/z-order jump triggered by Electron handlers while keeping Antigravity behind/invisible."""
        if self.agy_was_fg:
            return
        u32 = self.user32
        if self.was_iconic:
            insert_after = HWND_BOTTOM
        elif self.prev_z and u32.IsWindow(self.prev_z) and self.prev_z != self.hwnd:
            insert_after = self.prev_z
        elif self.fg_before and u32.IsWindow(self.fg_before) and self.fg_before != self.hwnd:
            insert_after = self.fg_before
        else:
            insert_after = HWND_BOTTOM

        u32.SetWindowPos(
            self.hwnd,
            insert_after,
            0,
            0,
            0,
            0,
            SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE,
        )
        if u32.GetForegroundWindow() == self.hwnd:
            _restore_foreground_quietly(self.fg_before)

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        u32 = self.user32
        try:
            u32.PostMessageW(self.hwnd, WM_ACTIVATE, 0, 0)
        except Exception:
            pass

        if self.was_iconic:
            try:
                u32.ShowWindow(self.hwnd, SW_SHOWMINNOACTIVE)
            except Exception:
                pass
            try:
                u32.SetLayeredWindowAttributes(self.hwnd, 0, 255, LWA_ALPHA)
                u32.SetWindowLongW(self.hwnd, GWL_EXSTYLE, self.orig_exstyle)
            except Exception:
                pass
        else:
            try:
                u32.SetWindowLongW(self.hwnd, GWL_EXSTYLE, self.orig_exstyle)
            except Exception:
                pass
            self.reassert_background()

        if not self.agy_was_fg and u32.GetForegroundWindow() == self.hwnd:
            _restore_foreground_quietly(self.fg_before)


def focus_hwnd(hwnd: int) -> bool:
    """Bring an existing desktop window cleanly to foreground on Windows 11."""
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    was_iconic = False
    try:
        was_iconic = bool(user32.IsIconic(hwnd))
        if was_iconic:
            user32.ShowWindow(hwnd, 9)  # SW_RESTORE
        else:
            user32.ShowWindow(hwnd, 5)  # SW_SHOW

        fg = user32.GetForegroundWindow()
        fg_tid = user32.GetWindowThreadProcessId(fg, None) if fg else 0
        cur_tid = kernel32.GetCurrentThreadId()
        tgt_tid = user32.GetWindowThreadProcessId(hwnd, None)

        attached_fg = False
        attached_tgt = False
        if fg_tid and fg_tid != cur_tid:
            attached_fg = bool(user32.AttachThreadInput(cur_tid, fg_tid, True))
        if tgt_tid and tgt_tid != cur_tid:
            attached_tgt = bool(user32.AttachThreadInput(cur_tid, tgt_tid, True))
        try:
            user32.BringWindowToTop(hwnd)
            user32.SetForegroundWindow(hwnd)
        finally:
            if attached_tgt:
                user32.AttachThreadInput(cur_tid, tgt_tid, False)
            if attached_fg:
                user32.AttachThreadInput(cur_tid, fg_tid, False)
        if was_iconic:
            time.sleep(0.30)
        return True
    except Exception:
        try:
            win32gui.SetForegroundWindow(hwnd)
            if was_iconic:
                time.sleep(0.30)
            return True
        except Exception:
            return False


def _connect_uia_window(hwnd: int) -> Any:
    """Connect pywinauto UIA lazily inside the caller thread to avoid COM conflicts with pywebview."""
    import comtypes

    try:
        comtypes.CoInitialize()
    except Exception:
        pass
    from pywinauto import Application

    app = Application(backend="uia").connect(handle=hwnd)
    return app.window(handle=hwnd)


def _find_sidebar_item(win: Any, text_match: str, win_rect: tuple[int, int, int, int]) -> Any | None:
    target = text_match.strip().lower()
    if not target:
        return None
    short_target = target[:24]
    w_left, _w_top, w_right, _w_bottom = win_rect
    sidebar_max_x = w_left + int((w_right - w_left) * 0.42)

    best = None
    best_score = -1
    for ctype in ("Button", "ListItem", "TreeItem", "Text", "Hyperlink"):
        try:
            elems = win.descendants(control_type=ctype)
        except Exception:
            continue
        for el in elems:
            try:
                name = (el.window_text() or "").strip()
                if not name:
                    continue
                low = name.lower()
                if target == low:
                    score = 100
                elif target in low or low in target:
                    score = 80
                elif len(short_target) >= 8 and short_target in low:
                    score = 65
                else:
                    continue
                r = el.rectangle()
                if r.width() <= 0 or r.height() <= 0:
                    continue
                if r.left <= sidebar_max_x:
                    score += 30
                if score > best_score:
                    best_score = score
                    best = el
            except Exception:
                continue
        if best_score >= 120:
            break
    return best


def _find_new_convo_button(win: Any, win_rect: tuple[int, int, int, int]) -> Any | None:
    w_left, w_top, w_right, _w_bottom = win_rect
    sidebar_max_x = w_left + int((w_right - w_left) * 0.42)
    keywords = ("new conversation", "nueva conversación", "new chat", "nuevo chat")
    best = None
    best_score = -1
    for ctype in ("Button", "Hyperlink"):
        try:
            controls = win.descendants(control_type=ctype)
        except Exception:
            continue
        for b in controls:
            try:
                name = (b.window_text() or "").strip().lower()
                if not name or not any(k in name for k in keywords):
                    continue
                r = b.rectangle()
                if r.width() <= 0 or r.height() <= 0:
                    continue
                score = 50 if ctype == "Button" else 35
                if name in keywords:
                    score += 30
                if r.left <= sidebar_max_x:
                    score += 20
                if r.top <= w_top + 160:
                    score += 20
                if score > best_score:
                    best_score = score
                    best = b
            except Exception:
                continue
        if best is not None:
            break
    return best


def _has_uia_controls(win: Any, win_rect: tuple[int, int, int, int]) -> bool:
    """Return True once Electron's RootWebArea chat or new-conversation controls are populated."""
    return _find_chat_input(win, win_rect) is not None or _find_new_convo_button(win, win_rect) is not None


def _wake_uia_once(hwnd: int, win: Any, notify_fn: Any) -> None:
    """Nudge Chromium accessibility and run an unfiltered UIA walk to expand WebView -> RootWebArea."""
    notify_fn(hwnd)
    try:
        win.descendants()
    except Exception:
        pass


def _ensure_uia_ready(
    hwnd: int,
    win: Any,
    win_rect: tuple[int, int, int, int],
    session: Any = None,
    notify_fn: Any = None,
) -> bool:
    """Wake Chromium's lazy UIA accessibility tree when filtered control searches come back empty."""
    if _has_uia_controls(win, win_rect):
        return True

    wake_fn = notify_fn or _notify_chromium_accessibility
    _wake_uia_once(hwnd, win, wake_fn)
    time.sleep(0.24)
    if _has_uia_controls(win, win_rect):
        return True

    if session is not None and getattr(session, "was_iconic", False):
        if hasattr(session, "ensure_non_zero_alpha"):
            session.ensure_non_zero_alpha()
        time.sleep(0.18)
        _wake_uia_once(hwnd, win, wake_fn)
        time.sleep(0.26)
        if _has_uia_controls(win, win_rect):
            return True

    return False


def _read_chat_input_text(chat_input: Any) -> str:
    """Read live composer text, preferring TextPattern DocumentRange over stale Chromium ValuePattern."""
    try:
        text_iface = getattr(chat_input, "iface_text", None)
        if text_iface is not None:
            doc_range = text_iface.DocumentRange
            if doc_range is not None:
                raw = str(doc_range.GetText(-1) or "")
                return raw.replace("\r", "").strip()
    except Exception:
        pass
    try:
        return str(chat_input.iface_value.CurrentValue or "").strip()
    except Exception:
        return ""


def _element_has_value_pattern(el: Any) -> bool:
    try:
        _ = el.iface_value
        return True
    except Exception:
        return False


def _collect_placeholder_text(el: Any) -> str:
    parts: list[str] = []
    try:
        children = el.descendants(control_type="Text")
    except Exception:
        return ""
    for ch in children[:5]:
        try:
            txt = (ch.window_text() or "").strip()
            if txt:
                parts.append(txt.lower())
        except Exception:
            continue
    return " ".join(parts)


def _find_send_button(win: Any, chat_rect: Any) -> Any | None:
    priority_exact = ("send message", "enviar mensaje", "send", "enviar", "submit")
    exclude_terms = ("voice", "record", "cancel", "stop", "dicta")
    try:
        btns = win.descendants(control_type="Button")
    except Exception:
        return None
    best = None
    best_score = -1
    for b in btns:
        try:
            if not b.is_enabled():
                continue
            name = (b.window_text() or "").strip().lower()
            if not name or any(ex in name for ex in exclude_terms):
                continue
            if not any(k in name for k in priority_exact):
                continue
            r = b.rectangle()
            if r.width() <= 0 or r.height() <= 0:
                continue
            if r.top >= chat_rect.top - 10 and r.bottom <= chat_rect.bottom + 90 and r.left >= chat_rect.left - 10:
                score = 100 if name in ("send message", "enviar mensaje") else 70 if name in priority_exact else 40
                if score > best_score:
                    best_score = score
                    best = b
        except Exception:
            continue
    return best


def _post_click_rect(hwnd: int, rect: Any) -> bool:
    """Click a UIA element center silently via PostMessageW to Chrome_RenderWidgetHostHWND."""
    _ensure_dpi_aware()
    u32 = ctypes.windll.user32
    try:
        cx = (int(rect.left) + int(rect.right)) // 2
        cy = (int(rect.top) + int(rect.bottom)) // 2
        rhwnd = _find_render_hwnd(hwnd, cx, cy)
        pt = wt.POINT(cx, cy)
        u32.ScreenToClient(rhwnd, ctypes.byref(pt))
        lparam = ((pt.y & 0xFFFF) << 16) | (pt.x & 0xFFFF)
        u32.PostMessageW(rhwnd, WM_LBUTTONDOWN, MK_LBUTTON, lparam)
        u32.PostMessageW(rhwnd, WM_LBUTTONUP, 0, lparam)
        return True
    except Exception:
        return False


def _silent_click_element(hwnd: int, el: Any) -> bool:
    try:
        rect = el.rectangle()
        if _post_click_rect(hwnd, rect):
            return True
    except Exception:
        pass
    try:
        el.iface_invoke.Invoke()
        return True
    except Exception:
        return False


def _post_utf16_chars(rhwnd: int, text: str) -> None:
    """Inject arbitrary Unicode/Spanish text without touching user clipboard or keyboard focus."""
    u32 = ctypes.windll.user32
    clean = text.replace("\r\n", " ").replace("\r", " ").replace("\n", " ")
    raw_u16 = clean.encode("utf-16-le")
    for idx in range(0, len(raw_u16), 2):
        code_unit = int.from_bytes(raw_u16[idx : idx + 2], "little")
        u32.PostMessageW(rhwnd, WM_CHAR, code_unit, 0)


def _silent_type_and_submit(
    hwnd: int,
    win: Any,
    chat_input: Any,
    clean_prompt: str,
    auto_send: bool,
    session: _SilentWindowSession,
) -> tuple[bool, bool]:
    """Type prompt into Antigravity's Message input silently via PostMessageW and submit via 'Send message'."""
    _ensure_dpi_aware()
    u32 = ctypes.windll.user32
    ir = chat_input.rectangle()
    cx = (int(ir.left) + int(ir.right)) // 2
    cy = (int(ir.top) + int(ir.bottom)) // 2
    rhwnd = _find_render_hwnd(hwnd, cx, cy)
    pt = wt.POINT(cx, cy)
    u32.ScreenToClient(rhwnd, ctypes.byref(pt))
    lparam = ((pt.y & 0xFFFF) << 16) | (pt.x & 0xFFFF)

    u32.PostMessageW(hwnd, WM_ACTIVATE, 1, 0)
    u32.PostMessageW(rhwnd, WM_SETFOCUS, 0, 0)
    u32.PostMessageW(rhwnd, WM_LBUTTONDOWN, MK_LBUTTON, lparam)
    u32.PostMessageW(rhwnd, WM_LBUTTONUP, 0, lparam)
    time.sleep(0.08)

    _post_utf16_chars(rhwnd, clean_prompt)
    time.sleep(0.24)
    session.reassert_background()

    cur_val = _read_chat_input_text(chat_input)
    expected_probe = clean_prompt.replace("\r\n", " ").replace("\n", " ")[:12].strip().lower()
    if not cur_val or (expected_probe and expected_probe not in cur_val.lower() and len(cur_val) < min(4, len(clean_prompt))):
        u32.PostMessageW(hwnd, WM_ACTIVATE, 0, 0)
        return False, False

    if not auto_send:
        u32.PostMessageW(hwnd, WM_ACTIVATE, 0, 0)
        session.reassert_background()
        return True, False

    send_btn = _find_send_button(win, ir)
    for _ in range(2):
        if send_btn is not None:
            break
        time.sleep(0.12)
        send_btn = _find_send_button(win, ir)

    submitted = False
    if send_btn is not None:
        _silent_click_element(hwnd, send_btn)
        time.sleep(0.24)
        session.reassert_background()
        rem_val = _read_chat_input_text(chat_input)
        submitted = (len(rem_val) == 0) or (expected_probe not in rem_val.lower())

    if not submitted:
        if send_btn is not None:
            try:
                send_btn.iface_invoke.Invoke()
                time.sleep(0.20)
                session.reassert_background()
            except Exception:
                pass
        scan = int(u32.MapVirtualKeyW(VK_RETURN, 0))
        lpdn = (scan << 16) | 1
        lpup = (1 << 31) | (1 << 30) | (scan << 16) | 1
        u32.PostMessageW(rhwnd, WM_KEYDOWN, VK_RETURN, lpdn)
        u32.PostMessageW(rhwnd, WM_KEYUP, VK_RETURN, lpup)
        time.sleep(0.18)
        session.reassert_background()
        submitted = True

    u32.PostMessageW(hwnd, WM_ACTIVATE, 0, 0)
    session.reassert_background()
    return True, submitted


def _find_chat_input(win: Any, win_rect: tuple[int, int, int, int]) -> Any | None:
    """Find the active prompt input box inside the Antigravity Desktop App chat canvas."""
    w_left, w_top, w_right, w_bottom = win_rect
    w_w = max(1, w_right - w_left)
    w_h = max(1, w_bottom - w_top)

    positive_hints = (
        "message input",
        "ask anything",
        "@ to mention",
        "/ for actions",
        "ask",
        "message",
        "prompt",
        "chat",
        "anything",
        "write",
        "type",
        "reply",
        "follow",
        "send",
        "pregunta",
        "escribe",
        "mensaje",
        "instruc",
    )
    negative_hints = (
        "search",
        "buscar",
        "filter",
        "filtrar",
        "find",
        "url",
        "address",
        "http://",
        "https://",
        "select model",
        "permissions",
    )
    composer_classes = ("cursor-text", "prosemirror", "lexical", "monaco", "composer", "chat-input")
    type_base_scores = {"ComboBox": 35, "Edit": 25, "Document": 10}

    best = None
    best_score = -999

    for ctype in ("ComboBox", "Edit", "Document"):
        try:
            elems = win.descendants(control_type=ctype)
        except Exception:
            continue
        for el in elems:
            try:
                if not el.is_enabled():
                    continue
                r = el.rectangle()
                ew = r.width()
                eh = r.height()
                if ew < 180 or eh < 20 or eh > 360:
                    continue
                # Skip the outer full-window Chromium document container
                if ew > w_w * 0.94 and eh > w_h * 0.85:
                    continue
                # Must lie inside the visible Antigravity window and right of the sidebar rail
                if r.left < w_left + 120 or r.right > w_right + 20 or r.top < w_top + 40 or r.bottom > w_bottom + 20:
                    continue

                name = (el.window_text() or "").lower()
                cls = (getattr(el.element_info, "class_name", "") or "").lower()
                aid = (getattr(el.element_info, "automation_id", "") or "").lower()
                has_val = _element_has_value_pattern(el)
                placeholder = _collect_placeholder_text(el)
                meta = f"{name} {cls} {aid} {placeholder}".strip()

                score = type_base_scores[ctype]
                if name.strip() == "message input":
                    score += 80
                if any(c in cls for c in composer_classes):
                    score += 65
                if any(h in meta for h in positive_hints):
                    score += 55
                if any(h in meta for h in negative_hints):
                    score -= 120
                if has_val:
                    score += 25
                if r.bottom >= w_top + int(w_h * 0.40):
                    score += 20

                if score > best_score:
                    best_score = score
                    best = el
            except Exception:
                continue

    return best if best_score >= 50 else None


def open_conversation_in_antigravity(
    title: str = "",
    new_conversation: bool = False,
    focus: bool = True,
) -> dict[str, Any]:
    """Select a conversation or open a new one in Antigravity Desktop App (optionally silently)."""
    hwnd = ensure_antigravity_window(launch_if_closed=True, start_minimized=not focus)
    if not hwnd:
        return {"ok": False, "error": "No se encontró Antigravity Desktop instalado o abierto."}

    if focus:
        focus_hwnd(hwnd)
        if not title and not new_conversation:
            return {"ok": True, "matched": False, "message": "Antigravity enfocado"}
        time.sleep(0.18)

    try:
        if focus:
            win = _connect_uia_window(hwnd)
            wr = win.rectangle()
            win_rect = (wr.left, wr.top, wr.right, wr.bottom)
            if new_conversation:
                btn = _find_new_convo_button(win, win_rect)
                if btn is None:
                    time.sleep(0.25)
                    btn = _find_new_convo_button(win, win_rect)
                if btn is not None:
                    br = btn.rectangle()
                    _click_screen_point((br.left + br.right) // 2, (br.top + br.bottom) // 2)
                    return {"ok": True, "matched": True, "new_conversation": True, "message": "Nueva conversación abierta en Antigravity"}
                return {"ok": False, "error": "No encontré el botón de Nueva conversación en Antigravity."}

            item = _find_sidebar_item(win, title, win_rect)
            if item is None:
                time.sleep(0.22)
                item = _find_sidebar_item(win, title, win_rect)
            if item is not None:
                r = item.rectangle()
                _click_screen_point((r.left + r.right) // 2, (r.top + r.bottom) // 2)
                return {"ok": True, "matched": True, "message": f"Abierta en Antigravity: {title[:45]}"}
        else:
            with _SilentWindowSession(hwnd) as session:
                win = _connect_uia_window(hwnd)
                wr = win.rectangle()
                win_rect = (wr.left, wr.top, wr.right, wr.bottom)
                _ensure_uia_ready(hwnd, win, win_rect, session=session)
                if new_conversation:
                    btn = _find_new_convo_button(win, win_rect)
                    if btn is None:
                        time.sleep(0.25)
                        btn = _find_new_convo_button(win, win_rect)
                    if btn is not None:
                        _silent_click_element(hwnd, btn)
                        session.reassert_background()
                        return {
                            "ok": True,
                            "matched": True,
                            "new_conversation": True,
                            "background": True,
                            "message": "Nueva conversación abierta en Antigravity",
                        }
                    return {"ok": False, "error": "No encontré el botón de Nueva conversación en Antigravity."}
    except Exception as exc:
        LOG.warning("open_conversation_in_antigravity UIA error: %s", exc)
    return {"ok": True, "matched": False, "message": "Antigravity enfocado" if focus else "Listo"}


def _prepare_target_conversation(
    win: Any,
    win_rect: tuple[int, int, int, int],
    new_conversation: bool,
    target_title: str,
    silent: bool,
    hwnd: int,
    session: Any = None,
) -> tuple[bool, tuple[int, int, int, int]]:
    """Open a new conversation or select a target sidebar item cleanly."""
    new_convo_clicked = False
    if new_conversation:
        btn = _find_new_convo_button(win, win_rect)
        if btn is None:
            time.sleep(0.25)
            btn = _find_new_convo_button(win, win_rect)
        if btn is not None:
            if silent:
                _silent_click_element(hwnd, btn)
                if session is not None:
                    session.reassert_background()
            else:
                br = btn.rectangle()
                _click_screen_point((br.left + br.right) // 2, (br.top + br.bottom) // 2)
            new_convo_clicked = True
            time.sleep(0.35)
            if session is not None:
                session.reassert_background()
            wr = win.rectangle()
            win_rect = (wr.left, wr.top, wr.right, wr.bottom)
    elif target_title:
        item = _find_sidebar_item(win, target_title, win_rect)
        if item is None:
            time.sleep(0.22)
            item = _find_sidebar_item(win, target_title, win_rect)
        if item is not None:
            if silent:
                _silent_click_element(hwnd, item)
                if session is not None:
                    session.reassert_background()
            else:
                ir = item.rectangle()
                _click_screen_point((ir.left + ir.right) // 2, (ir.top + ir.bottom) // 2)
                if session is not None:
                    session.reassert_background()
            time.sleep(0.30)
    return new_convo_clicked, win_rect


def _send_prompt_silent(
    hwnd: int,
    clean_prompt: str,
    target_title: str,
    new_conversation: bool,
    auto_send: bool,
    just_launched: bool,
) -> tuple[dict[str, Any] | None, bool]:
    """Attempt silent background delivery without stealing focus; returns (result_or_none, new_convo_clicked)."""
    new_convo_clicked = False
    try:
        with _SilentWindowSession(hwnd) as session:
            was_iconic = session.was_iconic
            win = _connect_uia_window(hwnd)
            wr = win.rectangle()
            win_rect = (wr.left, wr.top, wr.right, wr.bottom)

            _ensure_uia_ready(hwnd, win, win_rect, session=session)
            if just_launched:
                _, win_rect = _wait_for_chat_input(win, win_rect, just_launched=True)
                session.reassert_background()
                _ensure_uia_ready(hwnd, win, win_rect, session=session)

            new_convo_clicked, win_rect = _prepare_target_conversation(
                win=win,
                win_rect=win_rect,
                new_conversation=new_conversation,
                target_title=target_title,
                silent=True,
                hwnd=hwnd,
                session=session,
            )
            if new_conversation:
                LOG.info("Antigravity silent bridge new_convo_clicked=%s", new_convo_clicked)

            chat_input, win_rect = _wait_for_chat_input(win, win_rect, just_launched=False)
            if chat_input is None:
                _ensure_uia_ready(hwnd, win, win_rect, session=session)
                chat_input, win_rect = _wait_for_chat_input(win, win_rect, just_launched=False)

            if chat_input is not None:
                pasted, submitted = _silent_type_and_submit(
                    hwnd=hwnd,
                    win=win,
                    chat_input=chat_input,
                    clean_prompt=clean_prompt,
                    auto_send=auto_send,
                    session=session,
                )
                if pasted:
                    LOG.info(
                        "Antigravity silent bridge pasted=%s sent=%s new_conversation=%s was_iconic=%s",
                        pasted,
                        submitted,
                        bool(new_conversation and new_convo_clicked),
                        was_iconic,
                    )
                    return {
                        "ok": True,
                        "sent": submitted,
                        "new_conversation": bool(new_conversation and new_convo_clicked),
                        "fallback_clipboard": False,
                        "background": True,
                        "message": "Prompt enviado en segundo plano" if submitted else "Prompt pegado en segundo plano",
                    }, new_convo_clicked
    except Exception as exc:
        LOG.warning("Antigravity silent bridge error: %s", exc)
    return None, new_convo_clicked


def _send_prompt_foreground(
    hwnd: int,
    clean_prompt: str,
    target_title: str,
    new_conversation: bool,
    auto_send: bool,
    just_launched: bool,
    already_clicked_new_convo: bool = False,
    restore_prev_fg: int = 0,
) -> dict[str, Any]:
    """Deliver prompt with foreground focus and optionally restore the previous active window."""
    prev_clip = _get_clipboard_text()
    focus_hwnd(hwnd)
    time.sleep(0.18)

    chat_input = None
    new_convo_clicked = already_clicked_new_convo
    win = None
    try:
        win = _connect_uia_window(hwnd)
        wr = win.rectangle()
        win_rect = (wr.left, wr.top, wr.right, wr.bottom)
        _ensure_uia_ready(hwnd, win, win_rect)

        if just_launched:
            _, win_rect = _wait_for_chat_input(win, win_rect, just_launched=True)

        if not already_clicked_new_convo:
            clicked, win_rect = _prepare_target_conversation(
                win=win,
                win_rect=win_rect,
                new_conversation=new_conversation,
                target_title=target_title,
                silent=False,
                hwnd=hwnd,
            )
            new_convo_clicked = clicked

        chat_input, win_rect = _wait_for_chat_input(win, win_rect, just_launched=False)
    except Exception as exc:
        LOG.warning("Antigravity foreground UIA lookup error: %s", exc)
        chat_input = None

    if not _set_clipboard_text(clean_prompt):
        return {"ok": False, "error": "No se pudo copiar el prompt al portapapeles."}

    if chat_input is not None:
        try:
            r = chat_input.rectangle()
            _click_screen_point((r.left + r.right) // 2, (r.top + r.bottom) // 2)
            time.sleep(0.10)
            _send_key_combo(VK_CONTROL, VK_V)
            if auto_send:
                time.sleep(0.15)
                _send_key_combo(VK_RETURN)
                time.sleep(0.18)
                cur_val = _read_chat_input_text(chat_input)
                if cur_val and clean_prompt[:20] in cur_val:
                    send_btn = _find_send_button(win, r) if win is not None else None
                    if send_btn is not None:
                        sr = send_btn.rectangle()
                        _click_screen_point((sr.left + sr.right) // 2, (sr.top + sr.bottom) // 2)
                    else:
                        _send_key_combo(VK_RETURN)

            if prev_clip is not None:
                def _restore() -> None:
                    time.sleep(0.55)
                    _set_clipboard_text(prev_clip)

                threading.Thread(target=_restore, daemon=True).start()

            if restore_prev_fg and restore_prev_fg != hwnd:
                time.sleep(0.12)
                _restore_foreground_quietly(restore_prev_fg)

            return {
                "ok": True,
                "sent": bool(auto_send),
                "new_conversation": bool(new_conversation and new_convo_clicked),
                "fallback_clipboard": False,
                "background": False,
                "message": "Prompt enviado a Antigravity" if auto_send else "Prompt pegado en Antigravity",
            }
        except Exception as exc:
            LOG.warning("Antigravity foreground bridge error: %s", exc)

    return {
        "ok": False,
        "sent": False,
        "new_conversation": bool(new_conversation and new_convo_clicked),
        "fallback_clipboard": True,
        "background": False,
        "error": "No encontré el cuadro de chat de Antigravity (prompt copiado al portapapeles — presiona Ctrl+V).",
    }


def send_prompt_to_antigravity(
    prompt: str,
    target_title: str = "",
    new_conversation: bool = False,
    auto_send: bool = True,
    background: bool = True,
) -> dict[str, Any]:
    """Send a prompt straight into Antigravity Desktop App without stealing focus when background=True."""
    clean_prompt = (prompt or "").strip()
    if not clean_prompt:
        return {"ok": False, "error": "Escribe o dicta un prompt primero."}

    hwnd, just_launched = _ensure_antigravity_window_state(launch_if_closed=True, start_minimized=background)
    if not hwnd:
        return {"ok": False, "error": "No se pudo abrir ni encontrar la ventana de Antigravity."}

    if background:
        prev_fg = int(ctypes.windll.user32.GetForegroundWindow() or 0)
        silent_res, new_convo_clicked = _send_prompt_silent(
            hwnd=hwnd,
            clean_prompt=clean_prompt,
            target_title=target_title,
            new_conversation=new_conversation,
            auto_send=auto_send,
            just_launched=just_launched,
        )
        if silent_res is not None:
            return silent_res

        LOG.warning("Antigravity silent bridge failed (hwnd=%s); attempting foreground recovery", hwnd)
        fg_res = _send_prompt_foreground(
            hwnd=hwnd,
            clean_prompt=clean_prompt,
            target_title=target_title,
            new_conversation=new_conversation,
            auto_send=auto_send,
            just_launched=False,
            already_clicked_new_convo=new_convo_clicked,
            restore_prev_fg=prev_fg,
        )
        if fg_res.get("ok"):
            return fg_res

        _set_clipboard_text(clean_prompt)
        LOG.warning("Antigravity foreground recovery also failed; copied to clipboard (hwnd=%s)", hwnd)
        return {
            "ok": False,
            "sent": False,
            "new_conversation": bool(fg_res.get("new_conversation")),
            "fallback_clipboard": True,
            "background": True,
            "error": "No pude escribir en Antigravity en segundo plano (prompt copiado al portapapeles).",
        }

    return _send_prompt_foreground(
        hwnd=hwnd,
        clean_prompt=clean_prompt,
        target_title=target_title,
        new_conversation=new_conversation,
        auto_send=auto_send,
        just_launched=just_launched,
    )
