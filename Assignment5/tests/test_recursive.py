"""Tests for Recursive Doubling AllGather."""

import subprocess
import sys
from pathlib import Path

import pytest
import torch

PROJECT_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_DIR))

from src.allgather_recursive import allgather_recursive  # noqa: E402


@pytest.mark.parametrize("world_size", [0, 3, 6])
def test_rejects_non_power_of_two(world_size):
    data = torch.tensor([1, 2, 3], dtype=torch.uint8)
    with pytest.raises(ValueError):
        allgather_recursive(data, rank=0, world_size=world_size)


def test_invalid_rank():
    data = torch.tensor([1, 2, 3], dtype=torch.uint8)
    with pytest.raises(ValueError):
        allgather_recursive(data, rank=4, world_size=4)


def test_non_1d_tensor():
    data = torch.tensor([[1, 2], [3, 4]], dtype=torch.uint8)
    with pytest.raises(ValueError):
        allgather_recursive(data, rank=0, world_size=1)


def test_single_rank_returns_copy():
    data = torch.tensor([1, 2, 3], dtype=torch.uint8)
    result = allgather_recursive(data, rank=0, world_size=1)
    assert torch.equal(result, data)
    assert result.data_ptr() != data.data_ptr()


def test_empty_tensor():
    data = torch.empty(0, dtype=torch.uint8)
    result = allgather_recursive(data, rank=0, world_size=4)
    assert result.numel() == 0 and result.ndim == 1 and result.dtype == torch.uint8


@pytest.mark.parametrize("world_size", [1, 2, 4, 8])
def test_recursive_gloo_verification(world_size):
    """Verify Recursive Doubling AllGather against Gloo with multiple processes."""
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
    result = subprocess.run(command, cwd=PROJECT_DIR, capture_output=True, text=True, timeout=120)
    assert result.returncode == 0, result.stdout + result.stderr
    assert f"[verify] world_size={world_size} allgather/recursive: PASS" in result.stdout, result.stdout
