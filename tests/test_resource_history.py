import tempfile
import unittest
from pathlib import Path

from autorecover.resources.resource_history import ResourceHistoryStore


class ResourceHistoryTests(unittest.TestCase):
    def test_summary_reports_measured_supervisor_cpu_when_available(self):
        with tempfile.TemporaryDirectory() as directory:
            store = ResourceHistoryStore(Path(directory) / "resources.jsonl")
            store.add({"cpu_percent": 2, "ram_mb": 30, "monitor_cycle_ms": 5,
                       "estimated_overhead_pct": 1, "supervisor_cpu_cycle_pct": 0.5})
            store.add({"cpu_percent": 4, "ram_mb": 40, "monitor_cycle_ms": 7,
                       "estimated_overhead_pct": 2, "supervisor_cpu_cycle_pct": 1.5})
            summary = store.summary()
            self.assertEqual(summary["samples"], 2)
            self.assertEqual(summary["average_supervisor_cpu_cycle_pct"], 1.0)

    def test_legacy_rows_without_cpu_sample_remain_readable(self):
        with tempfile.TemporaryDirectory() as directory:
            store = ResourceHistoryStore(Path(directory) / "resources.jsonl")
            store.add({"cpu_percent": 1, "ram_mb": 10, "monitor_cycle_ms": 2,
                       "estimated_overhead_pct": 0.2})
            self.assertIsNone(store.summary()["average_supervisor_cpu_cycle_pct"])


if __name__ == "__main__":
    unittest.main()
