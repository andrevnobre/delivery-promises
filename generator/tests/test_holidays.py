from datetime import date

from promise_gen.holidays import easter, generate_holidays, national
from promise_gen.sources import Municipality


def test_easter():
    assert easter(2027) == date(2027, 3, 28)
    assert easter(2026) == date(2026, 4, 5)
    assert easter(2025) == date(2025, 4, 20)


def test_national_includes_good_friday():
    days = national(2027)
    assert date(2027, 3, 26) in days and date(2027, 11, 20) in days and len(days) == 10


def test_municipal_holidays_do_not_repeat_national_ones_and_are_deterministic():
    towns = [Municipality(f"35{i:05d}", "x", "SP", 0, 0, i == 0, "America/Sao_Paulo", 1000 * (i + 1)) for i in range(200)]
    a = generate_holidays(towns, ["SP"], 2027, seed=3)
    assert a == generate_holidays(towns, ["SP"], 2027, seed=3)
    nat = set(national(2027))
    assert all(d not in nat for d, area in a if area != "BR")
    per_town = {}
    for d, area in a:
        per_town.setdefault(area, set()).add(d)
    # Spread: almost every town ends up with its own holiday set.
    sets = [frozenset(v) for k, v in per_town.items() if k.startswith("35")]
    assert len(set(sets)) > 0.9 * len(sets)
