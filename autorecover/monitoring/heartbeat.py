import json, time
from pathlib import Path

class HeartbeatReader:
    def __init__(self, path="data/heartbeat.json"):
        self.path = Path(path)
        self.last_value = None
        self.last_change = time.monotonic()

    def read(self):
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            value = data.get("beat")
            if value != self.last_value:
                self.last_value = value
                self.last_change = time.monotonic()
            return data
        except (OSError, json.JSONDecodeError):
            return None

    def age(self):
        return time.monotonic() - self.last_change

    def reset(self):
        self.last_value = None
        self.last_change = time.monotonic()
