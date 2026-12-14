"""Country adapter interface (docs/domain.md, section 1).

Everything that differs between countries in how postal codes are written and
encoded lives behind this interface. The area tree and holidays are data, loaded
with the dataset; an adapter may offer helpers to build and check them.
"""

from __future__ import annotations

from typing import Protocol

from .areas import AreaTree
from .postal import InvalidPostalCode


class CountryAdapter(Protocol):
    code: str  # ISO 3166-1 alpha-2, also the id of the root area

    def normalize(self, raw: str) -> str:
        """Canonical form of a postal code. Raises InvalidPostalCode."""
        ...

    def encode(self, code: str) -> int:
        """Order-preserving integer key of a canonical code."""
        ...

    def validate_areas(self, tree: AreaTree) -> None:
        """Country-specific checks on the area tree, on top of AreaTree.validate()."""
        ...


class UnknownPostalCode(LookupError):
    """Well-formed, but no area contains it. An error, not 'undeliverable'."""


def resolve(adapter: CountryAdapter, tree: AreaTree, raw: str) -> tuple[int, str]:
    """Raw postal code → (key, destination leaf)."""
    key = adapter.encode(adapter.normalize(raw))
    leaf = tree.leaf_for_key(key)
    if leaf is None:
        raise UnknownPostalCode(raw)
    return key, leaf


__all__ = ["CountryAdapter", "InvalidPostalCode", "UnknownPostalCode", "resolve"]
