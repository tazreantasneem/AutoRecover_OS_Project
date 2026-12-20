import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path


class CheckpointManager:
    """
    Saves application-supplied state, not arbitrary OS process memory.
    Maintains a primary checkpoint plus a bounded history of valid snapshots.
    """

    def __init__(self, path="data/checkpoint.json", retention=5):
        self.path = Path(path)
        self.history_dir = self.path.parent / f"{self.path.stem}_history"
        self.retention = max(1, int(retention))
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.history_dir.mkdir(parents=True, exist_ok=True)

    @staticmethod
    def _atomic_json_write(path, data):
        path = Path(path)
        temp = path.with_name(
            f"{path.name}.{os.getpid()}.{time.time_ns()}.tmp"
        )
        try:
            with temp.open("w", encoding="utf-8") as handle:
                json.dump(data, handle, indent=2, ensure_ascii=False)
                handle.flush()
                os.fsync(handle.fileno())
            last_error = None
            for attempt in range(8):
                try:
                    os.replace(temp, path)
                    return
                except PermissionError as error:
                    last_error = error
                    time.sleep(0.05 * (attempt + 1))
            raise last_error
        finally:
            try:
                temp.unlink(missing_ok=True)
            except OSError:
                pass

    def save(self, state):
        if not isinstance(state, dict):
            raise TypeError("Checkpoint state must be a dictionary.")
        saved_at = datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")
        record = {
            "format_version": 1,
            "saved_at": saved_at,
            "saved_at_epoch": time.time(),
            "state": state
        }
        self._atomic_json_write(self.path, record)

        snapshot_name = f"checkpoint_{time.time_ns()}_{os.getpid()}.json"
        self._atomic_json_write(self.history_dir / snapshot_name, record)
        self._prune_history()
        return record

    def _read_valid(self, path):
        try:
            record = json.loads(Path(path).read_text(encoding="utf-8"))
            if not isinstance(record, dict):
                return None
            state = record.get("state")
            if not isinstance(state, dict):
                # Backward compatibility with the original {counter, saved_at} file.
                if "counter" in record:
                    state = {"counter": int(record["counter"])}
                    record = {
                        "format_version": 0,
                        "saved_at": record.get("saved_at", ""),
                        "saved_at_epoch": Path(path).stat().st_mtime,
                        "state": state
                    }
                else:
                    return None
            record["state"] = state
            if "saved_at_epoch" not in record:
                record["saved_at_epoch"] = Path(path).stat().st_mtime
            return record
        except (OSError, ValueError, TypeError, json.JSONDecodeError):
            return None

    def _all_valid(self):
        candidates = []
        if self.path.exists():
            record = self._read_valid(self.path)
            if record:
                candidates.append(record)
        for item in self.history_dir.glob("checkpoint_*.json"):
            record = self._read_valid(item)
            if record:
                candidates.append(record)
        candidates.sort(key=lambda item: float(item.get("saved_at_epoch", 0)))
        return candidates

    def restore_latest(self, default=None):
        candidates = self._all_valid()
        if not candidates:
            return default if default is not None else {}
        return candidates[-1]["state"]

    def restore(self, default=None):
        return self.restore_latest(default)

    def _prune_history(self):
        files = sorted(
            self.history_dir.glob("checkpoint_*.json"),
            key=lambda item: item.stat().st_mtime
        )
        for old in files[:-self.retention]:
            try:
                old.unlink()
            except OSError:
                pass

    def history_count(self):
        return len(list(self.history_dir.glob("checkpoint_*.json")))

    def storage_stats(self):
        """Return bounded checkpoint retention and disk usage information."""
        history_files = list(self.history_dir.glob("checkpoint_*.json"))
        files = ([self.path] if self.path.exists() else []) + history_files
        total_bytes = 0
        for item in files:
            try:
                total_bytes += item.stat().st_size
            except OSError:
                pass
        return {
            "history_count": len(history_files),
            "retention_limit": self.retention,
            "total_bytes": total_bytes,
            "total_kb": total_bytes / 1024.0
        }

