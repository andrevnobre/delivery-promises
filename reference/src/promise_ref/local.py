"""The oracle on a slice of a dataset too big to load: scale L.

A promise for one postal code only ever reads the rate rows that cover that code's key,
and the stock of the SKUs asked about. `LocalOracle` keeps the big files as Arrow
columns and, per question, builds a small `Dataset` with just those rows, then runs the
ordinary oracle on it. The answer is the same as on the full dataset, because nothing
outside the slice can change it (domain sections 5 to 7).

Used where the full oracle can't go: probes for the freshness and rate-change workloads,
and disputed queries at L (protocol, section 5).
"""

from __future__ import annotations

from bisect import bisect_left, bisect_right
from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

from .country import resolve
from .dataset import Dataset
from .model import RateRow, RateTable, Sku
from .oracle import Promise, UnknownSku, _promise
from .drawn import Point, Polygon
from .parquet import load_base, load_geo_base
from .postal import PostalRange


class _Column:
    """Sorted Arrow string column, indexable for `bisect`."""

    def __init__(self, arr: pa.ChunkedArray):
        self.arr = arr.combine_chunks()
        if len(self.arr) > 1 and not pc.all(pc.less_equal(self.arr[:-1], self.arr[1:])).as_py():
            raise ValueError("column is not sorted")

    def __len__(self) -> int:
        return len(self.arr)

    def __getitem__(self, i: int) -> str:
        return self.arr[i].as_py()

    def span(self, value: str) -> tuple[int, int]:
        return bisect_left(self, value), bisect_right(self, value)


@dataclass(frozen=True)
class Where:
    """A destination, resolved once: the key, its leaf area and the rate rows covering it."""

    postal_code: str
    key: int
    destination: str
    tables: dict[tuple[str, str], RateTable]


class LocalOracle:
    def __init__(self, directory: Path, geo: bool = False):
        """`geo` adds Phase 7's dark stores, drawn services, areas and their stock (geo_* files)."""
        self.adapter, self.tree, self.holidays, self.locations, self.services = load_base(directory)
        self.drawn_areas: dict[str, Polygon] = {}
        self.drawn_tables: dict = {}
        if geo:
            geo_locations, geo_services, self.drawn_areas, self.drawn_tables = load_geo_base(directory)
            self.locations = self.locations | geo_locations
            self.services = self.services | geo_services
        self.rates = pq.read_table(directory / "rate_rows.parquet")
        self.skus = pq.read_table(directory / "skus.parquet", columns=["id", "weight", "length", "width", "height"])
        self._sku_ids = _Column(self.skus["id"])
        self.stock = pq.read_table(directory / "stock.parquet")
        if geo:
            both = pa.concat_tables([self.stock, pq.read_table(directory / "geo_stock.parquet").cast(self.stock.schema)])
            self.stock = both.sort_by([("sku", "ascending"), ("location", "ascending")])
        self._stock_skus = _Column(self.stock["sku"])

    @staticmethod
    def tables_covering(rates: pa.Table, key: int) -> dict[tuple[str, str], RateTable]:
        """Rate tables cut down to the rows covering `key` (rate_rows.parquet schema)."""
        hit = rates.filter(pc.and_(pc.less_equal(rates["key_start"], key), pc.greater_equal(rates["key_end"], key)))
        rows: dict[tuple[str, str], list[RateRow]] = defaultdict(list)
        for r in hit.to_pylist():
            rows[(r["service"], r["origin"])].append(
                RateRow(PostalRange(r["key_start"], r["key_end"]), r["weight_min"], r["weight_max"], r["price"], r["transit_days"])
            )
        return {k: RateTable(k[0], k[1], tuple(v)) for k, v in rows.items()}

    def where(self, postal_code: str, *, replace: Mapping[str, pa.Table] | None = None) -> Where:
        """Resolve a postal code. `replace` maps a service to its replacement tables (W3)."""
        key, destination = resolve(self.adapter, self.tree, postal_code)
        tables = self.tables_covering(self.rates, key)
        for service, new in (replace or {}).items():
            tables = {k: t for k, t in tables.items() if k[0] != service}
            tables |= self.tables_covering(new, key)
        return Where(postal_code, key, destination, tables)

    def sku(self, sku_id: str) -> Sku:
        lo, hi = self._sku_ids.span(sku_id)
        if lo == hi:
            raise UnknownSku(sku_id)
        r = self.skus.slice(lo, 1).to_pylist()[0]
        return Sku(r["id"], r["weight"], r["length"], r["width"], r["height"])

    def initial_stock(self, sku_id: str) -> dict[str, int]:
        """Location → available, from stock.parquet."""
        lo, hi = self._stock_skus.span(sku_id)
        part = self.stock.slice(lo, hi - lo)
        return dict(zip(part["location"].to_pylist(), part["available"].to_pylist()))

    def promises(
        self,
        where: Where,
        sku_ids: Iterable[str],
        now: datetime,
        *,
        stock: Mapping[str, Mapping[str, int]] | None = None,
        point: Point | None = None,
        areas: Mapping[str, Polygon] | None = None,
    ) -> dict[str, Promise]:
        """Promise per SKU. `stock` overrides a SKU's whole stock (location → available);
        `areas` overrides drawn areas' polygons (area id → polygon), as after area events."""
        sku_ids = list(sku_ids)
        skus = {s: self.sku(s) for s in sku_ids}
        st = {}
        for s in sku_ids:
            for loc, q in (stock[s] if stock and s in stock else self.initial_stock(s)).items():
                st[(s, loc)] = q
        drawn = self.drawn_areas | dict(areas or {})
        ds = Dataset(self.adapter, self.tree, self.holidays, self.locations, self.services, where.tables, skus, st, drawn, self.drawn_tables)
        return {s: _promise(ds, s, where.key, where.destination, now, point) for s in sku_ids}
