"""Explicitly authorized restart support for user-selected Windows applications.

Only applications with a saved launch configuration can be relaunched. The
module never terminates an arbitrary process; termination is limited to a PID
whose creation time still matches the identity captured by the UI.
"""
from __future__ import annotations

import json
import os
import shlex
import subprocess
import threading
import time
from pathlib import Path
from typing import Dict, List, Optional

import psutil


class LaunchConfigStore:
    def __init__(self, path):
        self.path = Path(path)
        self._lock = threading.RLock()
        self._items: Dict[str, dict] = {}
        self.load()

    def load(self):
        with self._lock:
            try:
                data = json.loads(self.path.read_text(encoding="utf-8"))
                self._items = data if isinstance(data, dict) else {}
            except (OSError, ValueError):
                self._items = {}

    def save(self):
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temp = self.path.with_suffix(self.path.suffix + ".tmp")
            temp.write_text(json.dumps(self._items, indent=2), encoding="utf-8")
            os.replace(temp, self.path)

    @staticmethod
    def key(executable: str) -> str:
        return os.path.normcase(os.path.abspath(executable))

    def register(self, executable: str, arguments: Optional[List[str]] = None,
                 working_directory: Optional[str] = None, authorized: bool = True):
        executable = os.path.abspath(os.path.expandvars(os.path.expanduser(executable)))
        if not os.path.isfile(executable):
            raise FileNotFoundError(f"Executable does not exist: {executable}")
        if working_directory:
            working_directory = os.path.abspath(os.path.expandvars(os.path.expanduser(working_directory)))
            if not os.path.isdir(working_directory):
                raise NotADirectoryError(working_directory)
        else:
            working_directory = str(Path(executable).parent)
        record = {"executable": executable, "arguments": list(arguments or []),
                  "working_directory": working_directory, "authorized": bool(authorized),
                  "registered_at": time.time()}
        with self._lock:
            self._items[self.key(executable)] = record
            self.save()
        return record

    def get(self, executable: str):
        with self._lock:
            item = self._items.get(self.key(executable))
            return dict(item) if item else None

    def list(self):
        with self._lock:
            return [dict(v) for v in self._items.values()]

    def revoke(self, executable: str):
        with self._lock:
            self._items.pop(self.key(executable), None)
            self.save()


