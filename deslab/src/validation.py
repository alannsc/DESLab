"""Reusable checks for typed and indexed model inputs."""

from numbers import Integral
from typing import Tuple


def ensure_type(value, types, field, expected):
    if not isinstance(value, types):
        raise TypeError(f"{field} expected {expected}, got {value!r}")


def ensure_integer(value, field, *, minimum=None, expected="an integer"):
    """Return a Python int, excluding bool and optionally enforcing a minimum."""
    if isinstance(value, bool) or not isinstance(value, Integral):
        raise TypeError(f"{field} expected {expected}, got {value!r}")
    if minimum is not None and value < minimum:
        raise ValueError(f"{field} must be at least {minimum}, got {value!r}")
    return int(value)


def ensure_symbol(value, field) -> str:
    """Require a textual DESLab symbol, as produced by syms."""
    if not isinstance(value, str):
        raise TypeError(f"{field} expected a DESLab Symbol (str), got {value!r}")
    return value


def ensure_unique_symbols(values, field) -> Tuple[str, ...]:
    """Copy symbols in declaration order and report both positions of duplicates."""
    ensure_type(values, (list, tuple), field, "a list or tuple")
    positions = {}
    for index, value in enumerate(values):
        location = f"{field}[{index}]"
        symbol = ensure_symbol(value, location)
        if symbol in positions:
            raise ValueError(f"{location} expected a unique symbol, got {value!r} "
                             f"already declared at {field}[{positions[symbol]}]")
        positions[symbol] = index
    return tuple(positions)


def ensure_entry(entry, location, fields):
    """Validate a single entry before the caller unpacks its fields."""
    length = len(fields)
    if isinstance(entry, (list, tuple)) and len(entry) == length:
        return entry
    expected = f"{length} elements ({', '.join(fields)})"
    ensure_type(entry, (list, tuple), location, f"a list or tuple with {expected}")
    raise ValueError(f"{location} expected {expected}, got {len(entry)}: {entry!r}")


def ensure_counts(values, identities, field, kind):
    """Require one nonnegative integer count per declared identity."""
    ensure_type(values, (list, tuple), field, "a list or tuple")
    expected, received = len(identities), len(values)
    if received < expected:
        raise ValueError(f"{field} expected {expected} entries, got {received}. "
                         f"Missing {field}[{received}] for {kind} {identities[received]!r}")
    if received > expected:
        raise ValueError(f"{field} expected {expected} entries, got {received}. "
                         f"Unexpected {field}[{expected}] = {values[expected]!r}")
    return tuple(
        ensure_integer(value, f"{field}[{index}] ({kind} {identity!r})", minimum=0)
        for index, (identity, value) in enumerate(zip(identities, values))
    )


def get_iterator(value, field, expected, *, excluded_types=()):
    """Return an iterator after applying any explicit type exclusions."""
    if isinstance(value, excluded_types):
        raise TypeError(f"{field} expected {expected}, got {value!r}")
    try:
        return iter(value)
    except TypeError as error:
        raise TypeError(f"{field} expected {expected}, got {value!r}") from error
