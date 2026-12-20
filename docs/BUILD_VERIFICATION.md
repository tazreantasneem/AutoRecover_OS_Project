# Build verification record

## Checks completed in the available non-Windows environment

- `python -m unittest discover -s tests -v` — 54 tests passed.
- `python -m pytest -q` — 54 tests passed.
- `python -m compileall -q .` — passed.
- Import smoke test for `autorecover.ui.app` and `autorecover.core.supervisor` — passed.
- `tools/benchmark_monitoring_overhead.py --help` and a short execution — passed.
- `tools/benchmark_checkpoint_intervals.py --help` and a short execution — passed.
- ZIP integrity — checked when the final archive was created.

## Not claimed as completed

The desktop GUI and Windows-specific behavior were not executed in a real Windows session in this build environment. Before faculty submission, run the full Windows acceptance checklist in `FINAL_AUDIT_AND_SUBMISSION.md`, including actual process launches, crash/hang injection, memory-pressure recovery, GUI responsiveness checks, and measurements on the target laptop.

The short benchmark executions in the build environment are smoke tests only. Do not use their numbers as faculty results. Run the benchmarks on the target Windows laptop and record those results in `EXPERIMENTAL_RESULTS_TEMPLATE.csv`.
