import tempfile
import unittest
from pathlib import Path

from autorecover.logging.diagnostic_history import DiagnosticHistoryStore


class DiagnosticHistoryTests(unittest.TestCase):
    def test_resource_warning_is_separate_from_confirmed_failure(self):
        with tempfile.TemporaryDirectory() as directory:
            store = DiagnosticHistoryStore(Path(directory) / "diagnostics.json")
            store.add({"category": "RESOURCE-LIMIT VIOLATION: MEMORY",
                       "severity": "WARNING", "failure_type": "resource_warning",
                       "signature": "memory|threshold"})
            store.add({"category": "RESOURCE-LIMIT VIOLATION: MEMORY",
                       "severity": "FAILURE", "failure_type": "resource_limit",
                       "signature": "memory|threshold", "incident_id": "INC-1"})
            summary = store.summary()
            self.assertEqual(summary["warning_total"], 1)
            self.assertEqual(summary["total"], 1)
            self.assertEqual(summary["by_category"]["RESOURCE-LIMIT VIOLATION: MEMORY"], 1)

    def test_retries_update_one_incident_record(self):
        with tempfile.TemporaryDirectory() as directory:
            store = DiagnosticHistoryStore(Path(directory) / "diagnostics.json")
            store.add_or_update_incident({"incident_id": "INC-1", "category": "APPLICATION CRASH",
                                          "severity": "FAILURE", "attempt": 1,
                                          "signature": "crash|worker"})
            store.add_or_update_incident({"incident_id": "INC-1", "category": "APPLICATION CRASH",
                                          "severity": "FAILURE", "attempt": 2,
                                          "signature": "crash|worker"})
            summary = store.summary()
            self.assertEqual(summary["total"], 1)
            self.assertEqual(store.list_records()[0]["attempt"], 2)
            self.assertEqual(store.list_records()[0]["diagnostic_updates"], 1)


if __name__ == "__main__":
    unittest.main()
