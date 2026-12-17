"""controller 端的偏斜度 α 估計。

交換器本身不回報 α；controller 看到的只有「取樣後的封包」。``SampledAlpha`` 模擬 1/k 取樣（如 sFlow／mirror 一部分封包到 controller）：
每個封包獨立以機率 rate 被取樣，所以 key i 的取樣數 ~ Binomial(a_i, rate)；再對取樣計數套 ``metrics.estimate_alpha``。
取樣會讓尾端的 count 掉到 0 或 1，α̂ 偏低（流量看起來較平），所以 rate 越低越偏；這個偏誤由 2c 量化。
"""

from __future__ import annotations

from typing import Protocol

import numpy as np

from metrics import estimate_alpha


class AlphaEstimator(Protocol):
    def estimate(self, keys: np.ndarray, counts: np.ndarray, seed: tuple[int, ...]) -> tuple[float, int]:
        """回傳 (α̂, controller 收到的取樣封包數)。keys/counts 是該 epoch 的 ground truth。"""
        ...


class TrueAlpha:
    """不取樣、直接用完整計數（上限；等於 rate = 1）。"""

    def __init__(self, k: int = 100):
        self.k = k

    def estimate(self, keys, counts, seed=()):
        return estimate_alpha(counts, self.k), int(np.sum(counts))


class SampledAlpha:
    def __init__(self, rate: float, k: int = 100, min_points: int = 10):
        if not 0 < rate <= 1:
            raise ValueError("rate must be in (0, 1]")
        self.rate, self.k, self.min_points = rate, k, min_points

    def estimate(self, keys, counts, seed=()):
        rng = np.random.default_rng(np.random.SeedSequence(seed))
        sampled = rng.binomial(np.asarray(counts, dtype=np.int64), self.rate)
        return estimate_alpha(sampled, self.k, self.min_points), int(sampled.sum())
