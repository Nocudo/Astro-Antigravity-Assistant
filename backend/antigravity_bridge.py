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

# Win32 SendInput structures for reliable Ctrl+V / Enter injection
INPUT_KEYBOARD = 1
KEYEVENTF_KEYUP = 0x0002
VK_CONTROL = 0x11
VK_RETURN = 0x0D
VK_V = 0x56
VK_N = 0x4E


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


def ensure_antigravity_window(launch_if_closed: bool = True) -> int | None:
    hwnd = find_antigravity_window()
    if hwnd:
        return hwnd
    if not launch_if_closed or not ANTIGRAVITY_EXE.exists():
        return None
    try:
        subprocess.Popen([str(ANTIGRAVITY_EXE)], close_fds=True)
    except Exception:
        return None
    deadline = time.time() + 7.0
    while time.time() < deadline:
        time.sleep(0.35)
        hwnd = find_antigravity_window()
        if hwnd:
            return hwnd
    return None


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
    try:
        btns = win.descendants(control_type="Button")
    except Exception:
        return None
    best = None
    best_score = -1
    for b in btns:
        try:
            name = (b.window_text() or "").strip().lower()
            if not name or not any(k in name for k in keywords):
                continue
            r = b.rectangle()
            if r.width() <= 0 or r.height() <= 0:
                continue
            score = 50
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
    return best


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
    keywords = ("send", "enviar", "submit")
    try:
        btns = win.descendants(control_type="Button")
    except Exception:
        return None
    for b in btns:
        try:
            if not b.is_enabled():
                continue
            name = (b.window_text() or "").strip().lower()
            if not any(k in name for k in keywords):
                continue
            r = b.rectangle()
            if r.width() <= 0 or r.height() <= 0:
                continue
            if r.top >= chat_rect.top - 10 and r.bottom <= chat_rect.bottom + 80 and r.left >= chat_rect.left:
                return b
        except Exception:
            continue
    return None


def _find_chat_input(win: Any, win_rect: tuple[int, int, int, int]) -> Any | None:
    """Find the active prompt input box inside the Antigravity Desktop App chat canvas."""
    w_left, w_top, w_right, w_bottom = win_rect
    w_w = max(1, w_right - w_left)
    w_h = max(1, w_bottom - w_top)

    positive_hints = (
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


def open_conversation_in_antigravity(title: str = "", new_conversation: bool = False) -> dict[str, Any]:
    """Bring Antigravity Desktop App to front and select the specified conversation or open a new one."""
    hwnd = ensure_antigravity_window(launch_if_closed=True)
    if not hwnd:
        return {"ok": False, "error": "No se encontró Antigravity Desktop instalado o abierto."}

    focus_hwnd(hwnd)
    if not title and not new_conversation:
        return {"ok": True, "matched": False, "message": "Antigravity enfocado"}

    time.sleep(0.18)
    try:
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
    except Exception as exc:
        LOG.warning("open_conversation_in_antigravity UIA error: %s", exc)
    return {"ok": True, "matched": False, "message": "Antigravity enfocado"}


def send_prompt_to_antigravity(
    prompt: str,
    target_title: str = "",
    new_conversation: bool = False,
    auto_send: bool = True,
) -> dict[str, Any]:
    """Send a quick prompt straight into the normal Antigravity Desktop App (not CLI)."""
    clean_prompt = (prompt or "").strip()
    if not clean_prompt:
        return {"ok": False, "error": "Escribe o dicta un prompt primero."}

    hwnd = ensure_antigravity_window(launch_if_closed=True)
    if not hwnd:
        return {"ok": False, "error": "No se pudo abrir ni encontrar la ventana de Antigravity."}

    prev_clip = _get_clipboard_text()
    focus_hwnd(hwnd)
    time.sleep(0.18)

    chat_input = None
    new_convo_clicked = False
    win = None
    try:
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
                new_convo_clicked = True
                time.sleep(0.35)
                wr = win.rectangle()
                win_rect = (wr.left, wr.top, wr.right, wr.bottom)
            LOG.info("Antigravity bridge new_convo_clicked=%s", new_convo_clicked)
        elif target_title:
            item = _find_sidebar_item(win, target_title, win_rect)
            if item is None:
                time.sleep(0.22)
                item = _find_sidebar_item(win, target_title, win_rect)
            if item is not None:
                ir = item.rectangle()
                _click_screen_point((ir.left + ir.right) // 2, (ir.top + ir.bottom) // 2)
                time.sleep(0.30)

        for attempt in range(5):
            chat_input = _find_chat_input(win, win_rect)
            if chat_input is not None:
                break
            if attempt < 4:
                time.sleep(0.25)
    except Exception as exc:
        LOG.warning("Antigravity UIA lookup error: %s", exc)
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
                try:
                    cur_val = str(chat_input.iface_value.CurrentValue or "").strip()
                    if cur_val and clean_prompt[:20] in cur_val:
                        send_btn = _find_send_button(win, r) if win is not None else None
                        if send_btn is not None:
                            sr = send_btn.rectangle()
                            _click_screen_point((sr.left + sr.right) // 2, (sr.top + sr.bottom) // 2)
                        else:
                            _send_key_combo(VK_RETURN)
                except Exception:
                    pass

            # Restore previous user clipboard gently in background
            if prev_clip is not None:
                def _restore() -> None:
                    time.sleep(0.55)
                    _set_clipboard_text(prev_clip)

                threading.Thread(target=_restore, daemon=True).start()

            LOG.info(
                "Antigravity bridge pasted=%s auto_send=%s new_conversation=%s",
                True,
                bool(auto_send),
                bool(new_conversation and new_convo_clicked),
            )
            return {
                "ok": True,
                "sent": bool(auto_send),
                "new_conversation": bool(new_conversation and new_convo_clicked),
                "fallback_clipboard": False,
                "message": "Prompt enviado a Antigravity" if auto_send else "Prompt pegado en Antigravity",
            }
        except Exception as exc:
            LOG.warning("Antigravity bridge injection error: %s", exc)

    LOG.warning("Antigravity chat input not found; fell back to clipboard only (hwnd=%s)", hwnd)
    return {
        "ok": False,
        "sent": False,
        "new_conversation": bool(new_conversation and new_convo_clicked),
        "fallback_clipboard": True,
        "error": "No encontré el cuadro de chat de Antigravity (prompt copiado al portapapeles — presiona Ctrl+V).",
    }
