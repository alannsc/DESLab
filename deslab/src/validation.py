"""Reusable checks for typed and indexed model inputs."""

from numbers import Integral
from typing import Dict, Iterable, Iterator, Optional, Protocol, Sequence, Tuple, TypeVar, Union

from deslab.src.petri_constants import NodeKind
from deslab.src.symbols import Symbol


_RuntimeTypes = Union[type, Tuple[type, ...]]
_Entry = TypeVar("_Entry", bound=Sequence[object])
_Item = TypeVar("_Item", covariant=True)


class _Indexable(Protocol[_Item]):
    def __getitem__(self, index: int, /) -> _Item: ...


def ensure_type(value: object, types: _RuntimeTypes, field: str, expected: str) -> None:
    """Require one of the given types and describe the expectation on error."""
    if not isinstance(value, types):
        raise TypeError(f"{field} expected {expected}, got {value!r}")


def ensure_list_or_tuple(value: object, field: str) -> None:
    """Require a list or tuple and report its argument name on error."""
    ensure_type(value, (list, tuple), field, "a list or tuple")


def ensure_integer(
    value: object, field: str, *, minimum: Optional[int] = None, expected: str = "an integer"
) -> int:
    """Return a Python int, excluding bool and optionally enforcing a minimum."""
    if isinstance(value, bool) or not isinstance(value, Integral):
        raise TypeError(f"{field} expected {expected}, got {value!r}")
    if minimum is not None and value < minimum:
        raise ValueError(f"{field} must be at least {minimum}, got {value!r}")
    return int(value)


def ensure_symbol(value: object, field: str) -> Symbol:
    """Require a textual DESLab symbol, as produced by syms."""
    if not isinstance(value, str):
        raise TypeError(f"{field} expected a DESLab Symbol (str), got {value!r}")
    return value


def ensure_unique_symbols(values: Sequence[object], field: str) -> Tuple[Symbol, ...]:
    """Copy symbols in declaration order and report both positions of duplicates."""
    ensure_list_or_tuple(values, field)
    positions: Dict[Symbol, int] = {}
    for index, value in enumerate(values):
        input_path = f"{field}[{index}]"
        symbol = ensure_symbol(value, input_path)
        if symbol in positions:
            previous_index = positions[symbol]
            raise ValueError(f"{input_path} expected a unique symbol, got {value!r} "
                             f"already declared at {field}[{previous_index}]")
        positions[symbol] = index
    return tuple(positions)


def ensure_entry_shape(entry: _Entry, input_path: str, fields: Sequence[str]) -> _Entry:
    """Require a list or tuple with one element per named field."""
    expected_count = len(fields)
    if isinstance(entry, (list, tuple)) and len(entry) == expected_count:
        return entry

    expected = f"{expected_count} elements ({', '.join(fields)})"
    ensure_type(entry, (list, tuple), input_path, f"a list or tuple with {expected}")
    raise ValueError(f"{input_path} expected {expected}, got {len(entry)}: {entry!r}")


def ensure_counts(
    values: Sequence[object], identities: Sequence[object], field: str, kind: str
) -> Tuple[int, ...]:
    """Require one nonnegative integer count per declared identity."""
    ensure_list_or_tuple(values, field)
    expected_count = len(identities)
    received_count = len(values)
    if received_count < expected_count:
        missing_identity = identities[received_count]
        raise ValueError(f"{field} expected {expected_count} entries, got {received_count}. "
                         f"Missing {field}[{received_count}] for {kind} {missing_identity!r}")
    if received_count > expected_count:
        unexpected_value = values[expected_count]
        raise ValueError(f"{field} expected {expected_count} entries, got {received_count}. "
                         f"Unexpected {field}[{expected_count}] = {unexpected_value!r}")

    counts = []
    for index, (identity, count) in enumerate(zip(identities, values)):
        input_path = f"{field}[{index}] ({kind} {identity!r})"
        counts.append(ensure_integer(count, input_path, minimum=0))
    return tuple(counts)


def ensure_marking(
    marking: Sequence[object],
    places: Sequence[Symbol],
    capacities: Sequence[Tuple[Symbol, int]],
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


def get_iterator(
    value: Union[Iterable[_Item], _Indexable[_Item]],
    field: str,
    expected: str,
    *,
    excluded_types: _RuntimeTypes = (),
) -> Iterator[_Item]:
    """Return an iterator after applying any explicit type exclusions."""
    if isinstance(value, excluded_types):
        raise TypeError(f"{field} expected {expected}, got {value!r}")
    try:
        return iter(value)
    except TypeError as error:
        raise TypeError(f"{field} expected {expected}, got {value!r}") from error
