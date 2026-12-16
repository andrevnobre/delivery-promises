import numpy as np

from promise_stats.estimators import BackOff, Global, Shrinkage, quantile_bin, LO, BINS
from promise_stats.history import History


def hist_with(offsets_by_area):
    """One service, one origin, one state; areas with given offsets (actual − promised)."""
    area = np.concatenate([np.full(len(o), a) for a, o in enumerate(offsets_by_area)]).astype(np.int32)
    off = np.concatenate(offsets_by_area)
    n = len(off)
    z = np.zeros(n, np.int32)
    return History(
        services=["svc"], same_day=np.array([False]), masks=["1111100"], origins=["o"],
        areas=[f"a{i}" for i in range(len(offsets_by_area))], states=["S"],
        state_of_area=np.zeros(len(offsets_by_area), np.int64),
        national=np.array([], "datetime64[D]"), holiday_codes=np.array([-1], np.int64),
        service=z, origin=z, area=area, key=np.zeros(n, np.int64),
        dispatch=np.full(n, np.datetime64("2027-01-04")), month=np.ones(n, np.int64),
        promised_days=np.full(n, 5), promised_date=np.empty(n, "datetime64[D]"),
        actual_days=5 + off, actual_date=np.empty(n, "datetime64[D]"),
    )


def predict(est, h, areas):
    est.fit(h, np.arange(len(h)))
    a = np.array(areas, np.int32)
    return est.predict(h, np.zeros(len(a), np.int32), np.zeros(len(a), np.int32), a).tolist()


def test_quantile_bin():
    hist = np.zeros((1, BINS))
    hist[0, [0 - LO, 1 - LO, 2 - LO]] = [8, 1, 1]
    assert quantile_bin(hist, 0.8).tolist() == [0]
    assert quantile_bin(hist, 0.9).tolist() == [1]
    assert quantile_bin(hist, 1.0).tolist() == [2]


def test_offsets_are_clipped():
    h = hist_with([np.array([40, 40])])
    assert predict(Global(q=0.5), h, [0]) == [12]


def test_backoff_uses_finest_level_with_enough_data():
    # Area 0: 20 shipments all +2. Area 1: 2 shipments at 0. Pooled 90% quantile is +2.
    h = hist_with([np.full(20, 2), np.zeros(2, int)])
    assert predict(BackOff(q=0.9, n_min=10), h, [0, 1]) == [2, 2]
    assert predict(BackOff(q=0.9, n_min=2), h, [0, 1]) == [2, 0]
    # A municipality with no history backs off too.
    h2 = hist_with([np.full(20, 2), np.zeros(2, int), np.array([], int)])
    assert predict(BackOff(q=0.9, n_min=2), h2, [2]) == [2]


def test_shrinkage_between_group_and_parent():
    h = hist_with([np.full(20, 2), np.zeros(2, int)])
    assert predict(Shrinkage(q=0.5, k=1e-9), h, [1]) == [0]  # no pull: its own data
    assert predict(Shrinkage(q=0.5, k=1e9), h, [1]) == [2]  # all pull: the parent's
    assert predict(Shrinkage(q=0.5, k=1), h, [1]) == [0]  # (2 + 1·p) / 3: two-thirds at 0
