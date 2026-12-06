"""Benchmark runner for Gloo point-to-point collective implementations."""

from __future__ import annotations

import csv
import json
import os
import platform
import time
from datetime import datetime, timezone
from pathlib import Path

import torch
import torch.distributed as dist

from src.allgather_recursive import allgather_recursive
from src.allgather_ring import allgather_ring
from src.allgather_swing import allgather_swing
from src.broadcast_binary import broadcast_binary
from src.broadcast_binomial import broadcast_binomial
from src.common import is_power_of_two, make_rank_buffer

CSV_COLUMNS = (
    "operation",
    "algorithm",
    "world_size",
    "message_bytes",
    "iteration",
    "completion_seconds",
)

# 1 KiB up to 64 MiB; can be overridden via BENCH_MESSAGE_BYTES (comma-separated ints).
DEFAULT_MESSAGE_SIZES = (
    1024,
    4096,
    16384,
    65536,
    262144,
    1048576,
    4194304,
    16777216,
    67108864,
)

ALLGATHER_ALGOS = {
    "ring": allgather_ring,
    "recursive": allgather_recursive,
    "swing": allgather_swing,
}

BROADCAST_ALGOS = {
    "binary": broadcast_binary,
    "binomial": broadcast_binomial,
}


def _parse_message_sizes() -> tuple[int, ...]:
    raw = os.environ.get("BENCH_MESSAGE_BYTES", "").strip()
    if not raw:
        return DEFAULT_MESSAGE_SIZES
    sizes = tuple(int(part.strip()) for part in raw.split(",") if part.strip())
    if not sizes or any(sz <= 0 for sz in sizes):
        raise ValueError(f"Invalid BENCH_MESSAGE_BYTES: {raw!r}")
    return sizes


def _get_int_env(name: str, default: int, min_value: int = 0) -> int:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    val = int(raw)
    if val < min_value:
        raise ValueError(f"{name} must be >= {min_value}, got {val}")
    return val


def _collect_env_metadata(
    world_size: int,
    message_sizes: tuple[int, ...],
    warmup_iters: int,
    bench_iters: int,
) -> dict[str, object]:
    backend = dist.get_backend() if dist.is_initialized() else "gloo"
    return {
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "backend": backend,
        "world_size": world_size,
        "message_sizes_bytes": list(message_sizes),
        "warmup_iterations": warmup_iters,
        "benchmark_iterations": bench_iters,
        "python_version": platform.python_version(),
        "torch_version": torch.__version__,
        "platform": platform.platform(),
        "processor": platform.processor(),
        "cpu_count": os.cpu_count(),
        "env_overrides": {
            k: v
            for k, v in os.environ.items()
            if k.startswith(("BENCH_", "MASTER_", "RANK", "WORLD_SIZE", "GLOO_"))
        },
    }


def _run_timed_collective(
    op_name: str,
    algo_name: str,
    fn,
    buf: torch.Tensor,
    rank: int,
    world_size: int,
    msg_bytes: int,
    warmup_iters: int,
    bench_iters: int,
) -> list[dict[str, object]]:
    is_allgather = op_name == "allgather"

    # Skip power-of-two-only algorithms when running on a non-power-of-two world_size.
    if algo_name in ("recursive", "swing") and not is_power_of_two(world_size):
        return []

    def invoke() -> None:
        if is_allgather:
            fn(buf, rank, world_size)
        else:
            fn(buf, rank, world_size, 0)

    # Warmup iterations to stabilize caches, thread pools, and Gloo connections.
    for _ in range(warmup_iters):
        dist.barrier()
        invoke()

    rows: list[dict[str, object]] = []
    for iteration in range(bench_iters):
        dist.barrier()
        t0 = time.perf_counter()
        invoke()
        dist.barrier()
        elapsed = time.perf_counter() - t0

        if rank == 0:
            rows.append(
                {
                    "operation": op_name,
                    "algorithm": algo_name,
                    "world_size": world_size,
                    "message_bytes": msg_bytes,
                    "iteration": iteration,
                    "completion_seconds": f"{elapsed:.9f}",
                }
            )

    return rows


def run_benchmark(rank: int, world_size: int) -> None:
    """Run benchmark sweeps and save CSV + environment metadata to results/."""
    results_dir = Path(os.environ.get("BENCH_RESULTS_DIR", "results"))
    warmup_iters = _get_int_env("BENCH_WARMUP", default=2, min_value=0)
    bench_iters = _get_int_env("BENCH_ITERATIONS", default=10, min_value=1)
    message_sizes = _parse_message_sizes()

    if rank == 0:
        results_dir.mkdir(parents=True, exist_ok=True)

    all_rows: list[dict[str, object]] = []

    for msg_bytes in message_sizes:
        buf = make_rank_buffer(rank, msg_bytes)

        for algo_name, ag_fn in ALLGATHER_ALGOS.items():
            rows = _run_timed_collective(
                op_name="allgather",
                algo_name=algo_name,
                fn=ag_fn,
                buf=buf,
                rank=rank,
                world_size=world_size,
                msg_bytes=msg_bytes,
                warmup_iters=warmup_iters,
                bench_iters=bench_iters,
            )
            all_rows.extend(rows)

        for algo_name, bcast_fn in BROADCAST_ALGOS.items():
            rows = _run_timed_collective(
                op_name="broadcast",
                algo_name=algo_name,
                fn=bcast_fn,
                buf=buf,
                rank=rank,
                world_size=world_size,
                msg_bytes=msg_bytes,
                warmup_iters=warmup_iters,
                bench_iters=bench_iters,
            )
            all_rows.extend(rows)

    dist.barrier()

    if rank == 0:
        csv_path = results_dir / f"benchmark_ws{world_size}.csv"
        with csv_path.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=CSV_COLUMNS)
            writer.writeheader()
            writer.writerows(all_rows)

        meta_path = results_dir / f"env_ws{world_size}.json"
        metadata = _collect_env_metadata(
            world_size=world_size,
            message_sizes=message_sizes,
            warmup_iters=warmup_iters,
            bench_iters=bench_iters,
        )
        meta_path.write_text(json.dumps(metadata, indent=2), encoding="utf-8")
        print(
            f"[benchmark] Saved {len(all_rows)} rows to {csv_path} and metadata to {meta_path}",
            flush=True,
        )

    dist.barrier()