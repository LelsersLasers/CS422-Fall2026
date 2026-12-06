"""Plot generation from benchmark CSVs."""

from __future__ import annotations

import argparse
import csv
import math
import statistics
from collections import defaultdict
from pathlib import Path
from typing import Literal

import matplotlib.pyplot as plt

REQUIRED_COLUMNS = frozenset(
    {
        "operation",
        "algorithm",
        "world_size",
        "message_bytes",
        "iteration",
        "completion_seconds",
    }
)


def _load_results(results_dir: Path) -> list[dict[str, float | int | str]]:
    """Load and validate benchmark records recursively from all CSVs in results_dir."""
    if not results_dir.exists():
        raise FileNotFoundError(f"Results directory does not exist: {results_dir}")

    csv_files = sorted(results_dir.rglob("*.csv"))
    if not csv_files:
        raise FileNotFoundError(f"No benchmark CSV files found in: {results_dir}")

    records: list[dict[str, float | int | str]] = []
    for csv_path in csv_files:
        with csv_path.open("r", newline="", encoding="utf-8") as handle:
            reader = csv.DictReader(handle)
            if not REQUIRED_COLUMNS.issubset(reader.fieldnames or ()):
                continue

            for row in reader:
                if not row:
                    continue
                try:
                    op = row["operation"].strip().lower()
                    algo = row["algorithm"].strip().lower()
                    world_size = int(row["world_size"])
                    msg_bytes = int(row["message_bytes"])
                    iteration = int(row["iteration"])
                    elapsed = float(row["completion_seconds"])
                except (KeyError, TypeError, ValueError):
                    continue

                if (
                    op in ("allgather", "broadcast")
                    and algo
                    and world_size > 0
                    and msg_bytes > 0
                    and math.isfinite(elapsed)
                    and elapsed >= 0.0
                ):
                    records.append(
                        {
                            "operation": op,
                            "algorithm": algo,
                            "world_size": world_size,
                            "message_bytes": msg_bytes,
                            "iteration": iteration,
                            "completion_seconds": elapsed,
                        }
                    )

    if not records:
        raise ValueError(f"No valid benchmark records found in: {results_dir}")

    return records


def _format_bytes(num_bytes: int) -> str:
    """Format byte counts concisely for tick labels and titles."""
    if num_bytes >= 1024**3 and num_bytes % (1024**3) == 0:
        return f"{num_bytes // (1024**3)} GiB"
    if num_bytes >= 1024**2 and num_bytes % (1024**2) == 0:
        return f"{num_bytes // (1024**2)} MiB"
    if num_bytes >= 1024 and num_bytes % 1024 == 0:
        return f"{num_bytes // 1024} KiB"
    return f"{num_bytes} B"


def _aggregate_times(
    records: list[dict[str, float | int | str]],
    stat: Literal["median", "mean"] = "median",
) -> dict[tuple[str, str, int, int], float]:
    """Aggregate completion times (in milliseconds) per (operation, algorithm, world_size, message_bytes)."""
    samples: dict[tuple[str, str, int, int], list[float]] = defaultdict(list)

    for record in records:
        key = (
            str(record["operation"]),
            str(record["algorithm"]),
            int(record["world_size"]),
            int(record["message_bytes"]),
        )
        samples[key].append(float(record["completion_seconds"]) * 1000.0)

    reducer = statistics.median if stat == "median" else statistics.fmean
    return {key: reducer(values) for key, values in samples.items()}


def _select_target_world_size(
    op_data: dict[tuple[str, str, int, int], float],
) -> int:
    """Pick the largest world_size shared by all algorithms for an apples-to-apples comparison."""
    algorithms = {key[1] for key in op_data}
    all_ranks = sorted({key[2] for key in op_data})

    common_ranks = [
        ws
        for ws in all_ranks
        if {key[1] for key in op_data if key[2] == ws} == algorithms
    ]
    return max(common_ranks) if common_ranks else max(all_ranks)


def _select_fixed_message_size(
    op_data: dict[tuple[str, str, int, int], float],
) -> int:
    """Pick the largest message size covering all algorithms across at least two rank counts."""
    algorithms = {key[1] for key in op_data}
    all_sizes = sorted({key[3] for key in op_data})

    common_sizes = [
        sz
        for sz in all_sizes
        if {key[1] for key in op_data if key[3] == sz} == algorithms
        and len({key[2] for key in op_data if key[3] == sz}) >= 2
    ]
    if common_sizes:
        return max(common_sizes)

    return max(
        all_sizes,
        key=lambda sz: (
            len({key[1] for key in op_data if key[3] == sz}),
            len({key[2] for key in op_data if key[3] == sz}),
            sz,
        ),
    )


