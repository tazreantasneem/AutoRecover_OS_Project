import argparse
import csv
import statistics
import tempfile
import time
from pathlib import Path
import sys

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from autorecover.checkpoint.checkpoint_manager import CheckpointManager


def benchmark_interval(interval, duration, payload_size):
    with tempfile.TemporaryDirectory() as temp:
        manager = CheckpointManager(Path(temp) / "checkpoint.json", retention=1000)
        payload = {"counter": 0, "data": "x" * payload_size, "sample": list(range(100))}
        start = time.perf_counter()
        next_save = start
        latencies = []
        saves = 0
        while time.perf_counter() - start < duration:
            now = time.perf_counter()
            if now >= next_save:
                payload["counter"] += 1
                before = time.perf_counter()
                manager.save(payload)
                latencies.append(time.perf_counter() - before)
                saves += 1
                next_save = now + interval
            time.sleep(0.005)
        elapsed = time.perf_counter() - start
        bytes_written = sum(p.stat().st_size for p in Path(temp).rglob("*.json") if p.is_file())
        return {
            "interval_seconds": interval,
            "duration_seconds": round(elapsed, 2),
            "checkpoints_saved": saves,
            "average_save_ms": round(statistics.mean(latencies) * 1000, 3) if latencies else 0,
            "total_checkpoint_bytes": bytes_written,
            "estimated_write_overhead_percent": round(100 * sum(latencies) / elapsed, 3) if elapsed else 0
        }


def main():
    parser = argparse.ArgumentParser(description="Compare checkpoint intervals.")
    parser.add_argument("--duration", type=float, default=5.0)
    parser.add_argument("--payload-bytes", type=int, default=2048)
    parser.add_argument("--output", default="data/checkpoint_interval_benchmark.csv")
    args = parser.parse_args()
    results = [benchmark_interval(value, max(1.0, args.duration), args.payload_bytes)
               for value in [1.0, 2.0, 5.0, 10.0]]
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(results[0]))
        writer.writeheader()
        writer.writerows(results)
    print("Checkpoint interval comparison")
    for row in results:
        print(f"{row['interval_seconds']:>4.0f}s | {row['checkpoints_saved']:>3} saves | "
              f"{row['average_save_ms']:>8.3f} ms avg | {row['total_checkpoint_bytes']:>8} bytes | "
              f"{row['estimated_write_overhead_percent']:>6.3f}% estimated write overhead")
    print(f"CSV report saved to: {output}")


if __name__ == "__main__":
    main()
