import base64, json, random, time, urllib.request
from pyroaring import BitMap

OS = "http://127.0.0.1:19300"
N = 1_000_000

def req(method, path, body=None, ndjson=False):
    data = None
    if body is not None:
        data = body.encode() if isinstance(body, str) else json.dumps(body).encode()
    r = urllib.request.Request(OS + path, data=data, method=method,
        headers={"Content-Type": "application/x-ndjson" if ndjson else "application/json"})
    try:
        with urllib.request.urlopen(r, timeout=300) as f:
            return json.loads(f.read())
    except urllib.error.HTTPError as e:
        return {"http_error": e.code, "body": e.read().decode()[:800]}


# --- index and inline bitmap filter (proto.py) ---
rng = random.Random(7)
req("DELETE", "/items")
print(req("PUT", "/items", {"settings": {"number_of_shards": 1, "number_of_replicas": 0, "refresh_interval": "-1"},
    "mappings": {"properties": {"sku": {"type": "integer"}, "rank": {"type": "integer"}, "q": {"type": "keyword"}}}}))
# Synthetic result sets: "all" matches everything; q-10k / q-100k scattered sets.
s10k = set(rng.sample(range(N), 10_000)); s100k = set(rng.sample(range(N), 100_000))
t = time.time()
for start in range(0, N, 50_000):
    lines = []
    for i in range(start, start + 50_000):
        q = ["all"] + (["q-10k"] if i in s10k else []) + (["q-100k"] if i in s100k else [])
        lines.append('{"index":{"_id":"%d"}}' % i)
        lines.append(json.dumps({"sku": i, "rank": i, "q": q}))
    r = req("POST", "/items/_bulk", "\n".join(lines) + "\n", ndjson=True)
    assert not r.get("errors"), str(r)[:500]
req("POST", "/items/_refresh"); req("POST", "/items/_forcemerge?max_num_segments=1")
print("indexed", round(time.time() - t, 1), "s")

def search(term, bm, size=48, track=True):
    b64 = base64.b64encode(bm.serialize()).decode()
    body = {"size": size, "track_total_hits": track, "sort": [{"rank": "asc"}], "_source": False,
            "docvalue_fields": ["sku"],
            "query": {"bool": {"filter": [{"term": {"q": term}},
                {"terms": {"sku": [b64], "value_type": "bitmap"}}]}}}
    payload = json.dumps(body)
    t = time.perf_counter(); r = req("POST", "/items/_search", payload); dt = time.perf_counter() - t
    return r, dt, len(payload)

for elig_n in [1_000, 50_000, 270_000, 900_000]:
    bm = BitMap(rng.sample(range(N), elig_n))
    for term, members in [("q-10k", s10k), ("q-100k", s100k), ("all", None)]:
        times = []
        for _ in range(7):
            r, dt, nbytes = search(term, bm)
            times.append(dt)
        if "http_error" in r:
            print(r); raise SystemExit
        got = [h["fields"]["sku"][0] for h in r["hits"]["hits"]]
        want_set = bm if members is None else (bm & BitMap(members))
        want = list(want_set)[:48]
        ok = got == want and r["hits"]["total"]["value"] == len(want_set)
        times.sort()
        print(f"eligible {elig_n:>7} query {term:<7} total {r['hits']['total']['value']:>7} ok={ok} "
              f"bitmap {nbytes/1024:7.1f} KB  median {times[3]*1000:6.1f} ms  max {times[-1]*1000:6.1f} ms")
