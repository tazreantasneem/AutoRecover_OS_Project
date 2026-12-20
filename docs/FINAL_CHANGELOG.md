# Final revision change log

This revision retains the existing AutoRecover name, four-tab interface, Windows read-only process explorer, and three Failure Laboratory scenarios.

## Correctness and recovery
- Transaction recovery is stage-aware. Pre-authorization transactions are rolled back; payment-authorized/ready-to-commit transactions are committed idempotently.
- Committing before authorization is rejected. Reusing a transaction ID with a different amount is rejected.
- Diagnostic records are upserted by incident ID, so repeated restart attempts for one incident do not inflate the failure count.
- Resource threshold warnings are stored separately from confirmed failures. A warning is not counted as a failure until sustained recovery is triggered.
- Recovery success events include previous process RSS, replacement process RSS, estimated process RSS difference, and system available-RAM readings when available.

## Resource optimization and Windows safety
- Memory Lab uses a 35 MiB additional-RSS threshold above the supervised worker's initial RSS baseline. The demonstration remains capped at 48 MiB of extra allocation.
- Supervisor CPU-time deltas during monitor cycles are recorded separately from the estimated wall-time monitoring-cycle share.
- Event log writes are synchronized across application threads.
- Windows process observation checks process creation time as well as PID to reduce PID-reuse ambiguity.

## Data integrity
- File-processing checkpoints store file size, modification time and a sampled SHA-256 fingerprint of the beginning and end of the source file.
- File read and checkpoint-write errors pause the job and show a user-facing message instead of leaving an unhandled callback exception.
- Transaction journal recovery errors are surfaced as a manual-review state rather than silently committing.

## Documentation and tests
- Added a faculty-facing technical audit and Windows acceptance checklist.
- Added an experimental-results CSV template.
- Added a psutil monitoring-overhead microbenchmark.
- Updated the checkpoint interval benchmark so it runs directly from the project root or tools folder.
- Converted the memory-pressure checks to unittest-compatible tests so the standard unittest command executes the complete suite.

## Windows application recovery integration
- Added an explicit launch-configuration allowlist at `data/windows_launch_configs.json`.
- Added user-authorized registration of selected executable paths, optional arguments, and working directories.
- Added manual restart with a confirmation dialog.
- Added confirmation-based relaunch prompts after a monitored process exits unexpectedly (normal exit code 0 is not offered as a crash recovery).
- Added best-effort GUI hang detection followed by a user confirmation before terminating and relaunching the exact selected process.
- Added PID plus process-creation-time identity checks before termination to reduce PID-reuse risk.
- Added restart support only for registered/authorized executables; shell execution is disabled.
- Blocked registration/recovery of executables located inside the Windows installation directory.
- Added tests for launch-config persistence, authorization, missing executable rejection, identity checks, protected Windows paths, and revocation.
- Recovery remains confirmation-based as requested; there is no unattended restart of arbitrary Windows processes.
\n\n### Windows crash-test launch argument fix\n- Registration now captures the selected process executable, full argument vector, and working directory.\n- Script-host processes such as `python.exe crash_test.py` are relaunched with the script path preserved instead of starting an idle Python interpreter.\n- Arguments remain a list and are passed with `shell=False`.\n