import time
import psutil

class ProcessMonitor:
    def __init__(self):
        self.pid = None
        self.process = None
        self.started = None

    def attach(self, pid):
        self.pid = pid
        self.process = psutil.Process(pid)
        self.process.cpu_percent(None)
        self.started = time.monotonic()

    def snapshot(self):
        if not self.process:
            return {}
        try:
            return {
                "pid": self.pid,
                "name": self.process.name(),
                "cpu": self.process.cpu_percent(None),
                "rss_mb": self.process.memory_info().rss / (1024 * 1024),
                "status": self.process.status(),
                "elapsed": time.monotonic() - self.started
            }
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            return {"pid": self.pid, "status": "terminated", "cpu": 0, "rss_mb": 0}
