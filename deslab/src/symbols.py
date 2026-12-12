"""Textual symbols and name allocation."""

from typing import Set

Symbol = str


def allocate_unique_symbol(base: Symbol, used_symbols: Set[Symbol]) -> Symbol:
    """Reserve and return the first free name in the sequence base, base_2, base_3."""
    symbol = base
    suffix = 2
    while symbol in used_symbols:
        symbol = f"{base}_{suffix}"
        suffix += 1
    used_symbols.add(symbol)
    return symbol
