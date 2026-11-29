
"""Tests for Binary Tree Broadcast."""

import subprocess
import sys
from pathlib import Path

import pytest
import torch

# Add the assignment directory to Python's import path.
PROJECT_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_DIR))

from src.broadcast_binary import broadcast_binary


def test_invalid_world_size():
    """The number of ranks must be positive."""
    data = torch.tensor([1, 2, 3], dtype=torch.uint8)

    with pytest.raises(ValueError):
        broadcast_binary(data, rank=0, world_size=0)


def test_invalid_rank():
    """The rank must be within the valid range."""
    data = torch.tensor([1, 2, 3], dtype=torch.uint8)

    with pytest.raises(ValueError):
        broadcast_binary(data, rank=4, world_size=4)


def test_invalid_root():
    """The root must be within the valid range."""
    data = torch.tensor([1, 2, 3], dtype=torch.uint8)

    with pytest.raises(ValueError):
        broadcast_binary(data, rank=0, world_size=4, root=4)


def test_non_1d_tensor():
    """The input must be a one-dimensional tensor."""
    data = torch.tensor([[1, 2], [3, 4]], dtype=torch.uint8)

    with pytest.raises(ValueError):
        broadcast_binary(data, rank=0, world_size=1)


def test_single_rank():
    """One rank should return its own data."""
    data = torch.tensor([1, 2, 3], dtype=torch.uint8)

    result = broadcast_binary(data, rank=0, world_size=1)

    assert torch.equal(result, data)
    assert result.data_ptr() != data.data_ptr()


def test_empty_tensor():
    """Empty input should return an empty tensor."""
    data = torch.empty(0, dtype=torch.uint8)

    result = broadcast_binary(data, rank=0, world_size=4)

    assert result.numel() == 0
    assert result.ndim == 1
    assert result.dtype == torch.uint8


@pytest.mark.parametrize("world_size", [1, 2, 3, 4, 8])
def test_binary_gloo_verification(world_size):
    """Verify Binary Tree Broadcast using Gloo processes."""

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
        f"[verify] world_size={world_size} broadcast/binary: PASS"
    )

    assert expected in result.stdout, result.stdout


@pytest.mark.parametrize("root", [1, 2, 3])
def test_nonzero_root(root):
    """Verify broadcasting from a root other than rank 0."""

    worker_code = f"""
import torch
import torch.distributed as dist

from src.broadcast_binary import broadcast_binary

dist.init_process_group(backend="gloo")

try:
    rank = dist.get_rank()
    world_size = dist.get_world_size()

    # Give every rank different input data.
    data = torch.tensor(
        [rank, rank + 1, rank + 2],
        dtype=torch.uint8,
    )

    original_data = data.clone()

    result = broadcast_binary(
        data, rank, world_size, root={root}
    )

    expected = torch.tensor(
        [{root}, {root} + 1, {root} + 2],
        dtype=torch.uint8,
    )

    # Every rank must receive the root's data.
    assert torch.equal(result, expected)

    # The original input must remain unchanged.
    assert torch.equal(data, original_data)

finally:
    dist.destroy_process_group()
"""

    command = [
        sys.executable,
        "-m",
        "torch.distributed.run",
        "--standalone",
        "--nproc-per-node=4",
        "--no-python",
        sys.executable,
        "-c",
        worker_code,
    ]

    result = subprocess.run(
        command,
        cwd=PROJECT_DIR,
        capture_output=True,
        text=True,
        timeout=120,
    )

    assert result.returncode == 0, result.stdout + result.stderr
