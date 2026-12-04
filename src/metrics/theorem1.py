"""Theorem 1 重現實驗的統計量（設計見 docs/theorem1-design.md）。

符號：N = ‖a‖₁，X_{i,j} = count[j, h_j(i)] − a_i（第 j 列對 item i 的高估量）。
一個深度 d 的 sketch 的誤差為 min_{j<d} X_{i,j}。

各列 hash 獨立同分布，所以先抽一批「列」算出 X，再把不重疊的 d 列組成一個 sketch，
不必為每個 d 重新抽 hash。``row_errors`` 與直接用 ``CountMinSketch`` 的結果相同（見 tests/test_metrics.py）。
"""

from __future__ import annotations

import math
from typing import Sequence

import numpy as np

from sketches.hashes import HashFn

Z95 = 1.959963984540054
INV_E = 1 / math.e

# (â−a)/(εN) 的直方圖邊界：[0, 1e-4)、log 等距到 1e2、[1e2, ∞)
HIST_EDGES = np.concatenate([[0.0], np.logspace(-4, 2, 241)])


def wilson(k: int, n: int, z: float = Z95) -> tuple[float, float]:
    """二項比例 k/n 的 Wilson score interval。"""
    if n == 0:
        return math.nan, math.nan
    p = k / n
    den = 1 + z * z / n
    center = (p + z * z / (2 * n)) / den
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / den
    lo = 0.0 if k == 0 else max(0.0, center - half)
    hi = 1.0 if k == n else min(1.0, center + half)
    return lo, hi


def mean_ci(x, z: float = Z95) -> tuple[float, float, float]:
    """獨立樣本平均值與常態近似 CI。"""
    x = np.asarray(x, dtype=float)
    m = float(x.mean())
    if len(x) < 2:
        return m, math.nan, math.nan
    se = float(x.std(ddof=1)) / math.sqrt(len(x))
    return m, m - z * se, m + z * se


def row_errors(hashes: Sequence[HashFn], w: int, keys: np.ndarray, counts: np.ndarray) -> np.ndarray:
    """每個 hash 當作一列 sketch，回傳 X，shape (len(hashes), len(keys))。

    keys 同時是資料流的 distinct key 與 query 集合；counts = 0 的 key 是不在資料流中的 query。
    """
    counts = np.asarray(counts, dtype=np.int64)
    weights = counts.astype(np.float64)  # bincount 的 weights 是 float；整數 < 2^53 時仍精確
    out = np.empty((len(hashes), len(keys)), dtype=np.int64)
    for j, h in enumerate(hashes):
        b = h(keys).astype(np.intp)
        row = np.bincount(b, weights=weights, minlength=w).astype(np.int64)
        out[j] = row[b] - counts
    return out


def hist_quantile(hist: np.ndarray, q: float, edges: np.ndarray = HIST_EDGES) -> float:
    """由直方圖取 q 分位數，回傳所在 bin 的上界（保守估計）；落在 overflow bin 時回傳 inf。"""
    cum = np.cumsum(hist)
    i = int(np.searchsorted(cum, q * cum[-1], side="left"))
    return float(edges[i + 1]) if i + 1 < len(edges) else math.inf


