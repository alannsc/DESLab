"""Validation of concrete Petri net markings."""

from typing import Sequence, Tuple

from deslab.src.symbols import Symbol
from deslab.src.validation import ensure_counts

from .constants import NodeKind
from .types import CapacityInput


def ensure_marking(
    marking: Sequence[object],
    places: Sequence[Symbol],
    capacities: Sequence[CapacityInput],
    input_path: str,
) -> Tuple[int, ...]:
    """Return a concrete marking in place order, respecting declared capacities."""
    counts = ensure_counts(marking, places, input_path, NodeKind.PLACE.value)
    if not capacities:
        return counts

    position_by_place = {place: index for index, place in enumerate(places)}
    for place, capacity in capacities:
        place_index = position_by_place[place]
        tokens = counts[place_index]
        if tokens > capacity:
            raise ValueError(
                f"{input_path}[{place_index}] (place {places[place_index]!r}) "
                f"expected at most {capacity} tokens (capacity), got {tokens}"
            )
    return counts
