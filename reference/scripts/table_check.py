"""Promise table vs oracle on a generated dataset, with layer sizes: uv run python scripts/table_check.py M 5000"""
import json, random, sys, time
from datetime import datetime, timedelta
from pathlib import Path
from promise_ref.parquet import load_parquet
from promise_ref.table import PromiseTable
from promise_ref.oracle import promise
sc = sys.argv[1]
ds = load_parquet(Path(__file__).resolve().parents[2] / "data" / "generated" / f"{sc}-42")
t = time.time(); tb = PromiseTable.build(ds); build_s = time.time() - t
rng = random.Random(7)
leaves = [a for a in ds.tree.areas.values() if a.postal_ranges]

stocked = sorted({s for (s, _), q in ds.stock.items() if q > 0})
start = datetime.fromisoformat("2027-03-08T08:00:00-03:00")
bad = 0; n = int(sys.argv[2])
for _ in range(n):
    r = rng.choice(rng.choice(leaves).postal_ranges); key = rng.randint(r.start, r.end)
    now = start + timedelta(minutes=rng.randrange(7 * 1440))
    sku = rng.choice(stocked)
    if tb.promise(sku, key, now) != promise(ds, sku, f"{key:08d}", now):
        bad += 1
t = time.time(); sz = tb.sizes(); sizes_s = time.time() - t
print(json.dumps({"scale": sc, "checked": n, "mismatches": bad, "build_s": round(build_s, 1), "sizes_s": round(sizes_s, 1), **sz}))