def _plot_vs_message_size(
    op_data: dict[tuple[str, str, int, int], float],
    operation: str,
    stat: str,
    output_dir: Path,
) -> None:
    """Plot completion time vs. message size at a consistent world_size."""
    target_ws = _select_target_world_size(op_data)
    algorithms = sorted({key[1] for key in op_data if key[2] == target_ws})

    fig, ax = plt.subplots(figsize=(9.5, 5.5))
    all_sizes: set[int] = set()
    plotted = False

    for algo in algorithms:
        points = sorted(
            (key[3], val)
            for key, val in op_data.items()
            if key[1] == algo and key[2] == target_ws
        )
        if not points:
            continue

        sizes, times_ms = zip(*points)
        all_sizes.update(sizes)
        ax.plot(sizes, times_ms, marker="o", linewidth=2, markersize=5, label=algo)
        plotted = True

    if not plotted:
        plt.close(fig)
        return

    sorted_sizes = sorted(all_sizes)
    ax.set_xscale("log", base=2)
    ax.set_yscale("log")
    ax.set_xticks(sorted_sizes)
    ax.set_xticklabels([_format_bytes(sz) for sz in sorted_sizes], rotation=25, ha="right")

    ax.set_title(
        f"{operation.capitalize()} Completion Time vs. Message Size (world_size={target_ws})"
    )
    ax.set_xlabel("Message Size")
    ax.set_ylabel(f"Completion Time (ms, {stat})")
    ax.grid(True, which="both", linestyle="--", alpha=0.4)
    ax.legend(title="Algorithm")

    fig.tight_layout()
    fig.savefig(
        output_dir / f"{operation}_vs_message_size.png",
        dpi=300,
        bbox_inches="tight",
    )
    plt.close(fig)


def _plot_vs_world_size(
    op_data: dict[tuple[str, str, int, int], float],
    operation: str,
    stat: str,
    output_dir: Path,
) -> None:
    """Plot completion time vs. world_size at a fixed message size."""
    fixed_size = _select_fixed_message_size(op_data)
    algorithms = sorted({key[1] for key in op_data if key[3] == fixed_size})

    fig, ax = plt.subplots(figsize=(9.5, 5.5))
    all_ranks: set[int] = set()
    plotted = False

    for algo in algorithms:
        points = sorted(
            (key[2], val)
            for key, val in op_data.items()
            if key[1] == algo and key[3] == fixed_size
        )
        if not points:
            continue

        ranks, times_ms = zip(*points)
        all_ranks.update(ranks)
        ax.plot(ranks, times_ms, marker="s", linewidth=2, markersize=6, label=algo)
        plotted = True

    if not plotted:
        plt.close(fig)
        return

    sorted_ranks = sorted(all_ranks)
    ax.set_xticks(sorted_ranks)
    ax.set_xticklabels([str(r) for r in sorted_ranks])
    ax.set_yscale("log")

    ax.set_title(
        f"{operation.capitalize()} Completion Time vs. Ranks "
        f"(message_size={_format_bytes(fixed_size)})"
    )
    ax.set_xlabel("Number of Ranks (world_size)")
    ax.set_ylabel(f"Completion Time (ms, {stat})")
    ax.grid(True, which="both", linestyle="--", alpha=0.4)
    ax.legend(title="Algorithm")

    fig.tight_layout()
    fig.savefig(
        output_dir / f"{operation}_vs_world_size.png",
        dpi=300,
        bbox_inches="tight",
    )
    plt.close(fig)


def generate_plots(
    results_dir: Path,
    output_dir: Path,
    stat: Literal["median", "mean"] = "median",
) -> None:
    """Generate the four required comparison plots from benchmark CSVs."""
    if stat not in ("median", "mean"):
        raise ValueError(f"stat must be 'median' or 'mean', got {stat!r}")

    results_path = Path(results_dir)
    output_path = Path(output_dir)

    records = _load_results(results_path)
    aggregated = _aggregate_times(records, stat=stat)
    output_path.mkdir(parents=True, exist_ok=True)

    for operation in ("allgather", "broadcast"):
        op_data = {
            key: val for key, val in aggregated.items() if key[0] == operation
        }
        if not op_data:
            continue

        _plot_vs_message_size(op_data, operation, stat, output_path)
        _plot_vs_world_size(op_data, operation, stat, output_path)

    print(f"[plot] Generated comparison plots in {output_path}", flush=True)


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Generate benchmark plots from CSV files.")
    parser.add_argument(
        "--results-dir",
        type=Path,
        default=Path("results"),
        help="Directory containing benchmark CSV files (default: results).",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path("results/plots"),
        help="Directory where PNG plots will be written (default: results/plots).",
    )
    parser.add_argument(
        "--stat",
        choices=("median", "mean"),
        default="median",
        help="Aggregation statistic across iterations (default: median).",
    )
    return parser.parse_args()


def main() -> int:
    args = _parse_args()
    generate_plots(
        results_dir=args.results_dir,
        output_dir=args.output_dir,
        stat=args.stat,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())