"""Recursive Doubling AllGather.

For p = 2^k ranks the algorithm runs k = log2(p) rounds. In round s
(s = 0, 1, ..., k - 1) every rank pairs with

    partner = rank ^ (1 << s)

and the two ranks swap everything they have gathered so far. Before round s a
rank holds the 2^s blocks of its aligned group

    [base, base + 2^s),  base = rank & ~(2^s - 1)

and its partner holds the neighbouring aligned group of the same size, so
after the swap both hold the 2^(s+1) blocks of the merged group. Because the
groups are contiguous ranges of ranks, each round sends and receives one
contiguous slice of the output buffer (no packing or copying).

Schedule for p = 8 (k = 3):
  Round 0 (dist 1): 0<->1, 2<->3, 4<->5, 6<->7   swap 1 block
  Round 1 (dist 2): 0<->2, 1<->3, 4<->6, 5<->7   swap 2 blocks
  Round 2 (dist 4): 0<->4, 1<->5, 2<->6, 3<->7   swap 4 blocks

Cost (alpha-beta model, n = bytes per rank):
  log2(p) * alpha + (p - 1) * n * beta
Same bandwidth term as Ring, but log2(p) latency terms instead of p - 1.
The largest message (p/2 blocks) travels the longest distance (p/2) in the
last round, which is what Swing improves on for non-fully-connected topologies.
"""

import torch
import torch.distributed as dist

from src.common import is_power_of_two


def allgather_recursive(local_data: torch.Tensor, rank: int, world_size: int) -> torch.Tensor:
    """Return a 1D tensor with all per-rank inputs concatenated in rank order."""
    if not is_power_of_two(world_size):
        raise ValueError(f"allgather_recursive requires power-of-two world_size, got {world_size}")
    if rank < 0 or rank >= world_size:
        raise ValueError(f"Invalid rank {rank} for world_size {world_size}")
    if local_data.ndim != 1:
        raise ValueError(f"allgather_recursive expects a 1D tensor, got shape {tuple(local_data.shape)}")

    src = local_data.contiguous()
    if world_size == 1:
        return src.clone()

    block_len = src.numel()
    if block_len == 0:
        return torch.empty(0, dtype=src.dtype, device=src.device)

    # One row per rank; row r ends up holding rank r's input.
    out = torch.empty((world_size, block_len), dtype=src.dtype, device=src.device)
    out[rank].copy_(src)

    mask = 1
    while mask < world_size:
        partner = rank ^ mask

        # Aligned group of `mask` ranks that this rank / the partner currently hold.
        my_base = rank & ~(mask - 1)
        peer_base = partner & ~(mask - 1)

        # Row slices of a contiguous 2D tensor are contiguous views.
        send_view = out[my_base : my_base + mask]
        recv_view = out[peer_base : peer_base + mask]

        recv_req = dist.irecv(recv_view, src=partner)
        send_req = dist.isend(send_view, dst=partner)
        assert recv_req is not None and send_req is not None
        recv_req.wait()
        send_req.wait()

        mask <<= 1

    return out.reshape(-1)
