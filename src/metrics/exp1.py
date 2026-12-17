"""實驗 1 的誤差與 Heavy Hitter 統計；1a（離線模擬）與 1b（BMv2 交換器）共用，確保兩邊的數字可直接比較。

用法：``begin_dataset(q_counts, n_present)`` 登記一份資料集（query 集合的真實頻率；前 n_present 個是資料流內的 key，
其餘 count = 0 的是不在資料流內、用來量誤報的 key），再用 ``add_trials(E)`` 餵入該資料集上的若干 trial，
E[t, i] = (â_i − a_i)，已對 d 列取最小值。可對多份資料集（如 1b 的多次送包）累積，最後 ``summary()``。
"""

from __future__ import annotations

import math

import numpy as np

from .skew import estimate_alpha, top_share
from .theorem1 import HIST_EDGES, hist_quantile


class ErrorHHAccumulator:
    def __init__(self, eps: float, phis: list[float]):
        self.eps, self.phis = eps, list(phis)
        self.hist = np.zeros(len(HIST_EDGES), dtype=np.int64)
        self.trials = 0
        self.c1 = 0
        self.err_norm_sum = 0.0   # Σ over trials、present key 的 E/N
        self.err_norm_max = 0.0
        self.n_present_trials = 0  # Σ trials × n_present
        self.prec = {p: [] for p in phis}
        self.rec = {p: [] for p in phis}
        self.datasets: list[dict] = []
        self._cur: dict | None = None

    def begin_dataset(self, q_counts: np.ndarray, n_present: int) -> None:
        q = np.asarray(q_counts, dtype=np.int64)
        present = q[:n_present]
        N = int(q.sum())
        self._cur = {
            "q": q, "n_present": n_present, "N": N, "thr": self.eps * N,
            "mask": np.arange(len(q)) < n_present,
            "alpha": estimate_alpha(present), "top10": top_share(present, 10),
            "n_hh": {p: int((q >= p * N).sum()) for p in self.phis},
        }
        self.datasets.append(self._cur)

    def add_trials(self, E: np.ndarray) -> None:
        c = self._cur
        if c is None:
            raise RuntimeError("先呼叫 begin_dataset")
        E = np.asarray(E)
        self.trials += E.shape[0]
        self.c1 += int((E < 0).sum())
        Ep = E[:, c["mask"]]
        self.err_norm_sum += float(Ep.sum()) / c["N"]
        self.err_norm_max = max(self.err_norm_max, int(Ep.max()) / c["N"])
        self.n_present_trials += Ep.shape[0] * c["n_present"]
        idx = np.searchsorted(HIST_EDGES, Ep.ravel() / c["thr"], side="right") - 1
        self.hist += np.bincount(idx, minlength=len(HIST_EDGES))
        est = c["q"] + E
        for p in self.phis:
            pred = est >= p * c["N"]
            true = c["q"] >= p * c["N"]
            tp = (pred & true).sum(axis=1)
            npred = pred.sum(axis=1)
            self.prec[p] += [t / n for t, n in zip(tp, npred) if n > 0]
            ntrue = int(true.sum())
            if ntrue:
                self.rec[p] += list(tp / ntrue)

    def summary(self) -> dict:
        eps = self.eps
        ds = self.datasets
        row = {
            "N": int(round(np.mean([c["N"] for c in ds]))),
            "n_distinct": int(round(np.mean([c["n_present"] for c in ds]))),
            "alpha": float(np.nanmean([c["alpha"] for c in ds])) if not all(math.isnan(c["alpha"]) for c in ds) else math.nan,
            "top10_share": float(np.mean([c["top10"] for c in ds])),
            "c1_violations": self.c1,
            "err_mean": self.err_norm_sum / self.n_present_trials,
            "err_q50": hist_quantile(self.hist, 0.5) * eps,
            "err_q90": hist_quantile(self.hist, 0.9) * eps,
            "err_q99": hist_quantile(self.hist, 0.99) * eps,
            "err_max": self.err_norm_max,
        }
        row["slack_q99"] = row["err_q99"] / eps  # 99% 分位誤差佔 εN 的比例；< 1 代表實際誤差小於 bound
        for p in self.phis:
            row[f"hh_n_{p}"] = float(np.mean([c["n_hh"][p] for c in ds]))
            row[f"hh_prec_{p}"] = float(np.mean(self.prec[p])) if self.prec[p] else math.nan
            row[f"hh_rec_{p}"] = float(np.mean(self.rec[p])) if self.rec[p] else math.nan
        return row
