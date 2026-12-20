import json
import tempfile
import unittest
from pathlib import Path

from autorecover.logging.event_logger import EventLogger


class ApplicationEventLoggerTests(unittest.TestCase):
    def test_writes_global_and_application_specific_logs(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            logger = EventLogger(
                root / "events.jsonl",
                application_dir=root / "application_logs"
            )
            logger.write(
                {"kind": "CRASH", "message": "worker exited", "pid": 123},
                application="sample_worker.py"
            )

            self.assertEqual(len(logger.read_all()), 1)
            app_events = logger.read_application("sample_worker")
            self.assertEqual(len(app_events), 1)
            self.assertEqual(app_events[0]["application"], "sample_worker")
            self.assertEqual(app_events[0]["pid"], 123)

    def test_unsafe_application_name_is_sanitized(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            logger = EventLogger(root / "events.jsonl")
            logger.write({"kind": "INFO"}, application="../../bad/name.py")
            files = list((root / "application_logs").glob("*.jsonl"))
            self.assertEqual(len(files), 1)
            self.assertNotIn("..", files[0].name)


if __name__ == "__main__":
    unittest.main()
