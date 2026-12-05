"""Tests for Binomial Tree Broadcast."""

import subprocess
import sys
from pathlib import Path

import pytest
import torch

PROJECT_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_DIR))

from src.broadcast_binomial import broadcast_binomial  # noqa: E402


def test_invalid_world_size():
    data = torch.tensor([1, 2, 3], dtype=torch.uint8)
    with pytest.raises(ValueError):
        broadcast_binomial(data, rank=0, world_size=0)


def test_invalid_rank():
    data = torch.tensor([1, 2, 3], dtype=torch.uint8)
    with pytest.raises(ValueError):
        broadcast_binomial(data, rank=4, world_size=4)


def test_invalid_root():
    data = torch.tensor([1, 2, 3], dtype=torch.uint8)
    with pytest.raises(ValueError):
        broadcast_binomial(data, rank=0, world_size=4, root=4)


def test_non_1d_tensor():
    data = torch.tensor([[1, 2], [3, 4]], dtype=torch.uint8)
    with pytest.raises(ValueError):
        broadcast_binomial(data, rank=0, world_size=1)


def test_single_rank_returns_copy():
    data = torch.tensor([1, 2, 3], dtype=torch.uint8)
    result = broadcast_binomial(data, rank=0, world_size=1)
    assert torch.equal(result, data)
    assert result.data_ptr() != data.data_ptr()


def test_empty_tensor():
    data = torch.empty(0, dtype=torch.uint8)
    result = broadcast_binomial(data, rank=0, world_size=4)
    assert result.numel() == 0 and result.ndim == 1 and result.dtype == torch.uint8


@pytest.mark.parametrize("world_size", [1, 2, 3, 5, 8])
def test_binomial_gloo_verification(world_size):
    """Verify Binomial Tree Broadcast against Gloo, incl. non-power-of-two ranks."""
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
    assert f"[verify] world_size={world_size} broadcast/binomial: PASS" in result.stdout, result.stdout


@pytest.mark.parametrize("world_size,root", [(4, 1), (5, 3), (8, 7)])
def test_nonzero_root(world_size, root):
    """Every rank must receive the root's data when root != 0."""
    worker_code = f"""
import torch
import torch.distributed as dist
from src.broadcast_binomial import broadcast_binomial

dist.init_process_group(backend="gloo")
try:
    rank = dist.get_rank()
    world_size = dist.get_world_size()
    data = torch.tensor([rank, rank + 1, rank + 2], dtype=torch.uint8)
    original = data.clone()
    result = broadcast_binomial(data, rank, world_size, root={root})
    assert torch.equal(result, torch.tensor([{root}, {root} + 1, {root} + 2], dtype=torch.uint8))
    assert torch.equal(data, original)
finally:
    dist.destroy_process_group()
"""
    command = [
        sys.executable,
        "-m",
        "torch.distributed.run",
        "--standalone",
        f"--nproc-per-node={world_size}",
        "--no-python",
        sys.executable,
        "-c",
        worker_code,
    ]
    result = subprocess.run(command, cwd=PROJECT_DIR, capture_output=True, text=True, timeout=120)
    assert result.returncode == 0, result.stdout + result.stderr
