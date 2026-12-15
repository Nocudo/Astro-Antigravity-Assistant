"""Resilient Windows startup (Task Scheduler AtLogOn + HKCU Run + local VBS), single-instance mutex, and global hotkey support."""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import os
import subprocess
import sys
import tempfile
import threading
import time
import winreg
from pathlib import Path
from typing import Callable
from xml.sax.saxutils import escape as xml_escape

from backend.config import get_config_dir

RUN_REG_PATH = r"Software\Microsoft\Windows\CurrentVersion\Run"
STARTUP_APPROVED_RUN_PATH = r"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run"
RUN_VALUE_NAME = "AntigravityAssistant"
STARTUP_TASK_NAME = "AntigravityAssistant"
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


def get_launcher_vbs_path() -> Path:
    """Return local NVMe VBS launcher path (available immediately before Google Drive mounts)."""
    return get_config_dir() / "launch_astro.vbs"


def write_startup_launcher(project_root: Path) -> Path:
    """Write resilient local VBS launcher that waits for Google Drive/venv mount and logs startup attempts."""
    vbs_path = get_launcher_vbs_path()
    vbs_path.parent.mkdir(parents=True, exist_ok=True)
    log_path = get_config_dir() / "startup.log"
    fallback_pyw = str(get_pythonw_executable(project_root)).replace('"', '""')
    base_dir = str(project_root.resolve()).replace('"', '""')
    log_file = str(log_path).replace('"', '""')

    vbs_content = f"""Option Explicit
Dim WshShell, fso, baseDir, appPy, sitePkgs, pyw, cfgPath, ts, line, eqPos, homeDir, cand, i, logTs
Set WshShell = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")

baseDir = "{base_dir}"
appPy = baseDir & "\\app.py"
sitePkgs = baseDir & "\\.venv\\Lib\\site-packages"

Sub LogStartup(msg)
    On Error Resume Next
    Set logTs = fso.OpenTextFile("{log_file}", 8, True)
    logTs.WriteLine Now & " " & msg
    logTs.Close
End Sub

' Wait up to 60s for Google Drive (Mi unidad) and .venv to mount at logon
For i = 1 To 30
    If fso.FileExists(appPy) And fso.FolderExists(sitePkgs) Then Exit For
    If i = 1 Then LogStartup "Waiting for project path mount: " & baseDir
    WScript.Sleep 2000
Next

If Not fso.FileExists(appPy) Then
    LogStartup "ABORTED: app.py not found after wait: " & appPy
    WScript.Quit 1
End If

pyw = baseDir & "\\.venv\\Scripts\\pythonw.exe"
cfgPath = baseDir & "\\.venv\\pyvenv.cfg"
If fso.FileExists(cfgPath) Then
    On Error Resume Next
    Set ts = fso.OpenTextFile(cfgPath, 1)
    Do Until ts.AtEndOfStream
        line = Trim(ts.ReadLine)
        If LCase(Left(line, 4)) = "home" Then
            eqPos = InStr(line, "=")
            If eqPos > 0 Then
                homeDir = Trim(Mid(line, eqPos + 1))
                cand = homeDir & "\\pythonw.exe"
                If fso.FileExists(cand) Then pyw = cand
            End If
            Exit Do
        End If
    Loop
    ts.Close
    On Error GoTo 0
End If

If Not fso.FileExists(pyw) Then pyw = "{fallback_pyw}"
If Not fso.FileExists(pyw) Then
    LogStartup "ABORTED: pythonw.exe not found: " & pyw
    WScript.Quit 2
End If

WshShell.CurrentDirectory = baseDir
LogStartup "Launching Astro via " & pyw
WshShell.Run Chr(34) & pyw & Chr(34) & " " & Chr(34) & appPy & Chr(34) & " --from-startup", 1, False
"""
    vbs_path.write_text(vbs_content, encoding="ascii", errors="replace")
    return vbs_path


def build_startup_command(project_root: Path) -> str:
    vbs_path = write_startup_launcher(project_root)
    return f'wscript.exe //B //Nologo "{vbs_path}"'


def _creation_flags() -> int:
    return getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _current_windows_user() -> str:
    try:
        proc = subprocess.run(
            ["whoami.exe"],
            capture_output=True,
            text=True,
            encoding="oem",
            errors="replace",
            creationflags=_creation_flags(),
            timeout=5,
            check=False,
        )
        out = (proc.stdout or "").strip()
        if proc.returncode == 0 and out:
            return out
    except Exception:
        pass
    domain = (os.environ.get("COMPUTERNAME") or os.environ.get("USERDOMAIN") or "").strip()
    user = (os.environ.get("USERNAME") or "").strip()
    if domain and user:
        return f"{domain}\\{user}"
    return user


