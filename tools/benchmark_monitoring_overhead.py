"""Microbenchmark the cost of repeated psutil process sampling.

This isolates sampling overhead. For faculty results, also record the live
AutoRecover UI telemetry because a microbenchmark is not a full app benchmark.
"""
import argparse
import csv
import os
import statistics
import time
from pathlib import Path
import sys

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import psutil


def run_case(duration, interval, sample_metrics):
    supervisor = psutil.Process(os.getpid())
    target = psutil.Process(os.getpid())
    cpu_start = supervisor.cpu_times()
    wall_start = time.perf_counter()
    cycle_ms = []
    samples = 0
    deadline = wall_start + duration
    while time.perf_counter() < deadline:
        cycle_start = time.perf_counter()
        if sample_metrics:
            try:
                target.cpu_percent(interval=None)
                target.memory_info()
                target.status()
            except psutil.Error:
                pass
        cycle_ms.append((time.perf_counter() - cycle_start) * 1000.0)
        samples += 1
        remaining = deadline - time.perf_counter()
        if remaining > 0:
            time.sleep(min(interval, remaining))
    elapsed = max(1e-9, time.perf_counter() - wall_start)
    cpu_end = supervisor.cpu_times()
    cpu_seconds = (cpu_end.user + cpu_end.system) - (cpu_start.user + cpu_start.system)
    return {
        "mode": "sampling_enabled" if sample_metrics else "idle_baseline",
        "duration_seconds": round(elapsed, 3),
        "interval_seconds": interval,
        "samples": samples,
        "supervisor_cpu_seconds": round(cpu_seconds, 6),
        "supervisor_cpu_percent_of_one_core": round(cpu_seconds / elapsed * 100.0, 4),
        "average_cycle_ms": round(statistics.mean(cycle_ms), 4) if cycle_ms else 0.0,
        "p95_cycle_ms": round(sorted(cycle_ms)[int(0.95 * (len(cycle_ms) - 1))], 4) if cycle_ms else 0.0,
        "supervisor_rss_mb_after": round(supervisor.memory_info().rss / (1024 * 1024), 3),
    }


def main():
    parser = argparse.ArgumentParser(description="Measure psutil sampling overhead on this machine.")
    parser.add_argument("--duration", type=float, default=30.0)
    parser.add_argument("--interval", type=float, default=1.0)
    parser.add_argument("--output", default="data/monitoring_overhead_benchmark.csv")
    args = parser.parse_args()
    if args.duration <= 0 or args.interval <= 0:
        parser.error("--duration and --interval must be positive")
    results = [run_case(args.duration, args.interval, False),
               run_case(args.duration, args.interval, True)]
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(results[0]))
        writer.writeheader()
        writer.writerows(results)
    print("Process sampling overhead microbenchmark (same machine/workload)")
    for row in results:
        print(f"{row['mode']}: CPU {row['supervisor_cpu_percent_of_one_core']:.4f}% of one core, "
              f"mean cycle {row['average_cycle_ms']:.4f} ms, "
              f"p95 {row['p95_cycle_ms']:.4f} ms, RSS {row['supervisor_rss_mb_after']:.2f} MB")
    print(f"CSV saved to {output}")
    print("Note: this is a microbenchmark of psutil sampling, not a substitute for end-to-end AutoRecover measurements.")


if __name__ == "__main__":
    main()
