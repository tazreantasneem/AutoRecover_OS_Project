from collections import deque
import time


class FailureDetector:
    """
    Detects resource-limit failures and uses three-stage heartbeat monitoring.

    Stage 1: TEMPORARY_DELAY
    Stage 2: SUSPECTED_HANG
    Stage 3: CONFIRMED_HANG (returns a failure to the supervisor)
    """

    STAGE_NORMAL = "NORMAL"
    STAGE_DELAY = "TEMPORARY_DELAY"
    STAGE_SUSPECTED = "SUSPECTED_HANG"
    STAGE_CONFIRMED = "CONFIRMED_HANG"

    def __init__(self, config):
        self.config = config
        self.cpu = deque(maxlen=max(1, int(config.moving_average_window)))
        self.ram = deque(maxlen=max(1, int(config.moving_average_window)))
        self.heartbeat_value = None
        self.heartbeat_changed = 0.0
        self.hang_stage = self.STAGE_NORMAL
        self.stage_changed = False
        self.stage_message = ""
        self.reset()

    def reset(self):
        self.cpu.clear()
        self.ram.clear()
        self.heartbeat_value = None
        self.heartbeat_changed = time.monotonic()
        self.hang_stage = self.STAGE_NORMAL
        self.stage_changed = True
        self.stage_message = "Heartbeat monitor initialized; waiting for first signal."

    def _set_stage(self, stage, message):
        changed = stage != self.hang_stage
        self.hang_stage = stage
        self.stage_changed = changed
        self.stage_message = message if changed else ""
        return changed

    def check(self, stats, heartbeat=None):
        now = time.monotonic()
        self.stage_changed = False
        self.stage_message = ""

        if stats:
            self.cpu.append(float(stats.get("cpu", 0)))
            self.ram.append(float(stats.get("rss_mb", 0)))

        # Only evaluate heartbeat age after receiving a valid heartbeat record.
        if heartbeat is not None:
            beat = heartbeat.get("beat")
            value = (heartbeat.get("pid"), beat)
            if beat is not None and value != self.heartbeat_value:
                self.heartbeat_value = value
                self.heartbeat_changed = now
                self._set_stage(
                    self.STAGE_NORMAL,
                    "Heartbeat resumed; application is responding normally."
                )

            age = now - self.heartbeat_changed
            delay_after = float(
                getattr(self.config, "heartbeat_delay_after", 2.0)
            )
            suspect_after = float(
                getattr(self.config, "heartbeat_suspect_after", 3.5)
            )
            confirmed_after = float(self.config.heartbeat_timeout)

            # Clamp thresholds into a valid ascending order.
            delay_after = max(0.1, delay_after)
            suspect_after = max(delay_after, suspect_after)
            confirmed_after = max(suspect_after, confirmed_after)

            if age >= confirmed_after:
                self._set_stage(
                    self.STAGE_CONFIRMED,
                    f"Heartbeat missing for {age:.1f}s; hang confirmed."
                )
                return f"heartbeat timeout: confirmed hang after {age:.1f}s without heartbeat"

            if age >= suspect_after:
                self._set_stage(
                    self.STAGE_SUSPECTED,
                    f"No heartbeat for {age:.1f}s; application suspected to be hung."
                )
            elif age >= delay_after:
                self._set_stage(
                    self.STAGE_DELAY,
                    f"Heartbeat delayed for {age:.1f}s; waiting before declaring a hang."
                )
            else:
                self._set_stage(self.STAGE_NORMAL, "Heartbeat is within normal timing.")

        else:
            # A missing/temporarily unreadable JSON file is not itself a
            # heartbeat update. Retain the last known stage and wait for a
            # readable heartbeat or the process-exit check in the supervisor.
            pass

        # Resource limits are advisory/diagnostic events, not process-liveness
        # failures. ResourceAnalyzer in the dashboard records configured CPU
        # and memory limit violations in diagnostic history. Do not return
        # them as failures here: the UI routes returned failures to recover(),
        # which would otherwise terminate and restart a healthy but busy worker.
        # This detector is reserved for confirmed heartbeat hangs; process
        # crashes are detected separately with Popen.poll() by ProcessSupervisor.

        return None