def _register_startup_task(vbs_path: Path) -> tuple[bool, str]:
    """Create a per-user LogonTrigger Scheduled Task that starts Astro even on battery."""
    user_id = _current_windows_user()
    user_elem = f"<UserId>{xml_escape(user_id)}</UserId>" if user_id else ""
    args_escaped = xml_escape(f'//B //Nologo "{vbs_path}"')

    task_xml = f"""<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <Triggers>
    <LogonTrigger>
      <Enabled>true</Enabled>
      {user_elem}
      <Delay>PT5S</Delay>
    </LogonTrigger>
  </Triggers>
  <Principals>
    <Principal id="Author">
      {user_elem}
      <LogonType>InteractiveToken</LogonType>
      <RunLevel>LeastPrivilege</RunLevel>
    </Principal>
  </Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <AllowHardTerminate>true</AllowHardTerminate>
    <StartWhenAvailable>true</StartWhenAvailable>
    <RunOnlyIfNetworkAvailable>false</RunOnlyIfNetworkAvailable>
    <IdleSettings>
      <StopOnIdleEnd>false</StopOnIdleEnd>
      <RestartOnIdle>false</RestartOnIdle>
    </IdleSettings>
    <AllowStartOnDemand>true</AllowStartOnDemand>
    <Enabled>true</Enabled>
    <Hidden>false</Hidden>
    <RunOnlyIfIdle>false</RunOnlyIfIdle>
    <WakeToRun>false</WakeToRun>
    <ExecutionTimeLimit>PT0S</ExecutionTimeLimit>
    <Priority>7</Priority>
  </Settings>
  <Actions Context="Author">
    <Exec>
      <Command>wscript.exe</Command>
      <Arguments>{args_escaped}</Arguments>
    </Exec>
  </Actions>
</Task>
"""
    try:
        with tempfile.TemporaryDirectory() as tmp:
            xml_path = Path(tmp) / "astro_startup_task.xml"
            xml_path.write_text(task_xml, encoding="utf-16")
            proc = subprocess.run(
                ["schtasks.exe", "/Create", "/TN", STARTUP_TASK_NAME, "/XML", str(xml_path), "/F"],
                capture_output=True,
                text=True,
                encoding="oem",
                errors="replace",
                creationflags=_creation_flags(),
                timeout=10,
                check=False,
            )
            if proc.returncode != 0:
                detail = (proc.stderr or proc.stdout or "").strip()
                return False, f"schtasks exit={proc.returncode}: {detail}"
            return True, "OK"
    except Exception as exc:
        return False, str(exc)


def _remove_startup_task() -> None:
    try:
        subprocess.run(
            ["schtasks.exe", "/Delete", "/TN", STARTUP_TASK_NAME, "/F"],
            capture_output=True,
            creationflags=_creation_flags(),
            timeout=10,
            check=False,
        )
    except Exception:
        pass


def _is_startup_task_enabled() -> bool:
    try:
        proc = subprocess.run(
            ["schtasks.exe", "/Query", "/TN", STARTUP_TASK_NAME],
            capture_output=True,
            creationflags=_creation_flags(),
            timeout=8,
            check=False,
        )
        return proc.returncode == 0
    except Exception:
        return False


def _ensure_startup_approved_enabled() -> None:
    try:
        with winreg.CreateKeyEx(
            winreg.HKEY_CURRENT_USER,
            STARTUP_APPROVED_RUN_PATH,
            0,
            winreg.KEY_SET_VALUE | winreg.KEY_READ,
        ) as key:
            winreg.SetValueEx(key, RUN_VALUE_NAME, 0, winreg.REG_BINARY, b"\x02" + b"\x00" * 11)
    except OSError:
        pass


def is_startup_enabled() -> bool:
    """Return True if AntigravityAssistant is registered in Scheduled Tasks or HKCU Run."""
    if _is_startup_task_enabled():
        return True
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_REG_PATH, 0, winreg.KEY_READ) as key:
            val, _ = winreg.QueryValueEx(key, RUN_VALUE_NAME)
            return bool(val)
    except (FileNotFoundError, OSError):
        return False


def set_startup_enabled(enabled: bool, project_root: Path) -> tuple[bool, str]:
    """Enable or remove resilient Windows startup via Scheduled Task + HKCU Run + local VBS."""
    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            RUN_REG_PATH,
            0,
            winreg.KEY_SET_VALUE | winreg.KEY_READ,
        ) as key:
            if enabled:
                vbs_path = write_startup_launcher(project_root)
                cmd = f'wscript.exe //B //Nologo "{vbs_path}"'
                winreg.SetValueEx(key, RUN_VALUE_NAME, 0, winreg.REG_SZ, cmd)
                _ensure_startup_approved_enabled()
                task_ok, task_msg = _register_startup_task(vbs_path)
                if not task_ok:
                    return True, f"Registro activado (tarea fallo: {task_msg})"
                return True, "Activado al iniciar Windows (Tarea + Registro)"

            try:
                winreg.DeleteValue(key, RUN_VALUE_NAME)
            except FileNotFoundError:
                pass
            _remove_startup_task()
            try:
                get_launcher_vbs_path().unlink(missing_ok=True)
            except OSError:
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

    def acquire(self, wait_sec: float = 0.0) -> bool:
        kernel32 = ctypes.windll.kernel32
        kernel32.CreateMutexW.argtypes = [wt.LPVOID, wt.BOOL, wt.LPCWSTR]
        kernel32.CreateMutexW.restype = wt.HANDLE
        deadline = time.monotonic() + max(0.0, float(wait_sec))
        while True:
            handle = kernel32.CreateMutexW(None, False, self._name)
            last_err = kernel32.GetLastError()
            if last_err != 183:
                self._handle = handle
                self.already_running = False
                return True
            if handle:
                try:
                    kernel32.CloseHandle(handle)
                except Exception:
                    pass
            if time.monotonic() >= deadline:
                self._handle = None
                self.already_running = True
                return False
            time.sleep(0.12)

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
