"""A dataset: everything an implementation needs to answer queries, plus the JSON format.

The JSON format (documented in docs/dataset-format.md) is shared by every
implementation, so golden cases can be run by the oracle and by every candidate.
Postal codes appear in their raw form; the country adapter encodes them.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, time
from typing import Any

from .areas import Area, AreaTree
from .calendar import Holidays
from .countries.brazil import Brazil
from .country import CountryAdapter
from .model import Location, Method, RateRow, RateTable, Service, Sku
from .postal import PostalRange

ADAPTERS: dict[str, CountryAdapter] = {"BR": Brazil()}
WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


class InvalidDataset(ValueError):
    pass


@dataclass
class Dataset:
    adapter: CountryAdapter
    tree: AreaTree
    holidays: Holidays
    locations: dict[str, Location]
    services: dict[str, Service]
    tables: dict[tuple[str, str], RateTable]  # (service id, origin location id)
    skus: dict[str, Sku]
    stock: dict[tuple[str, str], int] = field(default_factory=dict)  # (sku id, location id)

    def available(self, sku: str, location: str) -> int:
        return self.stock.get((sku, location), 0)

    def validate(self) -> None:
        self.tree.validate()
        self.adapter.validate_areas(self.tree)
        for loc in self.locations.values():
            if loc.area not in self.tree.areas or not self.tree.is_leaf(loc.area):
                raise InvalidDataset(f"location {loc.id}: area {loc.area} is not a leaf")
        currencies = {s.currency for s in self.services.values()}
        if len(currencies) > 1:
            raise InvalidDataset(f"more than one currency: {sorted(currencies)}")
        for (service, origin), table in self.tables.items():
            if service not in self.services:
                raise InvalidDataset(f"rate table for unknown service {service}")
            if origin not in self.locations:
                raise InvalidDataset(f"rate table from unknown location {origin}")
            # Sorted by start key, a row can only overlap rows that start before it ends.
            rows = sorted(table.rows, key=lambda r: r.keys.start)
            for i, a in enumerate(rows):
                if not (0 <= a.weight_min < a.weight_max) or a.transit_days < 0 or a.price < 0:
                    raise InvalidDataset(f"rate table {service}/{origin}: invalid row {a}")
                for j in range(i + 1, len(rows)):  # indices, not a slice: a slice copies the rest each time
                    b = rows[j]
                    if b.keys.start > a.keys.end:
                        break
                    if a.overlaps(b):
                        raise InvalidDataset(f"rate table {service}/{origin}: rows overlap: {a} and {b}")
        for sku, location in self.stock:
            if sku not in self.skus or location not in self.locations:
                raise InvalidDataset(f"stock for unknown sku or location: {sku}, {location}")


def _weekdays(names: list[str]) -> frozenset[int]:
    return frozenset(WEEKDAYS.index(n) for n in names)


def _range(adapter: CountryAdapter, pair: list[str]) -> PostalRange:
    start, end = pair
    return PostalRange(adapter.encode(adapter.normalize(start)), adapter.encode(adapter.normalize(end)))


def from_json(doc: dict[str, Any]) -> Dataset:
    try:
        adapter = ADAPTERS[doc["country"]]
    except KeyError:
        raise InvalidDataset(f"no adapter for country {doc.get('country')}") from None

    tree = AreaTree()
    for a in doc["areas"]:
        tree.add(
            Area(
                id=a["id"],
                parent=a.get("parent"),
                time_zone=a.get("time_zone"),
                postal_ranges=tuple(_range(adapter, r) for r in a.get("postal_ranges", [])),
            )
        )
    tree.validate()
    holidays = Holidays(tree, [(date.fromisoformat(h["date"]), h["area"]) for h in doc.get("holidays", [])])

    locations = {}
    for loc in doc["locations"]:
        locations[loc["id"]] = Location(
            id=loc["id"],
            kind=loc["kind"],
            area=loc["area"],
            working_weekdays=_weekdays(loc["working_weekdays"]),
            cutoff=time.fromisoformat(loc["cutoff"]),
            handling_days=loc["handling_days"],
            priority=loc.get("priority", 0),
        )

    services = {}
    for s in doc["services"]:
        services[s["id"]] = Service(
            id=s["id"],
            carrier=s["carrier"],
            method=Method(s["method"]),
            working_weekdays=_weekdays(s["working_weekdays"]),
            cubic_divisor=s["cubic_divisor"],
            currency=s["currency"],
            restricted=tuple(_range(adapter, r) for r in s.get("restricted", [])),
        )

    tables = {}
    for t in doc["rate_tables"]:
        key = (t["service"], t["origin"])
        if key in tables:
            raise InvalidDataset(f"two rate tables for service {key[0]} from {key[1]}")
        tables[key] = RateTable(
            service=t["service"],
            origin=t["origin"],
            rows=tuple(
                RateRow(
                    keys=_range(adapter, [r["from"], r["to"]]),
                    weight_min=r["weight_min"],
                    weight_max=r["weight_max"],
                    price=r["price"],
                    transit_days=r["transit_days"],
                )
                for r in t["rows"]
            ),
        )

    skus = {s["id"]: Sku(s["id"], s["weight"], s["length"], s["width"], s["height"]) for s in doc["skus"]}
    stock = {(s["sku"], s["location"]): s["available"] for s in doc.get("stock", [])}

    ds = Dataset(adapter, tree, holidays, locations, services, tables, skus, stock)
    ds.validate()
    return ds
