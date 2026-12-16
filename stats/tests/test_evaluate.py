import numpy as np
import pytest

from promise_stats.evaluate import Split, evaluate, tuning_split
from promise_stats.history import History, dataset_dir, load

D = lambda s: np.datetime64(s, "D")  # noqa: E731


def tiny(actual_days, offsets_area=None):
    """Two shipments a day apart, one service working Mon–Fri, a municipal holiday on Thu 2027-01-07 in area 1."""
    n = len(actual_days)
    h = History(
        services=["svc"],
        same_day=np.array([False]),
        masks=["1111100"],
        origins=["o"],
        areas=["a0", "a1"],
        states=["S"],
        state_of_area=np.array([0, 0]),
        national=np.array([D("2027-01-01")]),
        holiday_codes=np.array([1 * 2**20 + int(D("2027-01-07").astype(np.int64))]),
        service=np.zeros(n, np.int32),
        origin=np.zeros(n, np.int32),
        area=np.array(offsets_area if offsets_area is not None else [i % 2 for i in range(n)], np.int32),
        key=np.zeros(n, np.int64),
        dispatch=np.full(n, D("2027-01-04")),  # Monday
        month=np.ones(n, np.int64),
        promised_days=np.full(n, 3),
        promised_date=np.empty(n, "datetime64[D]"),
        actual_days=np.array(actual_days),
        actual_date=np.empty(n, "datetime64[D]"),
    )
    idx = np.arange(n)
    h.promised_date = h.deliver(idx, h.promised_days)
    h.actual_date = h.deliver(idx, h.actual_days)
    return h


def test_deliver_moves_off_destination_holiday():
    h = tiny([3, 3])
    # Mon + 3 working days = Thu; area 1 has a holiday on Thu, so Fri.
    assert h.promised_date.tolist() == [D("2027-01-07"), D("2027-01-08")]
    # Weekends are skipped: Mon + 5 = next Mon.
    assert h.deliver(np.array([0]), np.array([5]))[0] == D("2027-01-11")


def test_evaluate_on_time_and_length():
    h = tiny([3, 3, 4, 6], offsets_area=[0, 0, 0, 0])
    split = Split(fit=np.array([], int), eval=np.arange(4), name="t")
    r = evaluate(h, split, np.zeros(4, int))
    assert r.on_time == 0.5  # 3, 3 on time; 4, 6 late
    assert r.promise_days == 3.0  # Mon → Thu
    assert r.lateness["0"] == 0.5 and r.lateness["+1"] == 0.25 and r.lateness["≥ +3"] == 0.25  # 6 days → next Tue, +5
    r = evaluate(h, split, np.ones(4, int))
    assert r.on_time == 0.75 and r.promise_days == 4.0
    assert r.by_density == {"0": (4, 0.75, 4.0)}


def test_offset_respects_floor():
    h = tiny([1, 1], offsets_area=[0, 0])
    split = Split(fit=np.array([], int), eval=np.arange(2), name="t")
    r = evaluate(h, split, np.array([-10, -10]))
    assert r.transit_days == 1.0


def test_seed_42_only_when_final():
    with pytest.raises(ValueError):
        load("S", 42)
    with pytest.raises(ValueError):
        load("S", 7, final=True)


needs_s7 = pytest.mark.skipif(not (dataset_dir("S", 7) / "delivery_history.parquet").exists(), reason="needs S-7")


@needs_s7
def test_replay_reproduces_history():
    h = load("S", 7)
    idx = np.arange(len(h))
    assert (h.deliver(idx, h.promised_days) == h.promised_date).all()
    assert (h.deliver(idx, h.actual_days) == h.actual_date).all()
    assert h.month.max() == 4  # tuning never loads May


@needs_s7
def test_table_baseline_matches_history():
    h = load("S", 7)
    split = tuning_split(h)
    r = evaluate(h, split, np.zeros(len(split.eval), int))
    expected = (h.actual_date[split.eval] <= h.promised_date[split.eval]).mean()
    assert r.on_time == pytest.approx(expected)
