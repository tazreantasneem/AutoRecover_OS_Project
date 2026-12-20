from collections import deque
import time


class ResourceAnalyzer:
    """Detects sustained memory growth, CPU spikes and configured limits."""

    def __init__(
        self,
        window=5,
        cpu_priority_threshold=70.0,
        memory_limit_mb=0.0,
        cpu_limit_percent=0.0,
        memory_growth_threshold_mb=12.0,
        cpu_spike_threshold_percent=80.0,
        resource_recovery_enabled=True,
        resource_recovery_sustain_seconds=3.0,
        memory_limit_is_delta=False
    ):
        size = max(3, int(window))
        self.cpu = deque(maxlen=size)
        self.ram = deque(maxlen=size)
        self.cpu_priority_threshold = float(cpu_priority_threshold)
        self.memory_limit_mb = float(memory_limit_mb)
        self.memory_limit_is_delta = bool(memory_limit_is_delta)
        self.memory_baseline_mb = None
        self.cpu_limit_percent = float(cpu_limit_percent)
        self.memory_growth_threshold_mb = float(memory_growth_threshold_mb)
        self.cpu_spike_threshold_percent = float(cpu_spike_threshold_percent)
        self.resource_recovery_enabled = bool(resource_recovery_enabled)
        self.resource_recovery_sustain_seconds = max(0.1, float(resource_recovery_sustain_seconds))
        self._cpu_limit_since = None
        self._memory_limit_since = None
        self._cpu_timed_samples = deque()
        self._last_recovery_eligible = False

    def add(self, cpu, ram, recovery_eligible=True):
        cpu_value = max(0.0, float(cpu))
        self.cpu.append(cpu_value)
        ram_value = max(0.0, float(ram))
        self.ram.append(ram_value)
        if self.memory_baseline_mb is None:
            self.memory_baseline_mb = ram_value
        now = time.monotonic()
        self._cpu_timed_samples.append((now, cpu_value))
        self._update_sustain_timers(now, recovery_eligible)

    def _cpu_sustain_average(self, now):
        cutoff = now - self.resource_recovery_sustain_seconds
        while self._cpu_timed_samples and self._cpu_timed_samples[0][0] < cutoff:
            self._cpu_timed_samples.popleft()
        values = [value for _timestamp, value in self._cpu_timed_samples]
        return sum(values) / len(values) if values else 0.0

    def _update_sustain_timers(self, now, recovery_eligible=True):
        self._last_recovery_eligible = bool(recovery_eligible)
        if not recovery_eligible:
            self.reset_sustain_timers()
            return

        cpu_window_average = self._cpu_sustain_average(now)
        cpu_over = (
            self.cpu_limit_percent > 0
            and cpu_window_average >= self.cpu_limit_percent
        )
        memory_value = self.ram[-1] if self.ram else 0.0
        memory_measure = (
            max(0.0, memory_value - (self.memory_baseline_mb or 0.0))
            if self.memory_limit_is_delta else memory_value
        )
        memory_over = (
            self.memory_limit_mb > 0
            and self.ram
            and memory_measure >= self.memory_limit_mb
        )
        self._cpu_limit_since = (self._cpu_limit_since or now) if cpu_over else None
        self._memory_limit_since = (self._memory_limit_since or now) if memory_over else None

    def reset_sustain_timers(self):
        self._cpu_limit_since = None
        self._memory_limit_since = None
        self._cpu_timed_samples = deque()

    @property
    def average_cpu(self):
        return sum(self.cpu) / len(self.cpu) if self.cpu else 0.0

    @property
    def average_ram(self):
        return sum(self.ram) / len(self.ram) if self.ram else 0.0

    @property
    def memory_growth_mb(self):
        if len(self.ram) < 3:
            return 0.0
        return max(0.0, self.ram[-1] - self.ram[0])

    @property
    def memory_is_growing(self):
        if len(self.ram) < 3:
            return False
        values = list(self.ram)
        increases = sum(1 for left, right in zip(values, values[1:]) if right > left)
        # Require a mostly upward trend and meaningful total growth.
        return (
            increases >= len(values) - 2
            and self.memory_growth_mb >= self.memory_growth_threshold_mb
        )

    @property
    def cpu_spike(self):
        return bool(self.cpu and self.cpu[-1] >= self.cpu_spike_threshold_percent)

    def priority_recommendation(self):
        if len(self.cpu) < 3:
            return "Collecting CPU samples"
        if self.average_cpu >= self.cpu_priority_threshold:
            return "High CPU use: consider Below Normal priority for background work"
        return "Normal priority is appropriate"

    def report(self):
        anomalies = []
        current_ram = self.ram[-1] if self.ram else 0.0
        memory_delta = max(0.0, current_ram - (self.memory_baseline_mb or 0.0))
        memory_limit_measure = memory_delta if self.memory_limit_is_delta else current_ram
        current_cpu = self.cpu[-1] if self.cpu else 0.0
        average_cpu = self.average_cpu
        now = time.monotonic()
        self._update_sustain_timers(
            now, recovery_eligible=self._last_recovery_eligible
        )
        cpu_sustain_average = self._cpu_sustain_average(now)

        if self.memory_limit_mb > 0 and memory_limit_measure >= self.memory_limit_mb:
            if self.memory_limit_is_delta:
                anomalies.append(
                    f"MEMORY LIMIT: additional RSS {memory_delta:.1f} MB reached configured "
                    f"limit of {self.memory_limit_mb:.1f} MB above baseline "
                    f"{(self.memory_baseline_mb or 0.0):.1f} MB (current RSS {current_ram:.1f} MB)"
                )
            else:
                anomalies.append(
                    f"MEMORY LIMIT: {current_ram:.1f} MB reached configured limit "
                    f"of {self.memory_limit_mb:.1f} MB"
                )

        if self.memory_is_growing:
            anomalies.append(
                f"POSSIBLE MEMORY LEAK: RAM increased by "
                f"{self.memory_growth_mb:.1f} MB across recent samples"
            )

        if self.cpu_spike:
            anomalies.append(
                f"CPU SPIKE: instantaneous process CPU is "
                f"{current_cpu:.1f}% (threshold {self.cpu_spike_threshold_percent:.1f}%)"
            )

        if self.cpu_limit_percent > 0 and cpu_sustain_average >= self.cpu_limit_percent:
            anomalies.append(
                f"CPU LIMIT: recent {self.resource_recovery_sustain_seconds:.1f}s "
                f"CPU average is {cpu_sustain_average:.1f}% "
                f"(latest sample {current_cpu:.1f}%), configured limit "
                f"{self.cpu_limit_percent:.1f}%"
            )

        critical_recovery_reason = None
        if self.resource_recovery_enabled:
            sustain = self.resource_recovery_sustain_seconds
            if (self._memory_limit_since is not None and
                    now - self._memory_limit_since >= sustain):
                if self.memory_limit_is_delta:
                    critical_recovery_reason = (
                        f"MEMORY LIMIT sustained: additional RSS {memory_delta:.1f} MB exceeded "
                        f"the configured {self.memory_limit_mb:.1f} MB limit above baseline "
                        f"{(self.memory_baseline_mb or 0.0):.1f} MB (current RSS {current_ram:.1f} MB) "
                        f"for {now - self._memory_limit_since:.1f} seconds"
                    )
                else:
                    critical_recovery_reason = (
                        f"MEMORY LIMIT sustained: RSS {current_ram:.1f} MB exceeded "
                        f"the configured {self.memory_limit_mb:.1f} MB limit for "
                        f"{now - self._memory_limit_since:.1f} seconds"
                    )
            elif (self._cpu_limit_since is not None and
                    now - self._cpu_limit_since >= sustain):
                critical_recovery_reason = (
                    f"CPU LIMIT sustained: recent-window average CPU "
                    f"{cpu_sustain_average:.1f}% exceeded the configured "
                    f"{self.cpu_limit_percent:.1f}% limit for "
                    f"{now - self._cpu_limit_since:.1f} seconds"
                )

        return {
            "average_cpu": average_cpu,
            "average_ram_mb": self.average_ram,
            "current_cpu": current_cpu,
            "sustained_window_cpu_average": cpu_sustain_average,
            "current_ram_mb": current_ram,
            "memory_baseline_mb": self.memory_baseline_mb,
            "memory_delta_from_baseline_mb": memory_delta,
            "memory_limit_measure_mb": memory_limit_measure,
            "memory_growth_mb": self.memory_growth_mb,
            "memory_is_growing": self.memory_is_growing,
            "cpu_spike": self.cpu_spike,
            "anomalies": anomalies,
            "critical_recovery_reason": critical_recovery_reason,
            "priority_recommendation": self.priority_recommendation()
        }
