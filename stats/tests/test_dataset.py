import numpy as np
import pyarrow.compute as pc
import pyarrow.parquet as pq
import pytest

from promise_stats.dataset import check, write_statistical
from promise_stats.estimators import BackOff
from promise_stats.history import dataset_dir, load

SRC = dataset_dir("S", 7)
pytestmark = pytest.mark.skipif(not (SRC / "delivery_history.parquet").exists(), reason="needs S-7")


def test_statistical_dataset_tiles_and_matches(tmp_path):
    h = load("S", 7)
    fit = np.arange(len(h))
    est = BackOff(q=0.85, n_min=5)
    est.fit(h, fit)
    dst = tmp_path / "S-7-stat"
    m = write_statistical(SRC, dst, h, est, "test")
    assert check(dst, h, est, fit) == 0
    a, b = pq.read_table(SRC / "rate_rows.parquet"), pq.read_table(dst / "rate_rows.parquet")
    width = lambda t: pc.sum(pc.add(pc.subtract(t["key_end"], t["key_start"]), 1)).as_py()  # noqa: E731
    assert width(a) == width(b)  # same keys covered, nothing overlaps or goes missing
    assert b.num_rows >= a.num_rows == m["counts"]["rate_rows"] - (b.num_rows - a.num_rows)
    assert (dst / "stock.parquet").is_symlink()
    assert m["promise"]["kind"] == "statistical"
