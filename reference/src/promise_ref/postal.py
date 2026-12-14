"""Postal codes as order-preserving integer keys (docs/domain.md, section 1).

Carriers price by ranges or prefixes of postal codes. If every code becomes an
integer whose order matches the order of the codes, ranges and prefixes are
plain integer intervals, whatever the country.
"""

from __future__ import annotations

from dataclasses import dataclass

# Base 37: a padding symbol that sorts before every real one, then 0-9, then A-Z.
# Padding with a dedicated lowest symbol (not '0') keeps codes like "W1" and "W10"
# apart and sorts a code right before every longer code it is a prefix of.
PAD = 0
ALPHABET = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
_VALUE = {c: i + 1 for i, c in enumerate(ALPHABET)}
BASE = len(ALPHABET) + 1


class InvalidPostalCode(ValueError):
    pass


@dataclass(frozen=True, order=True, slots=True)
class PostalRange:
    """Closed interval of postal keys."""

    start: int
    end: int

    def __post_init__(self) -> None:
        if self.start > self.end:
            raise ValueError(f"empty range: {self.start} > {self.end}")

    def __contains__(self, key: int) -> bool:
        return self.start <= key <= self.end

    def overlaps(self, other: PostalRange) -> bool:
        return self.start <= other.end and other.start <= self.end


def numeric_key(code: str) -> int:
    """Key for an all-digit code: the digits read as an integer."""
    if not code.isdigit():
        raise InvalidPostalCode(code)
    return int(code)


def alphanumeric_key(code: str, length: int) -> int:
    """Key for a code over 0-9 and A-Z, up to `length` symbols: right-pad with PAD, read in base 37."""
    if len(code) > length or any(c not in _VALUE for c in code):
        raise InvalidPostalCode(code)
    key = 0
    for i in range(length):
        key = key * BASE + (_VALUE[code[i]] if i < len(code) else PAD)
    return key


def alphanumeric_prefix_range(prefix: str, length: int) -> PostalRange:
    """Every code that starts with `prefix` (including the prefix itself as a full code)."""
    return PostalRange(
        alphanumeric_key(prefix, length),
        alphanumeric_key(prefix.ljust(length, "Z"), length),
    )
