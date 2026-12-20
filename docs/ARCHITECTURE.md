# Architecture

- `core/`: configuration, data models and supervisor orchestration.
- `monitoring/`: process statistics and heartbeat reading.
- `detection/`: heartbeat and resource threshold detection.
- `diagnosis/`: rule-based failure classification.
- `recovery/`: restart policy and recovery-attempt management.
- `checkpoint/`: cooperative application-state persistence.
- `resources/`: moving-average resource analysis.
- `logging/`: persistent JSON Lines event log.
- `ui/`: Tkinter desktop dashboard.
- `tests/`: unit tests for independent algorithms.

The supervisor owns a child process. The child can cooperate by periodically writing a heartbeat and checkpoint. The supervisor polls process state and resource statistics, classifies failures, and applies a bounded restart policy.
