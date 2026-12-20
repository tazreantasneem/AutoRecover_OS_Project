"""Controlled memory-pressure application supervised by AutoRecover.

This is a bounded demonstration: it allocates at most 48 MiB extra memory and
uses a 35 MiB per-process RSS threshold in the supervisor. It never attempts
to exhaust system memory.
"""
import argparse
import os
import threading
import time
import tkinter as tk
from tkinter import ttk, messagebox
from pathlib import Path

from autorecover.scenarios.common import atomic_json, read_json
from autorecover.scenarios.memory_pressure import (
    MEMORY_LIMIT_MB, ALLOCATION_CHUNK_MB, MAX_EXTRA_ALLOCATION_MB,
    initial_state, mark_pressure_started, mark_pressure_recovered, reset_state,
)


class MemoryPressureHeartbeat:
    def __init__(self, path, interval=0.5):
        self.path = Path(path)
        self.interval = interval
        self.stop_event = threading.Event()
        self.active_event = threading.Event()
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.beat = 0

    def start(self):
        self.thread.start()

    def set_active(self, active):
        if active:
            self.active_event.set()
        else:
            self.active_event.clear()

    def stop(self):
        self.stop_event.set()
        if self.thread.is_alive() and threading.current_thread() is not self.thread:
            self.thread.join(timeout=1.0)

    def _run(self):
        while not self.stop_event.is_set():
            self.beat += 1
            try:
                atomic_json(self.path, {
                    "beat": self.beat,
                    "timestamp": time.time(),
                    "status": "alive",
                    "pid": os.getpid(),
                    "resource_test_active": self.active_event.is_set(),
                })
            except OSError:
                pass
            self.stop_event.wait(self.interval)


