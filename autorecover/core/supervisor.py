import subprocess
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path
import psutil

from autorecover.recovery.restart_policy import ExponentialBackoff, RestartLimit
from autorecover.logging.event_logger import EventLogger
from autorecover.detection.failure_detector import FailureDetector
from autorecover.monitoring.process_monitor import ProcessMonitor
from autorecover.diagnosis.diagnoser import FailureDiagnoser
from autorecover.logging.crash_history import CrashHistoryStore
from autorecover.logging.diagnostic_history import DiagnosticHistoryStore


class ProcessSupervisor:
    """Owns exactly one monitored child process and coordinates recovery."""

    def __init__(self, config, event_callback=None):
        self.config = config
        self.logger = EventLogger()
        self.detector = FailureDetector(config)
        self.diagnoser = FailureDiagnoser()
        self.backoff = ExponentialBackoff(
            config.initial_backoff, config.max_backoff
        )
        self.restart_limit = RestartLimit(config.max_restarts)
        self.monitor = ProcessMonitor()
        self.process = None
        self.command = None
        self.restart_count = 0
        self.running = False
        self.event_callback = event_callback or (lambda event: None)
        self._process_lock = threading.RLock()
        self._recovery_in_progress = False

        project_root = Path(__file__).resolve().parents[2]
        self.crash_history = CrashHistoryStore(
            project_root / "data" / "crash_history.json"
        )
        self._reported_exit_pid = None
        self.application_name = "AutoRecover"
        self._recovery_pending_pid = None
        self._recovery_started_at = None  # per-attempt launch timestamp
        self._active_incident_id = None
        self._incident_started_monotonic = None
        self._incident_started_at = None
        self.last_stats = {}
        self.last_exit_code = None
        self._pre_recovery_rss_mb = None
        self._pre_recovery_available_mb = None
        self.diagnostic_history = DiagnosticHistoryStore(
            project_root / "data" / "diagnostic_history.json"
        )

    def emit(self, kind, message, **details):
        event = {
            "time": time.strftime("%Y-%m-%d %H:%M:%S"),
            "kind": kind,
            "message": message,
            "application": getattr(self, "application_name", "AutoRecover"),
            **details
        }
        self.logger.write(event, application=getattr(self, "application_name", "AutoRecover"))
        # Tell the UI callback this event is already persisted, avoiding duplicates.
        event["_persisted"] = True
        self.event_callback(event)

    def launch(self, command):
        """Start one worker. A second launch cannot create a duplicate worker."""
        with self._process_lock:
            if self.process is not None and self.process.poll() is None:
                self.emit(
                    "WARNING",
                    f"Launch ignored: worker PID {self.process.pid} is already running",
                    pid=self.process.pid
                )
                return self.process.pid

            self.command = list(command)
            target = self.command[1] if len(self.command) > 1 else self.command[0]
            self.application_name = Path(str(target)).stem or "monitored_application"
            self.restart_count = 0
            self.restart_limit.reset()
            self.running = True
            return self._spawn_locked()

    def _spawn_locked(self):
        """Spawn while holding _process_lock; never replace a live child."""
        if self.process is not None and self.process.poll() is None:
            raise RuntimeError(
                f"Refusing to spawn a duplicate worker; PID {self.process.pid} is still running"
            )
        if not self.command:
            raise RuntimeError("Cannot start worker: no launch command is configured")

        self.process = subprocess.Popen(self.command)
        self._reported_exit_pid = None
        self.last_stats = {}
        self.last_exit_code = None
        self.monitor.attach(self.process.pid)
        self.detector.reset()
        self.running = True
        self.emit(
            "PROCESS",
            f"Started process PID {self.process.pid}",
            pid=self.process.pid
        )
        return self.process.pid

    def _terminate_current_process_locked(self, reason):
        """Terminate and reap the current child before another one is spawned."""
        process = self.process
        if process is None:
            return

        if process.poll() is None:
            self.emit(
                "INFO",
                f"Stopping previous worker PID {process.pid} before {reason}",
                pid=process.pid
            )
            try:
                process.terminate()
                process.wait(timeout=2.0)
            except subprocess.TimeoutExpired:
                self.emit(
                    "WARNING",
                    f"Worker PID {process.pid} did not stop; forcing termination",
                    pid=process.pid
                )
                process.kill()
                process.wait(timeout=2.0)

        # Only clear the reference if it still points to the process we reaped.
        if self.process is process:
            self.process = None

    def stop(self):
        """Stop monitoring and ensure the worker cannot survive a user Stop."""
        with self._process_lock:
            self.running = False  # Cancels any pending automatic restart.
            if self._active_incident_id and not self._recovery_in_progress:
                # If recover() is currently waiting through backoff, let that
                # thread emit the single cancellation event. Otherwise the
                # replacement is already running and awaiting first heartbeat.
                self.emit(
                    "RECOVERY CANCELLED",
                    "Recovery workflow cancelled by user Stop",
                    incident_id=self._active_incident_id,
                    attempt=self.restart_count,
                    pid=self._recovery_pending_pid
                )
                self._active_incident_id = None
                self._incident_started_monotonic = None
                self._incident_started_at = None
                self._recovery_pending_pid = None
                self._recovery_started_at = None
            self._terminate_current_process_locked("user stop")
            self.emit("INFO", "Monitoring stopped by user")

    def poll_once(self, heartbeat=None):
        with self._process_lock:
            process = self.process
            if process is None:
                return None

            exit_code = process.poll()
            if exit_code is not None:
                process_pid = process.pid
                # A clean user-requested close must not be diagnosed as a crash
                # or trigger an automatic restart.
                if exit_code == 0:
                    self.running = False
                    self.process = None
                    self.emit(
                        "PROCESS EXITED",
                        f"Application PID {process_pid} closed normally",
                        pid=process_pid,
                        exit_code=exit_code
                    )
                    return {"failure": None, "stats": {}, "normal_exit": True, "pid": process_pid}
                self.last_exit_code = exit_code
                reason = f"Process exited unexpectedly with code {exit_code}"

                # Record each terminated process only once.
                if self._reported_exit_pid != process_pid:
                    self._reported_exit_pid = process_pid
                    occurred_at = datetime.now().astimezone().isoformat(
                        timespec="seconds"
                    )
                    record = {
                        "timestamp": occurred_at,
                        "pid": process_pid,
                        "exit_code": exit_code,
                        "failure_type": "unexpected_process_termination",
                        "application": getattr(self, "application_name", "AutoRecover"),
                        "reason": reason
                    }
                    history_count = self.crash_history.add(record)
                    self.emit(
                        "CRASH",
                        reason,
                        pid=process_pid,
                        exit_code=exit_code,
                        failure_timestamp=occurred_at,
                        crash_history_count=history_count
                    )

                return {
                    "failure": "crash",
                    "reason": reason,
                    "exit_code": exit_code,
                    "pid": process_pid
                }

            stats = self.monitor.snapshot()
            if stats:
                self.last_stats = dict(stats)
            failure = self.detector.check(stats, heartbeat)
            return {
                "stats": stats,
                "failure": failure,
                "hang_stage": self.detector.hang_stage,
                "hang_stage_changed": self.detector.stage_changed,
                "hang_stage_message": self.detector.stage_message
            }

    def confirm_recovery(self, pid, heartbeat_data=None, stats=None):
        """Confirm only a heartbeat written by the replacement PID.

        Recovery duration measures the complete incident: failure detection,
        exponential-backoff wait, process launch, and first valid heartbeat.
        """
        with self._process_lock:
            if self._recovery_pending_pid != pid:
                return False
            if not heartbeat_data or heartbeat_data.get("beat") is None:
                return False
            # A stale heartbeat from the previous worker must never validate a
            # newly launched process.
            if heartbeat_data.get("pid") != pid:
                return False

            started = self._incident_started_monotonic
            duration = (
                max(0.0, time.monotonic() - started)
                if started is not None else None
            )
            attempt = self.restart_count
            incident_id = self._active_incident_id
            failure_timestamp = self._incident_started_at
            stats = dict(stats or {})
            replacement_rss_mb = float(stats.get("rss_mb", 0.0) or 0.0)
            try:
                available_after_mb = psutil.virtual_memory().available / (1024 * 1024)
            except (psutil.Error, OSError):
                available_after_mb = None
            available_before_mb = getattr(self, "_pre_recovery_available_mb", None)
            previous_rss_mb = getattr(self, "_pre_recovery_rss_mb", None)
            system_available_delta_mb = (
                available_after_mb - available_before_mb
                if available_after_mb is not None and available_before_mb is not None
                else None
            )
            estimated_process_rss_reduction_mb = (
                previous_rss_mb - replacement_rss_mb
                if previous_rss_mb is not None else None
            )
            self._recovery_pending_pid = None
            self._recovery_started_at = None
            self.emit(
                "RECOVERY SUCCESS",
                f"Recovery incident {incident_id or 'unknown'} confirmed by heartbeat",
                pid=pid,
                attempt=attempt,
                incident_id=incident_id,
                failure_timestamp=failure_timestamp,
                duration_seconds=duration,
                recovery_duration_seconds=duration,
                previous_process_rss_mb=previous_rss_mb,
                replacement_process_rss_mb=replacement_rss_mb,
                estimated_process_rss_reduction_mb=estimated_process_rss_reduction_mb,
                system_available_ram_before_mb=available_before_mb,
                system_available_ram_after_mb=available_after_mb,
                system_available_ram_delta_mb=system_available_delta_mb
            )
            self._pre_recovery_rss_mb = None
            self._pre_recovery_available_mb = None
            self._active_incident_id = None
            self._incident_started_monotonic = None
            self._incident_started_at = None
            return True

    def record_resource_violation(self, reason, stats=None):
        """Persist a threshold warning without counting it as a confirmed failure.

        The sustained-limit recovery path records the single confirmed failure
        diagnosis. This avoids counting one resource incident twice.
        """
        message = str(reason)
        lowered = message.lower()
        if not (lowered.startswith("memory limit:") or lowered.startswith("cpu limit:")):
            return None
        stats = dict(stats or self.last_stats or {})
        diagnosis = self.diagnoser.classify(message)
        occurred_at = datetime.now().astimezone().isoformat(timespec="seconds")
        process_pid = getattr(self.process, "pid", None)
        cpu_value = float(stats.get("cpu", stats.get("cpu_percent", 0.0)) or 0.0)
        ram_value = float(stats.get("rss_mb", stats.get("ram_mb", 0.0)) or 0.0)
        signature = self.diagnoser.signature(diagnosis["category"], message)
        self.diagnostic_history.add({
            "timestamp": occurred_at,
            "pid": process_pid,
            "category": diagnosis["category"],
            "reason": message,
            "signature": signature,
            "failure_type": "resource_warning",
            "severity": "WARNING",
            "source": "resource_monitor",
            "application": getattr(self, "application_name", "AutoRecover"),
            "exit_code": None,
            "cpu_percent": cpu_value,
            "ram_mb": ram_value,
            "probable_cause": diagnosis["probable_cause"],
            "recovery_action": "Continue observing; recover only if the configured limit remains exceeded for its sustain period."
        })
        self.emit(
            "RESOURCE WARNING",
            diagnosis["category"] + ": " + message,
            severity="WARNING",
            pid=process_pid,
            cpu_percent=cpu_value,
            ram_mb=ram_value,
            failure_timestamp=occurred_at
        )
        return {"category": diagnosis["category"], "timestamp": occurred_at, "pid": process_pid}

    def recover(self, reason):
        """Back off, reap the failed worker, and launch one bounded replacement."""
        with self._process_lock:
            # A replacement that exited before its first heartbeat is a failed
            # attempt within the same incident, not a new recovery incident.
            if self._recovery_pending_pid is not None:
                failed_pid = self._recovery_pending_pid
                self.emit(
                    "RECOVERY ATTEMPT FAILED",
                    f"Replacement PID {failed_pid} exited before its first valid heartbeat",
                    pid=failed_pid,
                    attempt=self.restart_count,
                    incident_id=self._active_incident_id,
                    reason=str(reason)
                )
                self._recovery_pending_pid = None
                self._recovery_started_at = None

            if not self.running:
                return False
            if self._recovery_in_progress:
                self.emit("INFO", "Recovery already in progress; duplicate request ignored")
                return False

            if self._active_incident_id is None:
                self._active_incident_id = uuid.uuid4().hex[:10].upper()
                self._incident_started_monotonic = time.monotonic()
                self._incident_started_at = datetime.now().astimezone().isoformat(
                    timespec="seconds"
                )

            incident_id = self._active_incident_id
            diagnosis = self.diagnoser.classify(reason, exit_code=self.last_exit_code)
            stats = dict(self.last_stats or {})
            occurred_at = datetime.now().astimezone().isoformat(timespec="seconds")
            signature = self.diagnoser.signature(diagnosis["category"], reason)
            history_records = self.diagnostic_history.add_or_update_incident({
                "timestamp": occurred_at,
                "incident_id": incident_id,
                "pid": getattr(self.process, "pid", None),
                "category": diagnosis["category"],
                "severity": "FAILURE",
                "reason": str(reason),
                "signature": signature,
                "application": getattr(self, "application_name", "AutoRecover"),
                "exit_code": self.last_exit_code,
                "cpu_percent": float(stats.get("cpu", 0.0)),
                "ram_mb": float(stats.get("rss_mb", 0.0)),
                "probable_cause": diagnosis["probable_cause"],
                "recovery_action": diagnosis["recovery_action"]
            })
            matching = [item for item in history_records if item.get("signature") == signature]
            occurrence_count = len(matching)
            self.emit(
                "FAILURE",
                diagnosis["category"] + ": " + str(reason),
                incident_id=incident_id,
                advice=diagnosis["advice"],
                probable_cause=diagnosis["probable_cause"],
                recovery_action=diagnosis["recovery_action"],
                occurrence_count=occurrence_count,
                recurring=occurrence_count > 1,
                exit_code=self.last_exit_code,
                cpu_percent=float(stats.get("cpu", 0.0)),
                ram_mb=float(stats.get("rss_mb", 0.0)),
                failure_timestamp=occurred_at
            )
            # Exit metadata belongs to this failure only.
            self.last_exit_code = None
            self._recovery_in_progress = True

            if not self.restart_limit.can_restart():
                self.emit(
                    "RECOVERY FAILED",
                    "Maximum restart attempts reached; automatic recovery exhausted",
                    incident_id=incident_id,
                    attempt=self.restart_count,
                    reason=str(reason),
                    failure_timestamp=self._incident_started_at
                )
                self.emit("ERROR", "Maximum restart attempts reached")
                self.running = False
                self._recovery_in_progress = False
                self._active_incident_id = None
                self._incident_started_monotonic = None
                self._incident_started_at = None
                self._terminate_current_process_locked("restart limit reached")
                return False

            delay = self.backoff.delay(self.restart_count)
            next_attempt = self.restart_count + 1
            self._pre_recovery_rss_mb = (
                float(stats.get("rss_mb")) if stats.get("rss_mb") is not None else None
            )
            try:
                self._pre_recovery_available_mb = psutil.virtual_memory().available / (1024 * 1024)
            except (psutil.Error, OSError):
                self._pre_recovery_available_mb = None

        self.emit(
            "RECOVERY",
            f"Restart scheduled in {delay:.1f} seconds",
            incident_id=incident_id,
            attempt=next_attempt
        )

        # Wait in short increments so Stop can cancel the pending restart.
        deadline = time.monotonic() + delay
        while time.monotonic() < deadline:
            with self._process_lock:
                if not self.running:
                    self._recovery_in_progress = False
                    self.emit(
                        "RECOVERY CANCELLED",
                        "Pending automatic recovery cancelled by user",
                        incident_id=incident_id,
                        attempt=next_attempt
                    )
                    self._active_incident_id = None
                    self._incident_started_monotonic = None
                    self._incident_started_at = None
                    return False
            time.sleep(min(0.05, max(0.0, deadline - time.monotonic())))

        with self._process_lock:
            if not self.running:
                self._recovery_in_progress = False
                self.emit(
                    "RECOVERY CANCELLED",
                    "Pending automatic recovery cancelled by user",
                    incident_id=incident_id,
                    attempt=next_attempt
                )
                self._active_incident_id = None
                self._incident_started_monotonic = None
                self._incident_started_at = None
                return False

            if not self.restart_limit.can_restart():
                self.emit(
                    "RECOVERY FAILED",
                    "Maximum restart attempts reached; automatic recovery exhausted",
                    incident_id=incident_id,
                    attempt=self.restart_count,
                    reason=str(reason),
                    failure_timestamp=self._incident_started_at
                )
                self.emit("ERROR", "Maximum restart attempts reached")
                self.running = False
                self._recovery_in_progress = False
                self._active_incident_id = None
                self._incident_started_monotonic = None
                self._incident_started_at = None
                self._terminate_current_process_locked("restart limit reached")
                return False

            # Reap a hung process before starting its replacement.
            self._terminate_current_process_locked("automatic recovery")
            self.restart_limit.record_restart()
            self.restart_count = self.restart_limit.attempts
            self._spawn_locked()
            self._recovery_pending_pid = self.process.pid
            self._recovery_started_at = time.monotonic()
            self.emit(
                "RECOVERY ATTEMPT STARTED",
                f"Restart attempt {self.restart_count} launched",
                pid=self.process.pid,
                attempt=self.restart_count,
                incident_id=incident_id,
                failure_timestamp=self._incident_started_at
            )
            self._recovery_in_progress = False
            return True

