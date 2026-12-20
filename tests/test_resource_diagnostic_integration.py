import tempfile
import unittest
from pathlib import Path

from autorecover.core.supervisor import ProcessSupervisor
from autorecover.diagnosis.diagnoser import FailureDiagnoser
from autorecover.logging.diagnostic_history import DiagnosticHistoryStore


class DummyProcess:
    pid = 43210


class ResourceDiagnosticIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.supervisor = ProcessSupervisor.__new__(ProcessSupervisor)
        self.supervisor.diagnoser = FailureDiagnoser()
        self.supervisor.diagnostic_history = DiagnosticHistoryStore(
            Path(self.temp_dir.name) / "diagnostic_history.json"
        )
        self.supervisor.process = DummyProcess()
        self.supervisor.last_stats = {"cpu": 12.5, "rss_mb": 62.1}
        self.events = []
        self.supervisor.emit = (
            lambda kind, message, **details:
            self.events.append((kind, message, details))
        )

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_memory_limit_is_persisted_as_warning(self):
        result = self.supervisor.record_resource_violation(
            "MEMORY LIMIT: 62.1 MB reached configured limit of 60.0 MB"
        )
        self.assertEqual(result["category"], "RESOURCE-LIMIT VIOLATION: MEMORY")
        summary = self.supervisor.diagnostic_history.summary()
        self.assertEqual(summary["total"], 0)
        self.assertEqual(summary["warning_total"], 1)

    def test_cpu_limit_is_persisted_as_warning(self):
        result = self.supervisor.record_resource_violation(
            "CPU LIMIT: 92.0% reached configured limit of 85.0%",
            {"cpu": 92.0, "rss_mb": 20.0}
        )
        self.assertEqual(result["category"], "RESOURCE-LIMIT VIOLATION: CPU")
        self.assertEqual(self.supervisor.diagnostic_history.summary()["warning_total"], 1)

    def test_growth_advisory_is_not_counted_as_limit_violation(self):
        result = self.supervisor.record_resource_violation(
            "POSSIBLE MEMORY LEAK: RAM increased by 20.0 MB"
        )
        self.assertIsNone(result)
        self.assertEqual(self.supervisor.diagnostic_history.summary()["total"], 0)

    def test_diagnostic_event_is_emitted(self):
        self.supervisor.record_resource_violation(
            "MEMORY LIMIT: 62.1 MB reached configured limit of 60.0 MB"
        )
        self.assertEqual(self.events[0][0], "RESOURCE WARNING")
        self.assertEqual(self.events[0][2]["pid"], 43210)

    def test_resource_warning_is_not_counted_as_confirmed_failure(self):
        self.supervisor.record_resource_violation(
            "MEMORY LIMIT: additional RSS 36.0 MB reached configured limit of 35.0 MB"
        )
        summary = self.supervisor.diagnostic_history.summary()
        self.assertEqual(summary["total"], 0)
        self.assertEqual(summary["warning_total"], 1)
        self.assertEqual(summary["by_category"], {})


if __name__ == "__main__":
    unittest.main()
