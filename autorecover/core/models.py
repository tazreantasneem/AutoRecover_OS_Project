from dataclasses import dataclass
from typing import Optional

@dataclass
class ProcessStats:
    pid: int
    name: str
    cpu_percent: float
    rss_mb: float
    status: str
    elapsed_seconds: float

@dataclass
class FailureEvent:
    category: str
    reason: str
    timestamp: float
    cpu_percent: float = 0.0
    rss_mb: float = 0.0