class Theorem1Accumulator:
    """分批累積 X，最後對每個 d 輸出一列統計。

    ``add(X)``：X shape (T, d_max, Q)，T 個 trial，每個 trial 用 d_max 列（互不重疊）。
    """

    def __init__(self, counts: np.ndarray, eps: float, w: int, d_max: int):
        counts = np.asarray(counts, dtype=np.int64)
        self.N = int(counts.sum())
        self.eps, self.w, self.d_max = eps, w, d_max
        self.thr = eps * self.N
        self.Q = len(counts)
        # C2 的分母 ‖a_{−i}‖₁ / w
        self.c2_den = (self.N - counts).astype(float) / w
        self.c2_ok = self.c2_den > 0

        self.row_ratio: list[np.ndarray] = []  # 每列：mean_i X_ij / (‖a_{−i}‖₁/w)
        self.row_fail: list[np.ndarray] = []   # 每列：fraction of i with X_ij > εN
        self.c1 = np.zeros(d_max, dtype=np.int64)
        self.trial_fail = [[] for _ in range(d_max)]  # 每個 trial 的失敗比例
        self.item_fail = np.zeros((d_max, self.Q), dtype=np.int64)
        self.err_max = np.zeros(d_max, dtype=np.int64)
        self.hist = np.zeros((d_max, len(HIST_EDGES)), dtype=np.int64)
        self.R = 0

    def add(self, X: np.ndarray) -> None:
        T = X.shape[0]
        rows = X.reshape(-1, self.Q)
        self.row_ratio.append((rows[:, self.c2_ok] / self.c2_den[self.c2_ok]).mean(axis=1))
        self.row_fail.append((rows > self.thr).mean(axis=1))

        E = X[:, 0, :].copy()
        for d in range(1, self.d_max + 1):
            if d > 1:
                np.minimum(E, X[:, d - 1, :], out=E)
            k = d - 1
            fail = E > self.thr
            self.c1[k] += int((E < 0).sum())
            self.trial_fail[k].append(fail.mean(axis=1))
            self.item_fail[k] += fail.sum(axis=0)
            self.err_max[k] = max(self.err_max[k], int(E.max()))
            norm = E.ravel() / self.thr
            idx = np.searchsorted(HIST_EDGES, norm, side="right") - 1
            self.hist[k] += np.bincount(idx, minlength=len(HIST_EDGES))
        self.R += T

    def summary(self, z_pass: float = Z95) -> list[dict]:
        """CI 欄位一律是 95%；pass_* 用 z_pass（呼叫端可傳入 Bonferroni 校正後的 z）判定。

        C2 在 pairwise 下理論上取等號（E[X] = ‖a_{−i}‖₁/w），以 95% 做多次檢定必然有少數組「略高於 1」。
        """
        row_ratio = np.concatenate(self.row_ratio)
        row_fail = np.concatenate(self.row_fail)
        c2, c2_lo, c2_hi = mean_ci(row_ratio)
        c3, c3_lo, c3_hi = mean_ci(row_fail)
        c2_lo_p = mean_ci(row_ratio, z_pass)[1]
        c3_lo_p = mean_ci(row_fail, z_pass)[1]
        out = []
        for k in range(self.d_max):
            d = k + 1
            delta = math.exp(-d)
            g = np.concatenate(self.trial_fail[k])
            c4, c4_lo, c4_hi = mean_ci(g)
            c4_lo_p = mean_ci(g, z_pass)[1]
            if not np.any(g):  # 完全沒失敗：以單一 item 在 R 次 trial 中 0 次失敗的 Wilson 上界為保守上界
                c4_lo, c4_hi, c4_lo_p = 0.0, wilson(0, self.R)[1], 0.0
            worst = int(self.item_fail[k].max())
            q = {f"err_q{int(p * 100)}": hist_quantile(self.hist[k], p) * self.eps for p in (0.5, 0.9, 0.99)}
            out.append({
                "eps": self.eps, "w": self.w, "d": d, "delta": delta,
                "R": self.R, "Q": self.Q, "N": self.N,
                "c1_violations": int(self.c1[k]),
                "c2_mean_ratio": c2, "c2_ci_lo": c2_lo, "c2_ci_hi": c2_hi,
                "c3_row_fail": c3, "c3_ci_lo": c3_lo, "c3_ci_hi": c3_hi,
                "c4_fail": c4, "c4_ci_lo": c4_lo, "c4_ci_hi": c4_hi,
                "c4_worst_item": worst / self.R, "c4_worst_ci_hi": wilson(worst, self.R)[1],
                "c5_pred": c3 ** d,
                # 誤差 /N（由直方圖取 bin 上界，約 6% 解析度）
                **q,
                "err_q1md": hist_quantile(self.hist[k], 1 - delta) * self.eps,
                "err_max": self.err_max[k] / self.N,
                "pass_c1": bool(self.c1[k] == 0),
                "z_pass": z_pass,
                "pass_c2": bool(c2_lo_p <= 1),
                "pass_c3": bool(c3_lo_p <= INV_E),
                "pass_c4": bool(c4_lo_p <= delta),
            })
        return out
