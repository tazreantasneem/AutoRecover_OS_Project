import os
import tempfile
import unittest
from pathlib import Path

import psutil
from autorecover.monitoring.windows_recovery import LaunchConfigStore, WindowsApplicationRecovery


class WindowsRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.exe = Path(self.tmp.name) / ("demo.exe" if os.name == "nt" else "demo")
        self.exe.write_text("placeholder", encoding="utf-8")
        self.store = LaunchConfigStore(Path(self.tmp.name) / "launch.json")
        self.recovery = WindowsApplicationRecovery(self.store)

    def test_register_and_reload_authorized_launch_config(self):
        self.store.register(str(self.exe), ["--demo"], self.tmp.name, True)
        reloaded = LaunchConfigStore(Path(self.tmp.name) / "launch.json")
        config = reloaded.get(str(self.exe))
        self.assertTrue(config["authorized"])
        self.assertEqual(config["arguments"], ["--demo"])

    def test_unregistered_executable_cannot_launch(self):
        with self.assertRaises(PermissionError):
            self.recovery.launch(str(self.exe))

    def test_missing_executable_rejected(self):
        with self.assertRaises(FileNotFoundError):
            self.store.register(str(Path(self.tmp.name) / "missing.exe"))

    def test_identity_matches_current_process(self):
        proc = psutil.Process(os.getpid())
        self.assertTrue(self.recovery.identity_matches(os.getpid(), proc.create_time()))

    def test_identity_mismatch_refuses_termination(self):
        proc = psutil.Process(os.getpid())
        with self.assertRaises(psutil.NoSuchProcess):
            self.recovery.terminate_if_same_process(os.getpid(), proc.create_time() - 1000)

    def test_windows_directory_executable_is_protected(self):
        old = os.environ.get("WINDIR")
        try:
            os.environ["WINDIR"] = self.tmp.name
            self.assertTrue(self.recovery.is_protected_executable(str(self.exe)))
        finally:
            if old is None:
                os.environ.pop("WINDIR", None)
            else:
                os.environ["WINDIR"] = old

    def test_revoke_removes_authorization(self):
        self.store.register(str(self.exe), authorized=True)
        self.store.revoke(str(self.exe))
        self.assertIsNone(self.store.get(str(self.exe)))

    def test_visible_window_enumeration_is_safe_off_windows(self):
        if os.name != "nt":
            self.assertEqual(self.recovery.visible_windows_for_pid(os.getpid()), [])

    def test_graceful_window_close_refuses_non_windows(self):
        if os.name != "nt":
            proc = psutil.Process(os.getpid())
            with self.assertRaises(OSError):
                self.recovery.request_graceful_window_close(os.getpid(), proc.create_time())


    def test_capture_launch_spec_preserves_python_script_argument(self):
        from unittest.mock import Mock, patch
        python_exe = str(Path(self.tmp.name) / "python.exe")
        script = Path(self.tmp.name) / "crash_test.py"
        script.write_text("print('test')", encoding="utf-8")
        fake = Mock()
        fake.exe.return_value = python_exe
        fake.cmdline.return_value = [python_exe, "crash_test.py"]
        fake.cwd.return_value = self.tmp.name
        with patch("autorecover.monitoring.windows_recovery.psutil.Process", return_value=fake):
            spec = self.recovery.capture_launch_spec(12345)
        self.assertEqual(spec["executable"], python_exe)
        self.assertEqual(spec["arguments"], [str(script)])
        self.assertEqual(spec["working_directory"], self.tmp.name)

    def test_capture_launch_spec_preserves_normal_executable_arguments(self):
        from unittest.mock import Mock, patch
        exe = str(Path(self.tmp.name) / "demo.exe")
        fake = Mock()
        fake.exe.return_value = exe
        fake.cmdline.return_value = [exe, "--mode", "safe"]
        fake.cwd.return_value = self.tmp.name
        with patch("autorecover.monitoring.windows_recovery.psutil.Process", return_value=fake):
            spec = self.recovery.capture_launch_spec(12345)
        self.assertEqual(spec["arguments"], ["--mode", "safe"])


if __name__ == "__main__":
    unittest.main()
