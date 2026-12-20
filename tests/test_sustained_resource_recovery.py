import unittest
from unittest.mock import patch

from autorecover.resources.resource_analyzer import ResourceAnalyzer


class SustainedResourceRecoveryTests(unittest.TestCase):
    def test_cpu_spike_alone_does_not_trigger_immediate_recovery(self):
        analyzer = ResourceAnalyzer(
            window=3,
            cpu_limit_percent=20,
            memory_limit_mb=0,
            resource_recovery_enabled=True,
            resource_recovery_sustain_seconds=3.0,
        )
        with patch("autorecover.resources.resource_analyzer.time.monotonic", return_value=10.0):
            analyzer.add(95, 20)
            report = analyzer.report()
        self.assertIsNone(report["critical_recovery_reason"])

    def test_sustained_cpu_limit_triggers_recovery_reason(self):
        analyzer = ResourceAnalyzer(
            window=3,
            cpu_limit_percent=20,
            memory_limit_mb=0,
            resource_recovery_enabled=True,
            resource_recovery_sustain_seconds=3.0,
        )
        for sample_time in (10.0, 11.0, 12.0):
            with patch("autorecover.resources.resource_analyzer.time.monotonic", return_value=sample_time):
                analyzer.add(60, 20)
                analyzer.report()
        with patch("autorecover.resources.resource_analyzer.time.monotonic", return_value=13.2):
            report = analyzer.report()
        self.assertIn("CPU LIMIT sustained", report["critical_recovery_reason"])

    def test_one_cpu_spike_followed_by_low_usage_does_not_trigger_recovery(self):
        analyzer = ResourceAnalyzer(
            window=5,
            cpu_limit_percent=20,
            memory_limit_mb=0,
            resource_recovery_enabled=True,
            resource_recovery_sustain_seconds=3.0,
        )
        samples = [(10.0, 100), (11.0, 0), (12.0, 0), (13.1, 0)]
        for sample_time, cpu in samples:
            with patch("autorecover.resources.resource_analyzer.time.monotonic", return_value=sample_time):
                analyzer.add(cpu, 20)
                report = analyzer.report()
        self.assertIsNone(report["critical_recovery_reason"])

    def test_memory_limit_must_remain_exceeded_for_sustain_period(self):
        analyzer = ResourceAnalyzer(
            window=3,
            cpu_limit_percent=0,
            memory_limit_mb=50,
            resource_recovery_enabled=True,
            resource_recovery_sustain_seconds=3.0,
        )
        with patch("autorecover.resources.resource_analyzer.time.monotonic", return_value=5.0):
            analyzer.add(1, 60)
            self.assertIsNone(analyzer.report()["critical_recovery_reason"])
        with patch("autorecover.resources.resource_analyzer.time.monotonic", return_value=8.1):
            report = analyzer.report()
        self.assertIn("MEMORY LIMIT sustained", report["critical_recovery_reason"])

    def test_recovery_timer_resets_when_resource_returns_below_limit(self):
        analyzer = ResourceAnalyzer(
            window=3,
            cpu_limit_percent=0,
            memory_limit_mb=50,
            resource_recovery_enabled=True,
            resource_recovery_sustain_seconds=3.0,
        )
        with patch("autorecover.resources.resource_analyzer.time.monotonic", return_value=1.0):
            analyzer.add(1, 60)
        with patch("autorecover.resources.resource_analyzer.time.monotonic", return_value=2.0):
            analyzer.add(1, 40)
        with patch("autorecover.resources.resource_analyzer.time.monotonic", return_value=5.5):
            analyzer.add(1, 60)
            report = analyzer.report()
        self.assertIsNone(report["critical_recovery_reason"])

    def test_resource_recovery_waits_until_current_pid_has_heartbeat(self):
        analyzer = ResourceAnalyzer(
            window=3,
            cpu_limit_percent=10,
            memory_limit_mb=50,
            resource_recovery_enabled=True,
            resource_recovery_sustain_seconds=0.1,
        )
        with patch("autorecover.resources.resource_analyzer.time.monotonic", return_value=1.0):
            analyzer.add(90, 60, recovery_eligible=False)
        with patch("autorecover.resources.resource_analyzer.time.monotonic", return_value=10.0):
            self.assertIsNone(analyzer.report()["critical_recovery_reason"])
        with patch("autorecover.resources.resource_analyzer.time.monotonic", return_value=20.0):
            self.assertIsNone(analyzer.report()["critical_recovery_reason"])

    def test_resource_recovery_can_be_disabled(self):
        analyzer = ResourceAnalyzer(
            window=3,
            cpu_limit_percent=0,
            memory_limit_mb=50,
            resource_recovery_enabled=False,
            resource_recovery_sustain_seconds=0.1,
        )
        with patch("autorecover.resources.resource_analyzer.time.monotonic", return_value=1.0):
            analyzer.add(1, 60)
        with patch("autorecover.resources.resource_analyzer.time.monotonic", return_value=10.0):
            report = analyzer.report()
        self.assertIsNone(report["critical_recovery_reason"])


if __name__ == "__main__":
    unittest.main()
