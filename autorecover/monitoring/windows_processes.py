"""Read-only monitoring of processes already running on the local computer.

This module deliberately does not terminate or restart arbitrary processes.
Restart is only supported for applications launched and owned by ProcessSupervisor.
"""
from __future__ import annotations

import os
import time
from typing import Dict, List, Optional

import psutil


class WindowsProcessCatalog:
    """Enumerate and sample real OS processes using psutil/Windows APIs."""

    def __init__(self):
        self._cpu_baselines: Dict[int, float] = {}
        self._last_refresh = 0.0

    @staticmethod
    def supported() -> bool:
        return os.name == "nt"

    def list_processes(self, query: str = "") -> List[dict]:
        query = (query or "").strip().casefold()
        rows = []
        for proc in psutil.process_iter(
            attrs=["pid", "name", "username", "status", "memory_info", "create_time"],
            ad_value=None,
        ):
            try:
                info = proc.info
                name = info.get("name") or "(unknown)"
                pid = int(info["pid"])
                if query and query not in name.casefold() and query not in str(pid):
                    continue
                mem = info.get("memory_info")
                rows.append({
                    "pid": pid,
                    "name": name,
                    "username": info.get("username") or "—",
                    "status": info.get("status") or "unknown",
                    "rss_mb": (mem.rss / (1024 * 1024)) if mem else 0.0,
                    "created": info.get("create_time"),
                })
            except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess, KeyError, TypeError):
                continue
        rows.sort(key=lambda item: item["name"].casefold())
        self._last_refresh = time.monotonic()
        return rows

    def snapshot(self, pid: int, expected_create_time: Optional[float] = None) -> dict:
        proc = psutil.Process(int(pid))
        actual_create_time = proc.create_time()
        if (expected_create_time is not None and
                abs(float(actual_create_time) - float(expected_create_time)) > 1e-6):
            raise psutil.NoSuchProcess(int(pid), msg="PID was reused by a different process")
        with proc.oneshot():
            mem = proc.memory_info()
            cpu = proc.cpu_percent(interval=None)
            try:
                username = proc.username()
            except psutil.AccessDenied:
                username = "Access denied"
            try:
                cmdline = " ".join(proc.cmdline())
            except psutil.AccessDenied:
                cmdline = "Access denied"
            return {
                "pid": proc.pid,
                "name": proc.name(),
                "status": proc.status(),
                "cpu_percent": cpu,
                "rss_mb": mem.rss / (1024 * 1024),
                "vms_mb": mem.vms / (1024 * 1024),
                "threads": proc.num_threads(),
                "username": username,
                "create_time": actual_create_time,
                "cmdline": cmdline,
            }

    @staticmethod
    def is_gui_window_hung(pid: int) -> Optional[bool]:
        """Return True/False for a Windows GUI process; None if not applicable.

        IsHungAppWindow is a heuristic for GUI responsiveness, not a universal
        proof of deadlock. It is intentionally unavailable on non-Windows OSes.
        """
        if os.name != "nt":
            return None
        try:
            import ctypes
            from ctypes import wintypes

            user32 = ctypes.windll.user32
            found = []
            enum_proc_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

            @enum_proc_type
            def callback(hwnd, _lparam):
                window_pid = wintypes.DWORD()
                user32.GetWindowThreadProcessId(hwnd, ctypes.byref(window_pid))
                if window_pid.value == int(pid) and user32.IsWindowVisible(hwnd):
                    found.append(bool(user32.IsHungAppWindow(hwnd)))
                return True

            user32.EnumWindows(callback, 0)
            return any(found) if found else None
        except Exception:
            return None
