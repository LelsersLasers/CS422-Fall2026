"""Binary Tree Broadcast."""

import torch
import torch.distributed as dist

def broadcast_binary(data: torch.Tensor, rank: int, world_size: int, root: int = 0) -> torch.Tensor:
    """Broadcast data from the root using a binary tree."""

    # validate the inputs
    if world_size < 1:
        raise ValueError("world_size must be positive")

    if rank < 0 or rank >= world_size:
        raise ValueError("Invalid rank")

    if root < 0 or root >= world_size:
        raise ValueError("Invalid root")

    if data.ndim != 1:
        raise ValueError("data must be a 1D tensor")

    # no communication is needed for one rank or empty data
    if world_size == 1 or data.numel() == 0:
        return data.clone()

    # making a copy so the original input is not modified
    result = data.clone()

    # treating root as rank 0 when building the tree
    relative_rank = (rank - root) % world_size

    # every non-root rank receives data from its parent
    if rank != root:
        parent = (relative_rank - 1) // 2

        # converting relative rank back to the actual rank
        parent_rank = (parent + root) % world_size

        receive_request = dist.irecv(
            result,
            src=parent_rank,
        )

        # wait until the parent's data has arrived
        receive_request.wait()

    # calculating two possible children
    left_child = 2 * relative_rank + 1
    right_child = 2 * relative_rank + 2

    send_requests = []

    # send data to the left child if it exists
    if left_child < world_size:
        left_rank = (left_child + root) % world_size

        send_request = dist.isend(
            result,
            dst=left_rank,
        )

        send_requests.append(send_request)

    # send data to the right child if it exists
    if right_child < world_size:
        right_rank = (right_child + root) % world_size

        send_request = dist.isend(
            result,
            dst=right_rank,
        )

        send_requests.append(send_request)

    # wait for all child transmissions to finish
    for request in send_requests:
        request.wait()

    return result

