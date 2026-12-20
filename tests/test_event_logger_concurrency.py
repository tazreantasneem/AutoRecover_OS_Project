import tempfile
import threading
import unittest
from pathlib import Path

from autorecover.logging.event_logger import EventLogger


class EventLoggerConcurrencyTests(unittest.TestCase):
    def test_concurrent_writes_remain_valid_json_lines(self):
        with tempfile.TemporaryDirectory() as directory:
            logger = EventLogger(Path(directory) / "events.jsonl")
            threads = []
            for worker in range(4):
                thread = threading.Thread(
                    target=lambda w=worker: [
                        logger.write({"kind": "TEST", "worker": w, "index": i}, application="demo")
                        for i in range(50)
                    ]
                )
                threads.append(thread)
                thread.start()
            for thread in threads:
                thread.join()
            self.assertEqual(len(logger.read_all()), 200)
            self.assertEqual(len(logger.read_application("demo")), 200)


if __name__ == "__main__":
    unittest.main()
