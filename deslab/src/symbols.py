"""Textual symbols and name allocation."""

from typing import Set

Symbol = str


def reserve_symbol(base: Symbol, used_symbols: Set[Symbol]) -> Symbol:
    """Add and return the first available name: base, base_2, base_3, etc."""
    symbol = base
    suffix = 2
    while symbol in used_symbols:
        symbol = f"{base}_{suffix}"
        suffix += 1
    used_symbols.add(symbol)
    return symbol
