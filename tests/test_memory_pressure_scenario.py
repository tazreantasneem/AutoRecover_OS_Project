import time
import unittest

from autorecover.scenarios.memory_pressure import (
    MEMORY_LIMIT_MB, MAX_EXTRA_ALLOCATION_MB, initial_state,
    mark_pressure_started, mark_pressure_recovered, reset_state,
)
from autorecover.resources.resource_analyzer import ResourceAnalyzer
from autorecover.diagnosis.diagnoser import FailureDiagnoser


class MemoryPressureScenarioTests(unittest.TestCase):
    def test_memory_pressure_demo_is_bounded_and_uses_35mb_limit(self):
        self.assertEqual(MEMORY_LIMIT_MB, 35.0)
        self.assertLessEqual(MAX_EXTRA_ALLOCATION_MB, 48)

    def test_memory_pressure_state_prevents_repeating_load_after_restart(self):
        state = mark_pressure_started(initial_state())
        self.assertTrue(state["pressure_test_started"])
        self.assertFalse(state["pressure_test_recovered"])
        recovered = mark_pressure_recovered(state)
        self.assertTrue(recovered["pressure_test_started"])
        self.assertTrue(recovered["pressure_test_recovered"])
        self.assertEqual(recovered["status"], "RECOVERED")
        self.assertFalse(reset_state()["pressure_test_started"])

    def test_absolute_memory_limit_emits_warning_and_sustained_reason(self):
        analyzer = ResourceAnalyzer(
            memory_limit_mb=MEMORY_LIMIT_MB,
            resource_recovery_enabled=True,
            resource_recovery_sustain_seconds=0.1,
        )
        analyzer.add(cpu=0, ram=36, recovery_eligible=True)
        self.assertTrue(any(item.startswith("MEMORY LIMIT:") for item in analyzer.report()["anomalies"]))
        time.sleep(0.12)
        analyzer.add(cpu=0, ram=37, recovery_eligible=True)
        self.assertTrue(analyzer.report()["critical_recovery_reason"].startswith("MEMORY LIMIT sustained:"))

    def test_memory_limit_is_not_recovered_when_test_is_not_armed(self):
        analyzer = ResourceAnalyzer(
            memory_limit_mb=MEMORY_LIMIT_MB,
            resource_recovery_enabled=False,
            resource_recovery_sustain_seconds=0.1,
        )
        analyzer.add(cpu=0, ram=80, recovery_eligible=False)
        report = analyzer.report()
        self.assertTrue(any(item.startswith("MEMORY LIMIT:") for item in report["anomalies"]))
        self.assertIsNone(report["critical_recovery_reason"])

    def test_memory_limit_has_specific_diagnosis(self):
        diagnosis = FailureDiagnoser().classify(
            "MEMORY LIMIT sustained: RSS 37.0 MB exceeded configured 35.0 MB limit"
        )
        self.assertEqual(diagnosis["category"], "RESOURCE-LIMIT VIOLATION: MEMORY")

    def test_additional_memory_threshold_uses_startup_baseline(self):
        analyzer = ResourceAnalyzer(
            memory_limit_mb=35.0,
            memory_limit_is_delta=True,
            resource_recovery_enabled=False,
        )
        analyzer.add(cpu=0, ram=82.0, recovery_eligible=False)
        analyzer.add(cpu=0, ram=116.0, recovery_eligible=True)
        report = analyzer.report()
        self.assertEqual(report["memory_baseline_mb"], 82.0)
        self.assertEqual(report["memory_delta_from_baseline_mb"], 34.0)
        self.assertFalse(any(item.startswith("MEMORY LIMIT:") for item in report["anomalies"]))
        analyzer.add(cpu=0, ram=118.0, recovery_eligible=True)
        report = analyzer.report()
        self.assertEqual(report["memory_delta_from_baseline_mb"], 36.0)
        self.assertTrue(any(item.startswith("MEMORY LIMIT:") for item in report["anomalies"]))

    def test_additional_memory_threshold_requires_sustained_exceedance(self):
        analyzer = ResourceAnalyzer(
            memory_limit_mb=35.0,
            memory_limit_is_delta=True,
            resource_recovery_enabled=True,
            resource_recovery_sustain_seconds=0.1,
        )
        analyzer.add(cpu=0, ram=80.0, recovery_eligible=False)
        analyzer.add(cpu=0, ram=116.0, recovery_eligible=True)
        self.assertIsNone(analyzer.report()["critical_recovery_reason"])
        time.sleep(0.12)
        analyzer.add(cpu=0, ram=117.0, recovery_eligible=True)
        reason = analyzer.report()["critical_recovery_reason"]
        self.assertIsNotNone(reason)
        self.assertIn("additional RSS", reason)
        self.assertIn("baseline 80.0 MB", reason)


if __name__ == "__main__":
    unittest.main()
