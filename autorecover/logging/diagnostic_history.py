import json
import os
import threading
from collections import Counter
from pathlib import Path


class DiagnosticHistoryStore:
    """Bounded persistent history for classified failures and recurring patterns."""

    def __init__(self, path, max_records=500):
        self.path = Path(path)
        self.max_records = max(20, int(max_records))
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()

    def list_records(self):
        with self._lock:
            try:
                payload = json.loads(self.path.read_text(encoding="utf-8"))
                return payload if isinstance(payload, list) else []
            except (OSError, json.JSONDecodeError):
                return []

    def add(self, record):
        with self._lock:
            records = self.list_records()
            records.append(dict(record))
            records = records[-self.max_records:]
            temp = self.path.with_name(
                f"{self.path.name}.{os.getpid()}.{threading.get_ident()}.tmp"
            )
            try:
                with temp.open("w", encoding="utf-8") as handle:
                    json.dump(records, handle, indent=2, ensure_ascii=False)
                    handle.flush()
                    os.fsync(handle.fileno())
                os.replace(temp, self.path)
            finally:
                try:
                    temp.unlink(missing_ok=True)
                except OSError:
                    pass
            return records


    def add_or_update_incident(self, record):
        """Store one diagnosis per recovery incident, updating retry details."""
        incident_id = record.get("incident_id")
        if not incident_id:
            return self.add(record)
        with self._lock:
            records = self.list_records()
            for index in range(len(records) - 1, -1, -1):
                if records[index].get("incident_id") == incident_id:
                    merged = dict(records[index])
                    merged.update(record)
                    merged["diagnostic_updates"] = int(merged.get("diagnostic_updates", 0)) + 1
                    records[index] = merged
                    break
            else:
                records.append(dict(record))
            records = records[-self.max_records:]
            temp = self.path.with_name(
                f"{self.path.name}.{os.getpid()}.{threading.get_ident()}.tmp"
            )
            try:
                with temp.open("w", encoding="utf-8") as handle:
                    json.dump(records, handle, indent=2, ensure_ascii=False)
                    handle.flush()
                    os.fsync(handle.fileno())
                os.replace(temp, self.path)
            finally:
                try:
                    temp.unlink(missing_ok=True)
                except OSError:
                    pass
            return records

    def summary(self):
        records = self.list_records()
        warnings = [item for item in records if item.get("severity") == "WARNING" or item.get("failure_type") == "resource_warning"]
        failures = [item for item in records if item not in warnings]
        by_category = Counter(item.get("category", "UNKNOWN") for item in failures)
        by_signature = Counter(item.get("signature", "") for item in failures)
        recurring = [
            {"signature": signature, "count": count}
            for signature, count in by_signature.items()
            if signature and count > 1
        ]
        recurring.sort(key=lambda item: item["count"], reverse=True)
        return {
            "total": len(failures),
            "warning_total": len(warnings),
            "by_category": dict(by_category),
            "recurring": recurring,
            "latest": failures[-1] if failures else None,
            "latest_warning": warnings[-1] if warnings else None
        }
