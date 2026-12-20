import json
from dataclasses import dataclass, asdict
from pathlib import Path


@dataclass
class AppConfig:
    poll_interval: float = 1.0
    heartbeat_timeout: float = 5.0
    heartbeat_delay_after: float = 2.0
    heartbeat_suspect_after: float = 3.5
    max_restarts: int = 3
    initial_backoff: float = 1.0
    max_backoff: float = 8.0
    memory_limit_mb: float = 0.0
    cpu_limit_percent: float = 0.0
    moving_average_window: int = 5

    # Sustained hard resource-limit violations can trigger bounded auto-recovery.
    resource_recovery_enabled: bool = False
    resource_recovery_sustain_seconds: float = 3.0

    # Adaptive monitoring / resource optimization
    adaptive_enabled: bool = True
    min_poll_interval: float = 0.5
    max_poll_interval: float = 2.0
    high_activity_cpu: float = 20.0
    low_activity_cpu: float = 5.0
    cpu_priority_threshold: float = 70.0

    # Feature 5: resource anomaly detection
    memory_growth_threshold_mb: float = 12.0
    cpu_spike_threshold_percent: float = 80.0

    # Feature 6: checkpoint management
    checkpoint_interval_seconds: float = 2.0
    checkpoint_retention: int = 5

    @classmethod
    def load(cls, path="config.json"):
        p = Path(path)
        if not p.exists():
            cfg = cls()
            cfg.save(path)
            return cfg
        raw = json.loads(p.read_text(encoding="utf-8"))
        allowed = cls.__dataclass_fields__.keys()
        values = {key: value for key, value in raw.items() if key in allowed}
        return cls(**values)

    def save(self, path="config.json"):
        Path(path).write_text(
            json.dumps(asdict(self), indent=2),
            encoding="utf-8"
        )
