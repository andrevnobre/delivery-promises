import numpy as np
import pytest

from promise_stats.ceiling import _distribution
from promise_stats.estimators import LO, quantile_bin


def test_distribution_sums_to_one_and_shifts_with_bias():
    d0 = _distribution(0, 0.1, False)
    assert d0.sum() == pytest.approx(1)
    d2 = _distribution(2, 0.1, False)
    assert np.allclose(d2[2:-1], d0[:-3])  # the last bin holds the clipped tail


def test_quantiles_without_late_tail():
    d = _distribution(0, 0.0, False)
    assert d[-1 - LO] == pytest.approx(0.10) and d[0 - LO] == pytest.approx(0.82)
    assert quantile_bin(d[None], 0.90).tolist() == [0]
    assert quantile_bin(d[None], 0.95).tolist() == [1]
    # Remote: +1 with probability 0.3 moves the 90% quantile up.
    assert quantile_bin(_distribution(0, 0.0, True)[None], 0.90).tolist() == [1]
