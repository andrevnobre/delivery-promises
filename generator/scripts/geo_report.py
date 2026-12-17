"""#45: numbers for the data card's "Drawn areas" section.

    uv run --with h3 python generator/scripts/geo_report.py data/generated/M-7

H3 is used here only to count cells (it isn't part of the semantics, geo protocol section 2):
per resolution, cells that touch any area (union), cells fully inside one area, and the
share of boundary cells (touched but not fully inside) summed over areas. Distinct area sets
are counted over the centres of resolution-9 cells, an approximation of how many places on
the map have a distinct set of areas over them.
"""

from __future__ import annotations

import json
import sys
from collections import defaultdict
from pathlib import Path

import h3
import pyarrow.parquet as pq

M = 1_000_000


def main(d: Path) -> None:
    t = pq.read_table(d / "geo_areas.parquet").to_pylist()
    shapes = {r["id"]: h3.LatLngPoly([(la / M, ln / M) for la, ln in zip(r["lat"], r["lng"])]) for r in t}
    out: dict = {"areas": len(t), "vertices": sum(len(r["lat"]) for r in t)}
    for res in (7, 8, 9, 10):
        union: set[str] = set()
        touched = full = 0
        for s in shapes.values():
            over = h3.h3shape_to_cells_experimental(s, res, contain="overlap")
            inside = h3.h3shape_to_cells_experimental(s, res, contain="full")
            union.update(over)
            touched += len(over)
            full += len(inside)
        out[f"res{res}"] = {
            "cell_km2": round(h3.average_hexagon_area(res, "km^2"), 4),
            "cells_touched_union": len(union),
            "cells_per_area_mean": round(touched / len(shapes)),
            "boundary_share": round(1 - full / touched, 3),
        }
    sets: dict[str, set[str]] = defaultdict(set)
    for a, s in shapes.items():
        for c in h3.h3shape_to_cells(s, 9):  # cells whose centre is inside
            sets[c].add(a)
    out["distinct_area_sets_res9"] = len({frozenset(v) for v in sets.values()})
    out["cells_with_2plus_areas_res9"] = sum(1 for v in sets.values() if len(v) > 1)
    pts = pq.read_table(d / "geo_points.parquet").to_pylist()
    by_cell = sets
    covered = sum(1 for p in pts if h3.latlng_to_cell(p["lat"] / M, p["lng"] / M, 9) in by_cell)
    out["buyer_points_with_an_area_res9"] = round(covered / len(pts), 3)
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main(Path(sys.argv[1]))
