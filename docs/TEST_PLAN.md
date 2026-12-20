# AutoRecover Windows Acceptance Test Plan

Run unit tests first: `python -m unittest discover -s tests -v`. Then follow the complete acceptance checklist in `docs/FINAL_AUDIT_AND_SUBMISSION.md`.

## Required scenario checks

1. **Normal operation:** launch a healthy child, confirm heartbeat/PID/CPU/RSS updates, then stop it normally. It must not be classified as a crash.
2. **Transaction recovery:** crash before payment authorization and verify rollback; crash after authorization and verify exactly-once commit. Repeat/reopen to verify no duplicate ledger row.
3. **File recovery:** process the 32 MB sample, inject a crash after a checkpoint, and verify resume from the committed offset. Change the source and verify resume is refused.
4. **Memory recovery:** let the worker establish its baseline, start the controlled load, verify the +35 MiB RSS warning, sustain it beyond the configured duration, and verify bounded restart and safe-mode replacement. Confirm additional allocation remains capped at 48 MiB.
5. **Diagnosis:** confirm warnings are counted separately from confirmed failures and that each incident is recorded once in the confirmed-failure count.
6. **Windows Process Explorer:** observe Notepad/Calculator, compare basic metrics with Task Manager, stop observation and verify the applications remain open.

## Optimization experiments

- Compare adaptive polling enabled vs fixed polling under the same workload.
- Measure supervisor process CPU-time delta, monitor-cycle duration, supervisor RSS, and monitored-child RSS.
- Compare memory before termination, replacement RSS, and system available RAM before/after. Keep these three measurements distinct.
- Measure checkpoint write latency and file-processing throughput at multiple checkpoint intervals.
- Run each performance configuration at least five times where practical; report mean, standard deviation and environment details.

Do not claim an optimization percentage unless the baseline and optimized runs use the same machine, workload, polling configuration and measurement method. Use `docs/EXPERIMENTAL_RESULTS_TEMPLATE.csv` to record observations.
