import json
import tempfile
import unittest
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from autorecover.logging.crash_history import CrashHistoryStore


class CrashHistoryStoreTests(unittest.TestCase):
    def test_records_persist_and_reload(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "data" / "crash_history.json"
            store = CrashHistoryStore(path)
            record = {
                "timestamp": "2026-12-19T22:30:00+06:00",
                "pid": 1234,
                "exit_code": 1,
                "failure_type": "unexpected_process_termination",
                "reason": "Process exited unexpectedly with code 1"
            }
            self.assertEqual(store.add(record), 1)
            self.assertEqual(CrashHistoryStore(path).list_records(), [record])

    def test_corrupt_history_starts_empty(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "crash_history.json"
            path.write_text("{not valid json", encoding="utf-8")
            store = CrashHistoryStore(path)
            self.assertEqual(store.list_records(), [])
            store.add({"pid": 9, "exit_code": 2})
            self.assertEqual(len(store.list_records()), 1)

    def test_multiple_crashes_are_retained(self):
        with tempfile.TemporaryDirectory() as temp:
            store = CrashHistoryStore(Path(temp) / "crash_history.json")
            store.add({"pid": 1, "exit_code": 1})
            store.add({"pid": 2, "exit_code": 3})
            records = store.list_records()
            self.assertEqual([r["pid"] for r in records], [1, 2])


if __name__ == "__main__":
    unittest.main()
