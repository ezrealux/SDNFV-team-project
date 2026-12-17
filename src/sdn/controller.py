"""實驗 2 的 adaptive sketch sizing controller（不依賴 Mininet；2a 離線與 2b 閉環共用同一份邏輯）。

每個 epoch 結束時：``observe(keys, counts)`` 取得該 epoch 的取樣計數 → α̂ → 查 slack 表 → 決定**下一個** epoch 的寬度 ``w``。
也就是 controller 永遠晚一個 epoch 反應；偏斜度突變後的第一個 epoch 仍用舊的 w（2c 量化這段暴露期）。

下發（actuation）：w 只能在 epoch 邊界改，因為 p4/cms.p4 以 index = hash mod w 寫 register，改 w 會讓舊計數失效；
所以每個 epoch 開始時先 ``SketchController.reset()`` 再 ``configure(w, …)``。2b 由測試台的 ``run_pass`` 做這兩步。

README 原先寫 Ryu：Ryu 是 OpenFlow controller，管不到 BMv2 的 register，所以這裡 controller 是純 Python，
經 thrift（``SketchController``）控制資料平面。
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from adaptive.alpha import AlphaEstimator
from adaptive.policy import WidthPolicy


@dataclass
class Decision:
    epoch: int
    alpha_hat: float
    w_next: int
    sampled_pkts: int


class AdaptiveController:
    def __init__(self, policy: WidthPolicy, estimator: AlphaEstimator, seed: int = 0):
        self.policy, self.estimator, self.seed = policy, estimator, seed
        self.epoch = 0
        self.log: list[Decision] = []

    @property
    def w(self) -> int:
        """目前要下發（給下一個 epoch 用）的寬度；尚未觀察任何 epoch 時是靜態的 ⌈e/ε⌉。"""
        return self.policy.w

    def observe(self, keys: np.ndarray, counts: np.ndarray) -> Decision:
        a, n = self.estimator.estimate(keys, counts, (self.seed, self.epoch))
        w = self.policy.update(a)
        dec = Decision(self.epoch, a if not math.isnan(a) else math.nan, w, n)
        self.log.append(dec)
        self.epoch += 1
        return dec


class StaticController:
    """對照組：固定 w = ⌈e/ε⌉，不取樣。"""

    def __init__(self, eps: float):
        self.w = math.ceil(math.e / eps)
        self.epoch = 0

    def observe(self, keys, counts) -> Decision:
        self.epoch += 1
        return Decision(self.epoch - 1, math.nan, self.w, 0)
