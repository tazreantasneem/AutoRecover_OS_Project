class ExponentialBackoff:
    """Exponential delay: initial, 2x, 4x ... capped at maximum."""

    def __init__(self, initial=1.0, maximum=8.0):
        self.initial = max(0.1, float(initial))
        self.maximum = max(self.initial, float(maximum))

    def delay(self, attempt):
        attempt = max(0, int(attempt))
        return min(self.maximum, self.initial * (2 ** attempt))


class RestartLimit:
    """Bounds automatic restarts for one monitoring session."""

    def __init__(self, maximum_attempts):
        self.maximum_attempts = max(0, int(maximum_attempts))
        self.attempts = 0

    def can_restart(self):
        return self.attempts < self.maximum_attempts

    def record_restart(self):
        if not self.can_restart():
            return False
        self.attempts += 1
        return True

    def reset(self):
        self.attempts = 0