class MemoryPressureApp:
    def __init__(self, root, heartbeat_path, state_path):
        self.root = root
        self.root.title("AutoRecover | Memory Pressure Recovery Demo")
        self.root.geometry("760x480")
        self.state_path = Path(state_path)
        self.state = read_json(self.state_path, initial_state())
        self.state.setdefault("pressure_test_started", False)
        self.state.setdefault("pressure_test_recovered", False)
        self.state.setdefault("status", "READY")
        self.state.setdefault("last_allocated_mb", 0)
        self.heartbeat = MemoryPressureHeartbeat(heartbeat_path)
        self.allocations = []
        self.allocated_mb = 0
        self.running_test = False
        self._build()
        self.heartbeat.start()
        self.root.protocol("WM_DELETE_WINDOW", self.close)
        if self.state.get("pressure_test_started"):
            self.state = mark_pressure_recovered(self.state)
            self._save()
            self.status.set(
                "RECOVERY CONFIRMED — AutoRecover restarted this application "
                "after the 35 MB memory threshold was exceeded. The test will "
                "not repeat automatically."
            )
            self.result.set("Recovered process is running in safe, low-memory mode.")

    def _build(self):
        outer = ttk.Frame(self.root, padding=18)
        outer.pack(fill="both", expand=True)
        ttk.Label(outer, text="Memory Pressure & Resource-Limit Recovery",
                  font=("Segoe UI", 19, "bold")).pack(anchor="w")
        ttk.Label(
            outer,
            text=(f"This controlled test gradually allocates memory in this demo process. "
                  f"AutoRecover monitors its RSS and applies a {MEMORY_LIMIT_MB:.0f} MB "
                  "additional-RSS limit above the worker's startup baseline. It does not consume system-wide memory."),
            wraplength=700
        ).pack(anchor="w", pady=(6, 16))
        panel = ttk.LabelFrame(outer, text="Test controls", padding=12)
        panel.pack(fill="x")
        ttk.Button(panel, text="Start controlled memory test",
                   command=self.start_test).pack(side="left", padx=(0, 8))
        ttk.Button(panel, text="Reset test for another run",
                   command=self.reset_test).pack(side="left")
        self.status = tk.StringVar(value="Ready. Start the controlled memory test when AutoRecover monitoring is active.")
        ttk.Label(outer, textvariable=self.status, wraplength=700,
                  foreground="#14532d").pack(anchor="w", pady=14)
        self.progress = ttk.Progressbar(outer, maximum=MAX_EXTRA_ALLOCATION_MB,
                                        length=650)
        self.progress.pack(fill="x", pady=5)
        self.result = tk.StringVar(value="No memory-pressure test has run yet.")
        ttk.Label(outer, textvariable=self.result, wraplength=700).pack(anchor="w", pady=8)
        help_box = ttk.LabelFrame(outer, text="What AutoRecover does", padding=10)
        help_box.pack(fill="both", expand=True, pady=(10, 0))
        ttk.Label(
            help_box,
            text=("1. The worker reports a heartbeat and marks the test as active.\n"
                  "2. Memory is allocated gradually in small, bounded chunks.\n"
                  "3. At 35 MB additional RSS above startup baseline, AutoRecover records a resource warning.\n"
                  "4. If the limit remains exceeded for the configured short sustain period,\n"
                  "   AutoRecover restarts this worker using its normal bounded restart policy.\n"
                  "5. The replacement reads the saved test state and stays in safe mode,\n"
                  "   proving that recovery succeeded without repeating the memory load.\n"),
            justify="left", wraplength=690
        ).pack(anchor="w")

    def _save(self):
        atomic_json(self.state_path, self.state)

    def start_test(self):
        if self.running_test:
            return
        if self.state.get("pressure_test_started"):
            messagebox.showinfo(
                "Reset required",
                "This run has already triggered recovery. Click 'Reset test for another run' first."
            )
            return
        self.state = mark_pressure_started(self.state)
        self._save()
        self.running_test = True
        self.heartbeat.set_active(True)
        self.status.set("MEMORY TEST ACTIVE — allocating small chunks; AutoRecover is monitoring the 35 MB limit.")
        self.result.set("Waiting for AutoRecover to detect the configured per-process memory threshold.")
        self._allocate_next_chunk()

    def _allocate_next_chunk(self):
        if not self.running_test:
            return
        if self.allocated_mb >= MAX_EXTRA_ALLOCATION_MB:
            self.running_test = False
            self.status.set("Allocation safety cap reached. If no recovery occurred, inspect the configured threshold and monitoring status.")
            self.heartbeat.set_active(False)
            return
        block = bytearray(ALLOCATION_CHUNK_MB * 1024 * 1024)
        # Touch each page so the allocation is reflected in resident memory.
        for offset in range(0, len(block), 4096):
            block[offset] = 1
        self.allocations.append(block)
        self.allocated_mb += ALLOCATION_CHUNK_MB
        self.state["last_allocated_mb"] = self.allocated_mb
        self._save()
        self.progress.configure(value=self.allocated_mb)
        self.result.set(
            f"Additional memory allocated by demo: {self.allocated_mb} MB / "
            f"{MAX_EXTRA_ALLOCATION_MB} MB safety cap. Supervisor limit: "
            f"{MEMORY_LIMIT_MB:.0f} MB RSS."
        )
        self.root.after(450, self._allocate_next_chunk)

    def reset_test(self):
        if self.running_test:
            messagebox.showwarning("Test active", "Wait for the test to finish or let AutoRecover complete recovery before resetting.")
            return
        self.heartbeat.set_active(False)
        self.allocations.clear()
        self.allocated_mb = 0
        self.state = reset_state()
        self._save()
        self.progress.configure(value=0)
        self.status.set("Test reset. Start the controlled memory test for another run.")
        self.result.set("Memory test is idle; no artificial memory is being allocated.")

    def close(self):
        self.running_test = False
        self.heartbeat.stop()
        self.root.destroy()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--heartbeat", required=True)
    parser.add_argument("--state", required=True)
    args = parser.parse_args()
    root = tk.Tk()
    MemoryPressureApp(root, args.heartbeat, args.state)
    root.mainloop()


if __name__ == "__main__":
    main()
