# AutoRecover — Intelligent Process Monitoring, Resource Optimization, Failure Detection & Automatic Recovery System

VIDEO LINK: https://youtu.be/VdEqJvHIcis

AutoRecover is a user-space Operating Systems course project. It combines read-only monitoring of ordinary Windows processes with a supervised-process recovery engine, two checkpoint-aware real-world applications, and a bounded memory-pressure/resource-limit recovery demonstration.

## Main workspaces

1. **Live Monitor** — supervise one application launched by AutoRecover, view CPU/RAM/heartbeat data, and inspect recovery statistics. The application selector chooses Transaction Processing, File Processing or Memory Pressure Recovery.
2. **Diagnostics & Recovery** — incident history, rule-based failure diagnosis, recurring patterns, event export, optimization measurements, and configuration.
3. **Windows Processes** — enumerate real processes on the current computer, search by process name/PID, and observe CPU, physical/virtual memory, threads, user and status. On Windows, a best-effort GUI responsiveness probe uses `IsHungAppWindow`.
4. **Failure Laboratory** — launch the transaction, resumable file-processing or memory-pressure demonstration. The first two provide controlled crash and hang injection during real work; the third gradually allocates bounded memory and exercises the resource-limit warning/diagnosis/recovery path.

## Scenario 1 — Transaction Processing & Recovery

`transaction_app.py` is a local mock-payment application (demo credits only; it does not connect to a bank or payment network). It writes a durable transaction journal before processing. On recovery, pre-authorization stages are rolled back; payment-authorized or ready-to-commit stages are reconciled against a ledger keyed by unique transaction ID. Replaying a transaction cannot create a second ledger entry for the same ID, and a reused ID with a different amount is rejected.

**Demonstration:** Launch it from Failure Laboratory, click **Process transaction**, then use **Simulate application crash** or **Simulate application hang** while the transaction is in progress. AutoRecover detects the child-process failure and restarts the same application. The app reads its journal and reconciles the interrupted transaction. Inspect the journal table after restart.

## Scenario 2 — Resumable File Processing

`file_processing_app.py` processes a selected file in bounded 1 MiB chunks and computes a SHA-256 hash for each chunk. After each completed chunk, it atomically saves a checkpoint containing the source file identity, completed offset and chunk hashes. After a restart, it resumes from the last committed offset. If the source file size, modification time or sampled edge-content fingerprint changes, resume is refused. The fingerprint samples the beginning and end of the source; it is a bounded identity check, not a full-file cryptographic identity proof.

**Demonstration:** Launch it from Failure Laboratory, click **Create 32 MB demo file** (or choose a file you own), then click **Start / Resume processing**, then use **Simulate application crash** or **Simulate application hang** while processing. AutoRecover restarts the application, which automatically resumes an interrupted job from its last valid checkpoint. The output is a checkpointed SHA-256 manifest; this scenario is not a compression tool and does not alter the source file.

## Scenario 3 — Memory Pressure & Resource-Limit Recovery

`memory_pressure_app.py` is a controlled resource-pressure demonstration. It allocates memory gradually in 2 MiB chunks, touching each page so the memory appears in the process RSS measurement. The supervisor arms a **35 MB additional-RSS limit above the worker's startup baseline only after the user clicks Start controlled memory test**. The threshold crossing is recorded as a warning; only a sustained violation becomes a confirmed failure diagnosis and triggers the bounded restart/backoff policy. The app persists a test marker before allocating so the replacement starts in safe low-memory mode and does not repeat the pressure automatically. The demonstration is capped at 48 MiB of additional allocation and never attempts to exhaust system RAM. Click **Reset test for another run** inside the app before repeating it.

## Important safety and correctness boundaries

