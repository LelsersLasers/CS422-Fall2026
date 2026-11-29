"""Ring AllGather."""

import torch
import torch.distributed as dist

def allgather_ring(local_data: torch.Tensor, rank: int, world_size: int) -> torch.Tensor:
    """Gather data from every rank using ring communication."""
    
    # validate the inputs
    if world_size < 1:
        raise ValueError("world_size must be positive")

    if rank < 0 or rank >= world_size:
        raise ValueError("Invalid rank")

    if local_data.ndim != 1:
        raise ValueError("local_data must be a 1D tensor")

    # no communication is needed for one rank or empty data
    if world_size == 1 or local_data.numel() == 0:
        return local_data.clone()

    # creating a buffer to store data from every rank
    message_size = local_data.numel()

    gathered_data = torch.empty(
        (world_size, message_size),
        dtype=local_data.dtype,
        device=local_data.device,
    )

    # storing our own data at our rank's position
    gathered_data[rank].copy_(local_data)

    # finding our neighbors in the ring
    next_rank = (rank + 1) % world_size
    previous_rank = (rank - 1) % world_size

    # exchange data for world_size - 1 rounds
    for step in range(world_size - 1):

        # identify whose data we send and receive in this round
        send_index = (rank - step) % world_size
        receive_index = (rank - step - 1) % world_size

        # receive data from the previous rank
        receive_request = dist.irecv(
            gathered_data[receive_index],
            src=previous_rank,
        )

        # send data to the next rank
        send_request = dist.isend(
            gathered_data[send_index],
            dst=next_rank,
        )

        # waiting for both operations to finish
        receive_request.wait()
        send_request.wait()

    # flatten the buffer into a 1D tensor in rank order
    return gathered_data.flatten()