class WindowsApplicationRecovery:
    """Safe launch and identity-checked restart helper."""
    def __init__(self, store: LaunchConfigStore):
        self.store = store

    @staticmethod
    def is_protected_executable(executable: str) -> bool:
        """Refuse recovery registration for Windows installation executables."""
        path = os.path.normcase(os.path.abspath(executable))
        windows_dir = os.path.normcase(os.path.abspath(os.environ.get("WINDIR", r"C:\Windows")))
        try:
            return os.path.commonpath([path, windows_dir]) == windows_dir
        except ValueError:
            return False

    @staticmethod
    def process_identity(pid: int) -> dict:
        proc = psutil.Process(int(pid))
        return {"pid": proc.pid, "create_time": proc.create_time(),
                "exe": proc.exe(), "name": proc.name()}

    @staticmethod
    def identity_matches(pid: int, create_time: float) -> bool:
        try:
            proc = psutil.Process(int(pid))
            return abs(proc.create_time() - float(create_time)) < 1e-5
        except (psutil.NoSuchProcess, psutil.AccessDenied, ValueError):
            return False

    @staticmethod
    def capture_launch_spec(pid: int) -> dict:
        """Capture executable, argv and cwd for an already-running process."""
        proc = psutil.Process(int(pid))
        executable = proc.exe()
        argv = proc.cmdline()
        if not executable:
            raise psutil.AccessDenied(pid)
        if not argv:
            raise ValueError("Windows did not expose a command line for this process.")
        first = os.path.normcase(os.path.abspath(os.path.expandvars(argv[0])))
        exe_norm = os.path.normcase(os.path.abspath(executable))
        if first == exe_norm or os.path.basename(first).casefold() == os.path.basename(exe_norm).casefold():
            arguments = list(argv[1:])
        else:
            arguments = list(argv)
        try:
            working_directory = proc.cwd()
        except (psutil.AccessDenied, psutil.Error):
            working_directory = None
        if not working_directory:
            working_directory = str(Path(executable).parent)
        # Resolve a relative script path (e.g. python.exe crash_test.py).
        if arguments and not os.path.isabs(arguments[0]):
            candidate = os.path.abspath(os.path.join(working_directory, arguments[0]))
            if os.path.exists(candidate):
                arguments[0] = candidate
        return {"executable": executable, "arguments": arguments,
                "working_directory": working_directory}

    def launch(self, executable: str):
        config = self.store.get(executable)
        if not config or not config.get("authorized"):
            raise PermissionError("This executable has not been explicitly authorized for recovery.")
        path = config["executable"]
        if not os.path.isfile(path):
            raise FileNotFoundError(path)
        if self.is_protected_executable(path):
            raise PermissionError("Recovery of executables inside the Windows installation directory is blocked.")
        command = [path] + list(config.get("arguments", []))
        # Shell is deliberately disabled; arguments remain a list, not shell text.
        proc = subprocess.Popen(command, cwd=config.get("working_directory") or str(Path(path).parent),
                                shell=False, close_fds=True)
        return {"pid": proc.pid, "create_time": psutil.Process(proc.pid).create_time(),
                "executable": path}


    @staticmethod
    def visible_windows_for_pid(pid: int):
        """Return visible top-level windows owned by pid (Windows only)."""
        if os.name != "nt":
            return []
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        found = []
        enum_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

        @enum_type
        def callback(hwnd, _lparam):
            if not user32.IsWindowVisible(hwnd):
                return True
            owner = wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
            if owner.value == int(pid):
                length = user32.GetWindowTextLengthW(hwnd)
                title = ctypes.create_unicode_buffer(max(1, length + 1))
                user32.GetWindowTextW(hwnd, title, len(title))
                found.append({"hwnd": int(hwnd), "title": title.value})
            return True

        user32.EnumWindows(callback, 0)
        return found

    @staticmethod
    def request_graceful_window_close(pid: int, create_time: float, timeout: float = 5.0):
        """Send WM_CLOSE only to windows belonging to the verified process.

        Returns the number of windows closed. Never posts close messages to a
        different process if the PID has been reused.
        """
        if os.name != "nt":
            raise OSError("Graceful GUI close is available only on Windows")
        if not WindowsApplicationRecovery.identity_matches(pid, create_time):
            raise psutil.NoSuchProcess(pid, msg="PID identity changed; refusing to close windows")
        import ctypes
        user32 = ctypes.windll.user32
        windows = WindowsApplicationRecovery.visible_windows_for_pid(pid)
        if not windows:
            return 0
        for item in windows:
            user32.PostMessageW(item["hwnd"], 0x0010, 0, 0)  # WM_CLOSE
        deadline = time.monotonic() + max(0.1, timeout)
        while time.monotonic() < deadline:
            remaining = {w["hwnd"] for w in windows if user32.IsWindow(w["hwnd"])}
            if not remaining:
                return len(windows)
            time.sleep(0.1)
        remaining = {w["hwnd"] for w in windows if user32.IsWindow(w["hwnd"])}
        if remaining:
            raise TimeoutError("The application did not close its window(s); it may be waiting for unsaved-work confirmation.")
        return len(windows)

    @staticmethod
    def terminate_if_same_process(pid: int, create_time: float, timeout: float = 3.0):
        if not WindowsApplicationRecovery.identity_matches(pid, create_time):
            raise psutil.NoSuchProcess(pid, msg="Process ended or PID identity changed; refusing to terminate")
        proc = psutil.Process(int(pid))
        proc.terminate()
        try:
            proc.wait(timeout=timeout)
        except psutil.TimeoutExpired:
            if WindowsApplicationRecovery.identity_matches(pid, create_time):
                proc.kill()
                proc.wait(timeout=timeout)
        return True
