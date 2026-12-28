"""Rank fusion helpers."""

from collections import defaultdict


def reciprocal_rank_fusion(
    ranked_lists: list[list[str]],
    *,
    rank_constant: int = 60,
) -> list[tuple[str, float]]:
    """Fuse ranked IDs using RRF; duplicate IDs accumulate evidence across lists."""
    if rank_constant < 1:
        raise ValueError("rank_constant must be positive")

    scores: dict[str, float] = defaultdict(float)
    first_seen: dict[str, int] = {}
    sequence = 0

    for ranked_ids in ranked_lists:
        for rank, item_id in enumerate(dict.fromkeys(ranked_ids), start=1):
            if item_id not in first_seen:
                first_seen[item_id] = sequence
                sequence += 1
            scores[item_id] += 1.0 / (rank_constant + rank)

    return sorted(
        scores.items(),
        key=lambda item: (-item[1], first_seen[item[0]]),
    )
