"""Windows startup (HKCU\\...\\Run), single-instance mutex, and global hotkey support."""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import sys
import threading
import winreg
from pathlib import Path
from typing import Callable

RUN_REG_PATH = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_VALUE_NAME = "AntigravityAssistant"
MUTEX_NAME = "Local\\AntigravityDesktopAssistant_SingleInstance_v1"

# Win32 hotkey constants
MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_NOREPEAT = 0x4000
WM_HOTKEY = 0x0312
WM_QUIT = 0x0012
VK_A = 0x41


def get_pythonw_executable(project_root: Path) -> Path:
    """Resolve the real underlying pythonw.exe binary (avoiding venv stub double-process Taskbar split)."""
    current = Path(sys.executable).resolve()
    if current.name.lower() == "python.exe":
        sibling = current.with_name("pythonw.exe")
        if sibling.exists():
            return sibling
    if current.name.lower() == "pythonw.exe":
        return current
    venv_pyw = project_root / ".venv" / "Scripts" / "pythonw.exe"
    return venv_pyw if venv_pyw.exists() else current


def build_startup_command(project_root: Path) -> str:
    pyw = get_pythonw_executable(project_root)
    entry = project_root / "app.py"
    return f'"{pyw}" "{entry}"'


def is_startup_enabled() -> bool:
    """Return True if AntigravityAssistant is registered in Windows startup."""
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_REG_PATH, 0, winreg.KEY_READ) as key:
            val, _ = winreg.QueryValueEx(key, RUN_VALUE_NAME)
            return bool(val)
    except FileNotFoundError:
        return False
    except OSError:
        return False


def set_startup_enabled(enabled: bool, project_root: Path) -> tuple[bool, str]:
    """Enable or remove the Windows startup entry cleanly without admin privileges."""
    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            RUN_REG_PATH,
            0,
            winreg.KEY_SET_VALUE | winreg.KEY_READ,
        ) as key:
            if enabled:
                cmd = build_startup_command(project_root)
                winreg.SetValueEx(key, RUN_VALUE_NAME, 0, winreg.REG_SZ, cmd)
                return True, "Activado al iniciar Windows"
            else:
                try:
                    winreg.DeleteValue(key, RUN_VALUE_NAME)
                except FileNotFoundError:
                    pass
                return True, "Quitado del inicio de Windows"
    except OSError as exc:
        return False, f"Error de registro: {exc}"


class SingleInstanceGuard:
    """Ensures only one instance of the assistant runs at a time."""

    def __init__(self, name: str = MUTEX_NAME) -> None:
        self._name = name
        self._handle: int | None = None
        self.already_running = False

    def acquire(self) -> bool:
        kernel32 = ctypes.windll.kernel32
        kernel32.CreateMutexW.argtypes = [wt.LPVOID, wt.BOOL, wt.LPCWSTR]
        kernel32.CreateMutexW.restype = wt.HANDLE
        handle = kernel32.CreateMutexW(None, False, self._name)
        last_err = kernel32.GetLastError()
        self._handle = handle
        # ERROR_ALREADY_EXISTS = 183
        if last_err == 183:
            self.already_running = True
            return False
        return True

    def release(self) -> None:
        if self._handle:
            try:
                ctypes.windll.kernel32.CloseHandle(self._handle)
            except Exception:
                pass
            self._handle = None


def focus_existing_assistant_window(title_substring: str = "Antigravity Assistant") -> bool:
    """If an existing assistant window is already open, bring it to front."""
    user32 = ctypes.windll.user32
    found_hwnd: list[int] = []
    WNDENUMPROC = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)

    def cb(hwnd: int, _lp: int) -> bool:
        length = user32.GetWindowTextLengthW(hwnd)
        if length > 0:
            buf = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, buf, length + 1)
            if title_substring.lower() in buf.value.lower():
                found_hwnd.append(hwnd)
                return False
        return True

    user32.EnumWindows(WNDENUMPROC(cb), 0)
    if not found_hwnd:
        return False
    hwnd = found_hwnd[0]
    user32.ShowWindow(hwnd, 9)  # SW_RESTORE
    user32.SetForegroundWindow(hwnd)
    return True


class GlobalHotkeyListener:
    """Registers Ctrl+Alt+A globally via Win32 RegisterHotKey (no admin required)."""

    def __init__(self, callback: Callable[[], None], hotkey_id: int = 101) -> None:
        self._callback = callback
        self._hotkey_id = hotkey_id
        self._thread: threading.Thread | None = None
        self._tid: int | None = None
        self._stop_event = threading.Event()

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._loop, name="GlobalHotkey", daemon=True)
        self._thread.start()

    def _loop(self) -> None:
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        self._tid = kernel32.GetCurrentThreadId()
        registered = bool(
            user32.RegisterHotKey(None, self._hotkey_id, MOD_CONTROL | MOD_ALT | MOD_NOREPEAT, VK_A)
        )
        if not registered:
            return
        try:
            msg = wt.MSG()
            while not self._stop_event.is_set():
                res = user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
                if res <= 0:
                    break
                if msg.message == WM_HOTKEY and msg.wParam == self._hotkey_id:
                    try:
                        self._callback()
                    except Exception:
                        pass
        finally:
            user32.UnregisterHotKey(None, self._hotkey_id)

    def stop(self) -> None:
        self._stop_event.set()
        if self._tid:
            try:
                ctypes.windll.user32.PostThreadMessageW(self._tid, WM_QUIT, 0, 0)
            except Exception:
                pass
