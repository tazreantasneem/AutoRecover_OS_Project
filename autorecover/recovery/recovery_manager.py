class RecoveryManager:
    """Policy wrapper for bounded recovery attempts."""
    def __init__(self, max_attempts, backoff):
        self.max_attempts = max_attempts
        self.backoff = backoff
        self.attempts = 0

    def can_restart(self):
        return self.attempts < self.max_attempts

    def next_delay(self):
        if not self.can_restart():
            return None
        delay = self.backoff.delay(self.attempts)
        self.attempts += 1
        return delay

    def reset(self):
        self.attempts = 0
