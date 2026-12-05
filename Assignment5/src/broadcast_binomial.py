"""Binomial Tree Broadcast.

Ranks are renumbered relative to the root, rel = (rank - root) mod p, so the
root is always rel = 0 and any root is supported.

The set of ranks holding the data doubles every round (mask = 1, 2, 4, ...):
in the round with distance `mask`, every rel < mask that already has the data
sends it to rel + mask (if that rank exists). Equivalently, each rank:

  1. Receives from its parent rel - lowbit(rel), where lowbit(rel) is the
     lowest set bit of rel (the root skips this step).
  2. Sends to children rel + m for m = lowbit(rel)/2, lowbit(rel)/4, ..., 1
     (for the root, starting from the largest power of two < p), largest
     subtree first.

Schedule for p = 8, root = 0:
  Round 0 (mask 1): 0 -> 1
  Round 1 (mask 2): 0 -> 2, 1 -> 3
  Round 2 (mask 4): 0 -> 4, 1 -> 5, 2 -> 6, 3 -> 7

Works for any p (not only powers of two); the last round is simply partial.
Cost (alpha-beta model, n bytes): ceil(log2(p)) * (alpha + n * beta).
The root sends ceil(log2(p)) times, versus a binary tree where every internal
node sends twice per level (2 * floor(log2(p)) sends on the critical path).
"""

import torch
import torch.distributed as dist


def broadcast_binomial(data: torch.Tensor, rank: int, world_size: int, root: int = 0) -> torch.Tensor:
    """Return the root's 1D tensor on every rank."""
    if world_size < 1:
        raise ValueError("world_size must be positive")
    if rank < 0 or rank >= world_size:
        raise ValueError(f"Invalid rank {rank} for world_size {world_size}")
    if root < 0 or root >= world_size:
        raise ValueError(f"Invalid root {root} for world_size {world_size}")
    if data.ndim != 1:
        raise ValueError(f"broadcast_binomial expects a 1D tensor, got shape {tuple(data.shape)}")

    # Root sends a copy of its data; others receive into a fresh buffer, so the
    # caller's input is never mutated.
    if rank == root:
        result = data.contiguous().clone()
    else:
        result = torch.empty_like(data, memory_format=torch.contiguous_format)

    if world_size == 1 or data.numel() == 0:
        return result

    rel = (rank - root) % world_size

    # Phase 1: receive from the parent (clear the lowest set bit of rel).
    mask = 1
    while mask < world_size:
        if rel & mask:
            parent = (rel - mask + root) % world_size
            recv_req = dist.irecv(result, src=parent)
            assert recv_req is not None
            recv_req.wait()
            break
        mask <<= 1

    # Phase 2: forward to children, farthest (largest subtree) first. For the
    # root the loop above exits with mask = smallest power of two >= p.
    mask >>= 1
    while mask > 0:
        child_rel = rel + mask
        if child_rel < world_size:
            child = (child_rel + root) % world_size
            send_req = dist.isend(result, dst=child)
            assert send_req is not None
            send_req.wait()
        mask >>= 1

    return result
