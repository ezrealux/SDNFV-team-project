"""由 α̂ 決定 sketch 寬度 w 的策略（實驗 2）。

靜態做法：w = ⌈e/ε⌉（Theorem 1 的最壞情況）。實驗 1 量到的 ``slack_q99`` = (99% 分位誤差)/(εN) 通常 < 1，
所以 w 可以縮成 ``w_static × slack(α̂, ε) × safety``：誤差大致與 1/w 成正比，故寬度乘上 slack 後 99% 分位誤差約為 εN / safety。
這是經驗規則，**不再有 Theorem 1 的最壞情況保證**；2a/2c 以 ε 違反率量化它的代價。

``SlackTable``：由實驗 1 的 CSV（α、ε、slack_q99）建立。同一個 α 箱內取各資料點的**最大值**（包絡線）而不是平均，
並且在 ±alpha_margin 內的所有箱子再取最大值，以涵蓋 α̂ 的估計誤差；ε 取最接近的一組。
``WidthPolicy``：查表 → 乘 safety → 取整到 quantum 的倍數 → 限制在 [w_min, w_static]；
遲滯：要放大（w 變大）立刻照辦，要縮小需連續 ``hold`` 個 epoch 都建議縮小，且縮到這幾次建議的最大值。
"""

from __future__ import annotations

import csv
import math
from pathlib import Path

import numpy as np


class SlackTable:
    def __init__(self, alpha: np.ndarray, eps: np.ndarray, slack: np.ndarray, bin_width: float = 0.25,
                 alpha_margin: float = 0.0):
        ok = np.isfinite(alpha) & np.isfinite(slack)
        self.alpha, self.eps, self.slack = alpha[ok], eps[ok], slack[ok]
        self.bin_width, self.alpha_margin = bin_width, alpha_margin
        if not len(self.alpha):
            raise ValueError("slack 表是空的")
        self.eps_values = np.unique(self.eps)
        self._cache: dict[tuple[float, float], float] = {}

    @classmethod
    def from_csv(cls, path: str | Path, sources: tuple[str, ...] | None = None, **kw) -> "SlackTable":
        a, e, s = [], [], []
        with open(path) as f:
            for r in csv.DictReader(f):
                if sources and not r["source"].startswith(sources):
                    continue
                a.append(float(r["alpha"]))
                e.append(float(r["eps"]))
                s.append(float(r["slack_q99"]))
        return cls(np.array(a), np.array(e), np.array(s), **kw)

    def _nearest_eps(self, eps: float) -> float:
        return float(self.eps_values[np.argmin(np.abs(np.log(self.eps_values) - math.log(eps)))])

    def slack_at(self, alpha: float, eps: float) -> float:
        """α̂ 對應的 slack 上界；α̂ 是 nan 或表中沒有任何資料時回傳 1.0（不縮小）。"""
        if math.isnan(alpha):
            return 1.0
        e = self._nearest_eps(eps)
        key = (round(alpha, 6), e)
        if key in self._cache:
            return self._cache[key]
        m = self.alpha_margin + self.bin_width / 2
        sel = (self.eps == e) & (np.abs(self.alpha - alpha) <= m)
        if not sel.any():  # 超出表的範圍：用最近的資料點
            sub = np.where(self.eps == e)[0]
            sel = np.zeros(len(self.alpha), dtype=bool)
            sel[sub[np.argmin(np.abs(self.alpha[sub] - alpha))]] = True
        v = float(min(1.0, self.slack[sel].max()))
        self._cache[key] = v
        return v


class WidthPolicy:
    def __init__(self, eps: float, table: SlackTable | None, safety: float = 1.5, w_min: int = 16, quantum: int = 8,
                 hold: int = 2, w_cap: int = 8192):
        self.eps, self.table, self.safety = eps, table, safety
        self.w_min, self.quantum, self.hold = w_min, quantum, hold
        self.w_static = math.ceil(math.e / eps)
        if self.w_static > w_cap:
            raise ValueError(f"⌈e/ε⌉ = {self.w_static} 超過交換器的 W_MAX = {w_cap}")
        self.w = self.w_static
        self._down: list[int] = []

    def propose(self, alpha_hat: float) -> int:
        if self.table is None or math.isnan(alpha_hat):
            return self.w_static
        raw = self.w_static * self.table.slack_at(alpha_hat, self.eps) * self.safety
        w = self.quantum * math.ceil(raw / self.quantum)
        return int(min(self.w_static, max(self.w_min, w)))

    def update(self, alpha_hat: float) -> int:
        """吃進這個 epoch 的 α̂，回傳下個 epoch 要用的 w。"""
        p = self.propose(alpha_hat)
        if p >= self.w:          # 放大（或不變）：立刻
            self.w, self._down = p, []
        else:                    # 縮小：連續 hold 次建議縮小才動，且縮到最近 hold 次建議的最大值
            self._down.append(p)
            if len(self._down) >= self.hold:
                self.w = max(self._down[-self.hold:])
                self._down = []
        return self.w
