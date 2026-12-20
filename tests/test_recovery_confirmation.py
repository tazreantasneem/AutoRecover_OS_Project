import unittest
from threading import RLock
from unittest.mock import patch

from autorecover.core.supervisor import ProcessSupervisor


class RecoveryConfirmationTests(unittest.TestCase):
    def setUp(self):
        self.supervisor = ProcessSupervisor.__new__(ProcessSupervisor)
        self.supervisor._process_lock = RLock()
        self.supervisor._recovery_pending_pid = 4321
        self.supervisor._recovery_started_at = 102.0
        self.supervisor._active_incident_id = "INCIDENT123"
        self.supervisor._incident_started_monotonic = 100.0
        self.supervisor._incident_started_at = "2026-12-20T00:00:00+06:00"
        self.supervisor.restart_count = 2
        self.supervisor._pre_recovery_rss_mb = 64.0
        self.supervisor._pre_recovery_available_mb = 1000.0
        self.events = []
        self.supervisor.emit = lambda kind, message, **details: self.events.append(
            (kind, message, details)
        )

    def test_old_process_heartbeat_cannot_confirm_new_pid(self):
        result = self.supervisor.confirm_recovery(4321, {"pid": 1111, "beat": 9})
        self.assertFalse(result)
        self.assertEqual(self.supervisor._recovery_pending_pid, 4321)
        self.assertEqual(self.events, [])

    def test_matching_pid_confirms_and_measures_full_incident_duration(self):
        with patch("autorecover.core.supervisor.time.monotonic", return_value=110.0):
            result = self.supervisor.confirm_recovery(4321, {"pid": 4321, "beat": 1})
        self.assertTrue(result)
        kind, _message, details = self.events[0]
        self.assertEqual(kind, "RECOVERY SUCCESS")
        self.assertEqual(details["incident_id"], "INCIDENT123")
        self.assertEqual(details["recovery_duration_seconds"], 10.0)
        self.assertEqual(details["previous_process_rss_mb"], 64.0)
        self.assertEqual(details["replacement_process_rss_mb"], 0.0)
        self.assertEqual(details["estimated_process_rss_reduction_mb"], 64.0)
        self.assertIsNotNone(details["system_available_ram_after_mb"])
        self.assertIsNotNone(details["system_available_ram_delta_mb"])
        self.assertIsNone(self.supervisor._active_incident_id)

    def test_stop_during_backoff_leaves_cancellation_to_recovery_thread(self):
        self.supervisor.running = True
        self.supervisor._recovery_in_progress = True
        self.supervisor.process = None
        self.supervisor.emit = lambda kind, message, **details: self.events.append(
            (kind, message, details)
        )
        self.supervisor._terminate_current_process_locked = lambda reason: None
        self.supervisor.stop()
        self.assertFalse(self.supervisor.running)
        self.assertFalse(any(kind == "RECOVERY CANCELLED" for kind, _, _ in self.events))

    def test_stop_after_launch_records_one_cancellation(self):
        self.supervisor.running = True
        self.supervisor._recovery_in_progress = False
        self.supervisor.process = None
        self.supervisor._terminate_current_process_locked = lambda reason: None
        self.supervisor.stop()
        cancellations = [event for event in self.events if event[0] == "RECOVERY CANCELLED"]
        self.assertEqual(len(cancellations), 1)
        self.assertEqual(cancellations[0][2]["incident_id"], "INCIDENT123")


if __name__ == "__main__":
    unittest.main()
