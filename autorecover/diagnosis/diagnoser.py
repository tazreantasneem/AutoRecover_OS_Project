import re


class FailureDiagnoser:
    """Rule-based failure classification with causes and recovery guidance."""

    RULES = (
        (
            ("heartbeat", "hang", "not responding", "no heartbeat"),
            "APPLICATION HANG",
            "The worker stopped sending heartbeat updates; it may be blocked or deadlocked.",
            "Terminate the unresponsive worker, restart it, and inspect blocking I/O, locks, or deadlocks."
        ),
        (
            ("memory threshold", "memory limit", "possible memory leak", "memory"),
            "RESOURCE-LIMIT VIOLATION: MEMORY",
            "Memory usage reached its configured limit or showed sustained growth.",
            "Inspect memory growth, reduce retained data, and increase the limit only if the workload requires it."
        ),
        (
            ("cpu threshold", "cpu limit", "cpu spike", "cpu"),
            "RESOURCE-LIMIT VIOLATION: CPU",
            "CPU usage exceeded the configured threshold or showed a sustained spike.",
            "Inspect CPU-intensive loops, reduce workload, or consider Below Normal priority for background work."
        ),
        (
            ("exited", "exit code", "terminated", "crash"),
            "APPLICATION CRASH",
            "The worker process terminated unexpectedly.",
            "Review the exit code and application log, then restart from the latest valid checkpoint."
        ),
    )

    def classify(self, reason, exit_code=None):
        """Accept both legacy classify(reason) and newer classify(reason, exit_code=...)."""
        lowered = str(reason).lower()

        if exit_code is not None or any(
            token in lowered
            for token in ("exited", "exit code", "terminated", "crash")
        ):
            category = "APPLICATION CRASH"
            cause = "The worker process terminated unexpectedly."
            action = (
                "Review the exit code and application log, then restart "
                "from the latest valid checkpoint."
            )
        else:
            matched = None
            for tokens, rule_category, rule_cause, rule_action in self.RULES:
                if any(token in lowered for token in tokens):
                    matched = (rule_category, rule_cause, rule_action)
                    break

            if matched:
                category, cause, action = matched
            else:
                category = "UNKNOWN FAILURE"
                cause = "The failure did not match a known diagnostic rule."
                action = (
                    "Inspect the application log and recent CPU, memory, "
                    "and heartbeat history."
                )

        return {
            "category": category,
            "probable_cause": cause,
            "advice": action,
            "recovery_action": action,
        }

    @staticmethod
    def signature(category, reason):
        """Normalize numeric values so similar failures can be grouped."""
        normalized = re.sub(r"\b\d+(?:\.\d+)?\b", "#", str(reason).lower())
        normalized = re.sub(r"\s+", " ", normalized).strip()
        return f"{category}|{normalized}"
