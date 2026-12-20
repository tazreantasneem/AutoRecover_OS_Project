import json
import re
import threading
from pathlib import Path


class EventLogger:
    """Append-only global and per-application JSONL event logger."""

    def __init__(self, path="data/events.jsonl", application_dir=None):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self.application_dir = (
            Path(application_dir) if application_dir
            else self.path.parent / "application_logs"
        )
        self.application_dir.mkdir(parents=True, exist_ok=True)

    @staticmethod
    def _safe_name(value):
        name = Path(str(value or "AutoRecover")).stem
        name = re.sub(r"[^A-Za-z0-9_.-]+", "_", name).strip("._")
        return (name or "AutoRecover")[:80]

    def write(self, event, application=None):
        payload = dict(event)
        app_name = self._safe_name(
            application or payload.get("application") or "AutoRecover"
        )
        payload["application"] = app_name
        line = json.dumps(payload, ensure_ascii=False) + "\n"

        # Serialize writes from the UI and supervisor threads so JSONL records
        # cannot interleave or be partially duplicated within this process.
        app_path = self.application_dir / f"{app_name}.jsonl"
        with self._lock:
            with self.path.open("a", encoding="utf-8") as handle:
                handle.write(line)
                handle.flush()
            # A dedicated stream per monitored application preserves filtering.
            with app_path.open("a", encoding="utf-8") as handle:
                handle.write(line)
                handle.flush()

    def read_all(self):
        with self._lock:
            if not self.path.exists():
                return []
            rows = []
            for line in self.path.read_text(encoding="utf-8").splitlines():
                try:
                    rows.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
            return rows

    def read_application(self, application):
        app_path = self.application_dir / f"{self._safe_name(application)}.jsonl"
        with self._lock:
            if not app_path.exists():
                return []
            rows = []
            for line in app_path.read_text(encoding="utf-8").splitlines():
                try:
                    rows.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
            return rows
