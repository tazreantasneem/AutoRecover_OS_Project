import unittest

from autorecover.monitoring.windows_processes import WindowsProcessCatalog


class WindowsProcessCatalogTests(unittest.TestCase):
    def test_lists_current_process(self):
        catalog = WindowsProcessCatalog()
        rows = catalog.list_processes()
        self.assertTrue(rows)
        self.assertTrue(any(row["pid"] > 0 for row in rows))

    def test_can_snapshot_current_process(self):
        import os
        catalog = WindowsProcessCatalog()
        data = catalog.snapshot(os.getpid())
        self.assertEqual(data["pid"], os.getpid())
        self.assertGreaterEqual(data["rss_mb"], 0)
        self.assertIn("cpu_percent", data)

    def test_snapshot_rejects_pid_identity_mismatch(self):
        import os
        import psutil
        catalog = WindowsProcessCatalog()
        actual = psutil.Process(os.getpid()).create_time()
        with self.assertRaises(psutil.NoSuchProcess):
            catalog.snapshot(os.getpid(), expected_create_time=actual - 1000)

    def test_hung_window_probe_is_optional_off_windows(self):
        import os
        if os.name != "nt":
            self.assertIsNone(WindowsProcessCatalog.is_gui_window_hung(os.getpid()))


if __name__ == "__main__":
    unittest.main()
