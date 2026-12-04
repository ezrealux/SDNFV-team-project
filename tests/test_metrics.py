import math

import numpy as np

from metrics import HIST_EDGES, Theorem1Accumulator, hist_quantile, row_errors, wilson
from sketches import FAMILIES, CountMinSketch
from traffic.synthetic import random_keys, zipf_counts


def test_wilson_known_values():
    lo, hi = wilson(0, 100)
    assert lo == 0 and math.isclose(hi, 0.0370, abs_tol=1e-3)
    lo, hi = wilson(50, 100)
    assert math.isclose(lo, 0.4038, abs_tol=1e-3) and math.isclose(hi, 0.5962, abs_tol=1e-3)


def test_row_errors_match_count_min_sketch():
    """把 row 組成 sketch 的結果，必須和直接用 CountMinSketch 一模一樣。"""
    rng = np.random.default_rng(0)
    keys = random_keys(600, rng)
    counts = np.concatenate([zipf_counts(500, 20_000, 1.0, rng), np.zeros(100, dtype=np.int64)])
    for family in FAMILIES.values():
        hashes = [family.sample(97, rng) for _ in range(4)]
        X = row_errors(hashes, 97, keys, counts)
        cms = CountMinSketch(97, hashes)
        cms.update(keys, counts)
        assert np.array_equal(X.min(axis=0), cms.query(keys) - counts)


def test_accumulator_counts_failures():
    counts = np.array([10, 0, 0], dtype=np.int64)  # N = 10, ε = 0.5 → 門檻 5
    acc = Theorem1Accumulator(counts, eps=0.5, w=6, d_max=2)
    X = np.array([[[0, 6, 0], [0, 9, 9]],    # trial 0：d=1 item1 失敗；d=2 item1 失敗
                  [[0, 6, 6], [0, 0, 4]]])   # trial 1：d=1 item1,2 失敗；d=2 都沒失敗
    acc.add(X)
    s = acc.summary()
    assert s[0]["c4_fail"] == np.mean([1 / 3, 2 / 3]) and s[1]["c4_fail"] == np.mean([1 / 3, 0])
    assert s[0]["c4_worst_item"] == 1.0
    assert s[0]["c3_row_fail"] == np.mean([1 / 3, 2 / 3, 2 / 3, 0])
    assert all(r["c1_violations"] == 0 for r in s)


def test_hist_quantile():
    hist = np.zeros(len(HIST_EDGES), dtype=np.int64)
    hist[0], hist[10] = 90, 10
    assert hist_quantile(hist, 0.5) == HIST_EDGES[1]
    assert hist_quantile(hist, 0.95) == HIST_EDGES[11]
