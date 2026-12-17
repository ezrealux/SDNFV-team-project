"""流量偏斜度的估計。

``estimate_alpha``：rank-frequency 圖的斜率。對 Zipf(s)，count_r ∝ r^{-s}，所以 log count 對 log rank 的
最小平方斜率的相反數就是 s。只取前 k 名：尾端的 count 是 1、2 這類小整數，離散化會讓斜率偏平。

``top_share``：前 m 名佔 N 的比例，不依賴 Zipf 假設，用來交叉檢查 α。
"""

from __future__ import annotations

import numpy as np


def estimate_alpha(counts: np.ndarray, k: int = 100, min_points: int = 10) -> float:
    """前 k 名的 Zipf 指數估計；不足 min_points 個非零項目時回傳 nan。"""
    c = np.sort(np.asarray(counts, dtype=float))[::-1]
    c = c[c > 0][:k]
    if len(c) < min_points:
        return float("nan")
    x = np.log(np.arange(1, len(c) + 1))
    y = np.log(c)
    slope = np.polyfit(x, y, 1)[0]
    return float(-slope)


def top_share(counts: np.ndarray, m: int = 10) -> float:
    c = np.sort(np.asarray(counts, dtype=float))[::-1]
    total = c.sum()
    return float(c[:m].sum() / total) if total > 0 else float("nan")
