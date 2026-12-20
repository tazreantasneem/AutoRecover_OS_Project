import json
import threading
from pathlib import Path


class ResourceHistoryStore:
    """Append-only resource telemetry with a bounded on-disk history."""

    def __init__(self, path, max_records=2000):
        self.path = Path(path)
        self.max_records = max(100, int(max_records))
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()

    def add(self, sample):
        row = dict(sample)
        with self._lock:
            with self.path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(row, ensure_ascii=False) + "\n")
            # Bound the file size by retaining only the newest N samples.
            try:
                lines = self.path.read_text(encoding="utf-8").splitlines()
                if len(lines) > self.max_records:
                    temp = self.path.with_suffix(self.path.suffix + ".tmp")
                    temp.write_text(
                        "\n".join(lines[-self.max_records:]) + "\n",
                        encoding="utf-8"
                    )
                    temp.replace(self.path)
            except OSError:
                pass

    def list_records(self):
        if not self.path.exists():
            return []
        rows = []
        with self._lock:
            for line in self.path.read_text(encoding="utf-8").splitlines():
                try:
                    item = json.loads(line)
                    if isinstance(item, dict):
                        rows.append(item)
                except json.JSONDecodeError:
                    continue
        return rows[-self.max_records:]

    def summary(self):
        rows = self.list_records()
        if not rows:
            return {"samples": 0, "average_cpu": 0.0, "average_ram_mb": 0.0,
                    "average_cycle_ms": 0.0, "average_overhead_pct": 0.0,
                    "average_supervisor_cpu_cycle_pct": None}
        def mean(key):
            values = [float(row.get(key, 0.0)) for row in rows]
            return sum(values) / len(values) if values else 0.0
        cpu_samples = [row.get("supervisor_cpu_cycle_pct") for row in rows
                       if row.get("supervisor_cpu_cycle_pct") is not None]
        return {
            "samples": len(rows),
            "average_cpu": mean("cpu_percent"),
            "average_ram_mb": mean("ram_mb"),
            "average_cycle_ms": mean("monitor_cycle_ms"),
            "average_overhead_pct": mean("estimated_overhead_pct"),
            "average_supervisor_cpu_cycle_pct": (
                sum(float(value) for value in cpu_samples) / len(cpu_samples)
                if cpu_samples else None
            )
        }
