"""Reusable checks for typed and indexed model inputs."""

from numbers import Integral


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


def ensure_identifier(value, field):
    """Require a hashable identifier distinct from None."""
    if value is None:
        raise ValueError(f"{field} expected a hashable identifier distinct from None, got None")
    try:
        hash(value)
    except TypeError as error:
        raise TypeError(f"{field} must be hashable, got {value!r}") from error


def ensure_unique_identifiers(values, field):
    """Copy identifiers in declaration order and report both positions of duplicates."""
    ensure_type(values, (list, tuple), field, "a list or tuple")
    result = tuple(values)
    seen = {}
    for index, value in enumerate(result):
        location = f"{field}[{index}]"
        ensure_identifier(value, location)
        if value in seen:
            raise ValueError(f"{location} expected a unique identifier, got {value!r} "
                             f"already declared at {field}[{seen[value]}]")
        seen[value] = index
    return result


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
