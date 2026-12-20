"""Safe, bounded memory-pressure demonstration state and policy constants."""

MEMORY_LIMIT_MB = 35.0  # additional RSS above the worker baseline
ALLOCATION_CHUNK_MB = 2
MAX_EXTRA_ALLOCATION_MB = 48


def initial_state():
    return {
        "version": 1,
        "pressure_test_started": False,
        "pressure_test_recovered": False,
        "status": "READY",
        "last_allocated_mb": 0,
    }


def mark_pressure_started(state):
    """Persist intent before allocating so a replacement knows not to repeat it."""
    updated = dict(state or initial_state())
    updated.update({
        "pressure_test_started": True,
        "pressure_test_recovered": False,
        "status": "PRESSURE_TEST_ACTIVE",
        "last_allocated_mb": 0,
    })
    return updated


def mark_pressure_recovered(state):
    updated = dict(state or initial_state())
    updated.update({
        "pressure_test_started": True,
        "pressure_test_recovered": True,
        "status": "RECOVERED",
    })
    return updated


def reset_state():
    return initial_state()
