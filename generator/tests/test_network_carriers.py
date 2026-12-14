from promise_gen.carriers import CARRIERS, generate_carriers
from promise_gen.geography import _distance, generate_areas
from promise_gen.network import DC_SPACING_KM, generate_network
from promise_gen.sources import STATE_CEP_BLOCKS, Municipality
from promise_ref.calendar import Holidays
from promise_ref.dataset import Dataset, from_json
from promise_ref.countries.brazil import Brazil
from promise_ref.zones import build_zones


def town(code, state, lat, lon, pop, capital=False, tz="America/Sao_Paulo"):
    return Municipality(code, code, state, lat, lon, capital, tz, pop)


TOWNS = [
    town("3550308", "SP", -23.55, -46.63, 11_000_000, True),
    town("3509502", "SP", -22.90, -47.06, 1_100_000),
    town("3548708", "SP", -23.69, -46.56, 800_000),  # ~16 km from São Paulo
    town("3543402", "SP", -21.17, -47.81, 700_000),
    town("4106902", "PR", -25.43, -49.27, 1_900_000, True),
    town("4113700", "PR", -23.30, -51.17, 550_000),
    town("2927408", "BA", -12.97, -38.50, 2_400_000, True),
    town("1302603", "AM", -3.12, -60.02, 2_000_000, True, "America/Manaus"),
    town("1300144", "AM", -3.84, -62.06, 30_000, False, "America/Manaus"),
]


def build(scale="S", seed=1):
    areas = generate_areas(TOWNS, seed)
    network = generate_network(TOWNS, scale, seed)
    services, tables = generate_carriers(areas, TOWNS, network, seed)
    tree = from_json({"country": "BR", "areas": [a.to_json() for a in areas],
                      "locations": [], "services": [], "rate_tables": [], "skus": []}).tree
    ds = Dataset(Brazil(), tree, Holidays(tree), {l.id: l for l in network.locations}, services, tables, {})
    ds.validate()  # no overlapping rows, all origins exist
    return ds, network


def test_network_counts_and_dc_spacing():
    ds, net = build("S")
    kinds = [l.kind for l in net.locations]
    assert kinds.count("dc") == 3 and kinds.count("store") == 1 and kinds.count("seller") == 1
    dcs = [net.town_of[l.id] for l in net.locations if l.kind == "dc"]
    assert all(_distance(a, b) >= DC_SPACING_KM for i, a in enumerate(dcs) for b in dcs[i + 1:])
    assert dcs[0].ibge_code == "3550308"  # the most populous first


def test_deterministic():
    a, _ = build("S", seed=5)
    b, _ = build("S", seed=5)
    assert a.tables == b.tables and a.locations == b.locations


def test_rows_stay_inside_destination_states():
    ds, _ = build("S")
    for (svc, _), t in ds.tables.items():
        c = next(c for c in CARRIERS if c.id == svc)
        states = c.destinations or set(STATE_CEP_BLOCKS)
        for r in t.rows:
            assert any(a <= r.keys.start and r.keys.end <= b for uf in states for a, b in STATE_CEP_BLOCKS[uf])


def test_radius_carriers_only_reach_nearby_towns():
    ds, net = build("S")
    for (svc, origin), t in ds.tables.items():
        c = next(c for c in CARRIERS if c.id == svc)
        if c.grid != "radius":
            continue
        for r in t.rows:
            leaf = ds.tree.leaf_for_key(r.keys.start)
            here = net.town_of[origin]
            there = next(m for m in TOWNS if m.ibge_code == leaf)
            assert _distance(here, there) <= c.radius_km


def test_economy_does_not_serve_remote_interior():
    ds, _ = build("S")
    restricted = ds.services["economy"].restricted
    interior = [m for m in TOWNS if m.state in {"AM", "RR", "AP", "AC"} and not m.capital]
    for m in interior:
        start = next(a.postal_ranges for a in generate_areas(TOWNS, 1) if a.id == m.ibge_code)[0][0]
        assert any(start in r for r in restricted)


def test_farther_is_never_faster_within_a_table():
    ds, net = build("S")
    for (svc, origin), t in ds.tables.items():
        c = next(c for c in CARRIERS if c.id == svc)
        if c.fixed_days is not None:
            continue
        here = net.town_of[origin]
        by_dist = sorted(
            (_distance(here, next(m for m in TOWNS if m.ibge_code == ds.tree.leaf_for_key(r.keys.start))), r.transit_days)
            for r in t.rows if r.weight_min == 0 and ds.tree.leaf_for_key(r.keys.start)
        )
        # Allow the 1-day noise: transit never drops by more than 1 as distance grows.
        assert all(b[1] >= a[1] - 1 for a, b in zip(by_dist, by_dist[1:]))


def test_zones_build_on_generated_tables():
    ds, _ = build("S")
    assert build_zones(ds).stats["zones"] > 0