- The real Windows Process Explorer is deliberately read-only for arbitrary existing processes. AutoRecover does not automatically terminate or restart arbitrary Windows applications.
- Automatic restart is limited to child applications launched and owned by AutoRecover.
- The crash and hang buttons are controlled fault-injection features inside the transaction and file-processing demo applications. Use them only on those applications. The memory-pressure demo is separately bounded and targets only its own supervised child process.
- The transaction scenario uses mock credits and local JSON files. It is not a real payment service.
- The file scenario resumes only when the source file identity still matches its checkpoint.
- A process restart does not restore arbitrary unsaved application memory. Recovery is possible because these two applications explicitly implement journal/checkpoint protocols.
- A heartbeat hang is a cooperative liveness failure. The Windows GUI responsiveness probe for unrelated applications is best-effort and is not used to automatically kill them.

## Requirements

- Windows 10/11 recommended for full process enumeration and GUI responsiveness checks.
- Python 3.9 or newer.
- `psutil` from `requirements.txt`.
- Tkinter (included with standard Windows Python distributions).

## Install and run

```powershell
py -m venv .venv
.venv\\Scripts\\Activate.ps1
python -m pip install -r requirements.txt
python main.py
```

Alternatively, double-click `run_autorecover.bat` after installing dependencies.

## Real Windows process observation

1. Open **3. Windows Processes**.
2. Click **Refresh list**.
3. Search by application name or PID if needed.
4. Select a process and click **Monitor selected**.
5. Observe CPU, memory, thread count, status and available GUI responsiveness information.
6. Click **Stop observation** when finished. This does not close the selected application.

## Test suite

```powershell
python -m unittest discover -s tests -v
```

The tests cover recovery policy, heartbeat detection, diagnosis persistence, Windows process catalog behavior, transaction stage-aware reconciliation and idempotency, file checkpoint advancement and sampled source fingerprint validation, relative memory thresholds, and recovery telemetry. Run the suite locally before submission.

## Performance evaluation

Record actual results on the target Windows laptop. Recommended measurements:

- Process enumeration duration and process count.
- Selected-process sampling duration.
- AutoRecover supervisor CPU and RAM overhead.
- Crash detection latency and restart confirmation time.
- Hang detection latency and restart confirmation time.
- Transaction reconciliation time and duplicate-commit count (target: zero duplicates).
- File processing throughput, checkpoint overhead and resume offset.
- False-positive GUI hang observations.

Run each test several times and report mean and standard deviation. Do not claim a performance improvement unless measured data supports it. Optional microbenchmarks: `python tools/benchmark_monitoring_overhead.py --duration 30` and `python tools/benchmark_checkpoint_intervals.py --duration 10`; both export CSV files under `data/`.

## Project structure

- `autorecover/core/` — configuration and supervised-process lifecycle.
- `autorecover/monitoring/` — child-worker statistics and real process catalog.
- `autorecover/detection/` — heartbeat hang detection.
- `autorecover/recovery/` — bounded restart/backoff policies.
- `autorecover/checkpoint/` — cooperative checkpoint support.
- `autorecover/scenarios/` — atomic state helpers and scenario recovery logic.
- `autorecover/resources/` — resource analysis and adaptive polling.
- `autorecover/diagnosis/` — rule-based failure diagnosis.
- `autorecover/logging/` — persistent event and incident history.
- `autorecover/ui/` — Tkinter desktop application.
- `transaction_app.py` — transaction journal demonstration.
- `file_processing_app.py` — resumable chunk-processing demonstration.
- `memory_pressure_app.py` — bounded 35 MB additional-RSS-above-baseline resource-limit demonstration.
- `tests/` — automated unit and integration tests.



## Windows application recovery (confirmation-based)

The **3. Windows Processes** workspace supports explicitly authorized restart configurations for user-selected executables. Select a process, click **Monitor selected**, then **Register for recovery…**. AutoRecover stores the executable, optional arguments and working directory. Manual restart and detected crash/hang recovery always require user confirmation. See `docs/WINDOWS_APPLICATION_RECOVERY.md` for limitations and the full workflow. Windows installation-directory executables are blocked, and PID plus creation-time checks are performed before terminating a selected process.
