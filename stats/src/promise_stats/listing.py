"""Listing effect (accuracy protocol, section 4): the same queries answered with both tables.

Reads the oracle's expected answers for a dataset and for its statistical variant,
over the benchmark's correctness queries. Uses the queries with no filter, where
`tier_counts` covers the whole category at that postal code and moment.
"""

from __future__ import annotations

import json
from pathlib import Path


def _answers(path: Path) -> dict[int, dict]:
    out = {}
    for line in path.read_text().splitlines():
        r = json.loads(line)
        if r.get("status") == 200:
            out[r["id"]] = r["body"]
    return out


def _tier(item: dict) -> int:
    """Best tier, with "not deliverable" (null) after every tier."""
    t = item.get("best_tier")
    return 11 if t is None else t


def listing_effect(workloads: Path, variant: Path) -> dict:
    queries = {}
    for line in (workloads / "correctness.jsonl").read_text().splitlines():
        q = json.loads(line)
        queries[q["id"]] = q["query"]
    det, stat = _answers(workloads / "expected.jsonl"), _answers(variant / "expected.jsonl")
    unfiltered = [i for i, q in queries.items() if "max_tier" not in q and "methods" not in q and i in det and i in stat]
    deliverable = up_to_2_det = up_to_2_stat = 0
    pairs = changed = slower = 0
    for i in unfiltered:
        a, b = det[i], stat[i]
        deliverable += sum(a["tier_counts"])
        up_to_2_det += sum(a["tier_counts"][:3])
        up_to_2_stat += sum(b["tier_counts"][:3])
        tb = {it["sku"]: _tier(it) for it in b["page"]}
        for it in a["page"]:
            if it["sku"] in tb:
                pairs += 1
                changed += tb[it["sku"]] != _tier(it)
                slower += tb[it["sku"]] > _tier(it)
    return {
        "queries": len(unfiltered),
        "deliverable_skus": deliverable,
        "up_to_2_days_table": up_to_2_det / deliverable,
        "up_to_2_days_statistical": up_to_2_stat / deliverable,
        "left_up_to_2_days": (up_to_2_det - up_to_2_stat) / max(up_to_2_det, 1),
        "page_pairs": pairs,
        "tier_changed": changed / max(pairs, 1),
        "tier_slower": slower / max(pairs, 1),
    }
