class AdaptiveMonitor:
    """
    Selects the next polling interval from recent CPU activity.

    High activity -> poll more frequently.
    Low activity -> poll less frequently to reduce monitoring overhead.
    Medium activity -> use the configured baseline interval.
    """

    def __init__(
        self,
        enabled=True,
        baseline=1.0,
        minimum=0.5,
        maximum=2.0,
        high_cpu=20.0,
        low_cpu=5.0
    ):
        self.enabled = enabled
        self.baseline = baseline
        self.minimum = minimum
        self.maximum = maximum
        self.high_cpu = high_cpu
        self.low_cpu = low_cpu
        self.current_interval = baseline
        self.last_reason = "Baseline interval"

    def update(self, average_cpu):
        if not self.enabled:
            self.current_interval = self.baseline
            self.last_reason = "Adaptive monitoring disabled"
            return self.current_interval

        if average_cpu >= self.high_cpu:
            self.current_interval = self.minimum
            self.last_reason = "High CPU activity: monitoring more frequently"
        elif average_cpu <= self.low_cpu:
            self.current_interval = self.maximum
            self.last_reason = "Low CPU activity: reducing monitoring frequency"
        else:
            self.current_interval = self.baseline
            self.last_reason = "Moderate CPU activity: using baseline frequency"

        return self.current_interval

    def reset(self):
        self.current_interval = self.baseline
        self.last_reason = "Baseline interval"
