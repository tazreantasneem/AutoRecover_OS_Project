import unittest
from types import SimpleNamespace
from unittest.mock import patch

from autorecover.detection.failure_detector import FailureDetector


class MultiStageHangTests(unittest.TestCase):
    def setUp(self):
        self.config = SimpleNamespace(
            moving_average_window=3,
            heartbeat_timeout=5.0,
            heartbeat_delay_after=2.0,
            heartbeat_suspect_after=3.5,
            memory_limit_mb=0,
            cpu_limit_percent=0
        )
        self.detector = FailureDetector(self.config)
        self.detector.check({}, {"beat": 1})

    def test_delay_stage(self):
        with patch("autorecover.detection.failure_detector.time.monotonic", return_value=self.detector.heartbeat_changed + 2.2):
            failure = self.detector.check({}, {"beat": 1})
        self.assertIsNone(failure)
        self.assertEqual(self.detector.hang_stage, "TEMPORARY_DELAY")
        self.assertTrue(self.detector.stage_changed)

    def test_suspected_stage(self):
        with patch("autorecover.detection.failure_detector.time.monotonic", return_value=self.detector.heartbeat_changed + 3.7):
            failure = self.detector.check({}, {"beat": 1})
        self.assertIsNone(failure)
        self.assertEqual(self.detector.hang_stage, "SUSPECTED_HANG")

    def test_confirmed_stage(self):
        with patch("autorecover.detection.failure_detector.time.monotonic", return_value=self.detector.heartbeat_changed + 5.2):
            failure = self.detector.check({}, {"beat": 1})
        self.assertIsNotNone(failure)
        self.assertEqual(self.detector.hang_stage, "CONFIRMED_HANG")

    def test_heartbeat_resume_clears_stage(self):
        with patch("autorecover.detection.failure_detector.time.monotonic", return_value=self.detector.heartbeat_changed + 3.7):
            self.detector.check({}, {"beat": 1})
        with patch("autorecover.detection.failure_detector.time.monotonic", return_value=self.detector.heartbeat_changed + 3.8):
            self.detector.check({}, {"beat": 2})
        self.assertEqual(self.detector.hang_stage, "NORMAL")


if __name__ == "__main__":
    unittest.main()
