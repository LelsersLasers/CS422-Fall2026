
"""Tests for Ring AllGather."""

import subprocess
import sys
from pathlib import Path

import pytest
import torch

# Add assign directory to Python's import path
PROJECT_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_DIR))

from src.allgather_ring import allgather_ring


def test_invalid_world_size():
    """The number of ranks must be positive."""
    data = torch.tensor([1, 2, 3], dtype=torch.uint8)

    with pytest.raises(ValueError):
        allgather_ring(data, rank=0, world_size=0)


def test_invalid_rank():
    """The rank must be within the valid range."""
    data = torch.tensor([1, 2, 3], dtype=torch.uint8)

    with pytest.raises(ValueError):
        allgather_ring(data, rank=4, world_size=4)


def test_non_1d_tensor():
    """The input must be a one-dimensional tensor."""
    data = torch.tensor([[1, 2], [3, 4]], dtype=torch.uint8)

    with pytest.raises(ValueError):
        allgather_ring(data, rank=0, world_size=1)


def test_single_rank():
    """One rank should return its own data without communication."""
    data = torch.tensor([1, 2, 3], dtype=torch.uint8)

    result = allgather_ring(data, rank=0, world_size=1)

    assert torch.equal(result, data)
    assert result.data_ptr() != data.data_ptr()


def test_empty_tensor():
    """Empty input should return an empty tensor."""
    data = torch.empty(0, dtype=torch.uint8)

    result = allgather_ring(data, rank=0, world_size=4)

    assert result.numel() == 0
    assert result.ndim == 1
    assert result.dtype == torch.uint8


@pytest.mark.parametrize("world_size", [1, 2, 3, 4, 8])
def test_ring_gloo_verification(world_size):
    """Verify Ring AllGather using multiple Gloo processes."""

    command = [
        sys.executable,
        "-m",
        "torch.distributed.run",
        "--standalone",
        f"--nproc-per-node={world_size}",
        "-m",
        "src.runner",
        "--operation",
        "verify",
    ]

    result = subprocess.run(
        command,
        cwd=PROJECT_DIR,
        capture_output=True,
        text=True,
        timeout=120,
    )

    assert result.returncode == 0, result.stdout + result.stderr

    expected = (
        f"[verify] world_size={world_size} allgather/ring: PASS"
    )

    assert expected in result.stdout, result.stdout
