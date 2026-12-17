"""實驗 2 的 epoch 序列：偏斜度隨時間變化的流量（每個 epoch 一份 ground truth）。

- ``zipf_schedule``：合成 Zipf，s 依階段變化，α 範圍寬（MAWI 只有 0.8–1.0）。
- ``mixed_schedule``：實驗 1b 的 Elephant/Mice 情境（``traffic.mixed.SCENARIOS``）依階段串接；離線以 ``plan_truth`` 產生，
  2b 則實際經過 Mininet 送出。
- ``pcap_epochs``：真實 trace 依固定封包數切窗。
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from traffic.mixed import SCENARIOS, plan_traffic, plan_truth
from traffic.pcap_loader import load_src_ips, split_windows
from traffic.synthetic import random_keys, zipf_counts


@dataclass
class Epoch:
    idx: int
    label: str            # 階段名稱（情境名或 zipf s）
    phase: int            # 第幾個階段（用來標出階段交界）
    keys: np.ndarray
    counts: np.ndarray


def zipf_schedule(phases: list[tuple[float, int]], n_total: int, n_items: int = 10_000, seed: int = 1) -> list[Epoch]:
    """phases = [(s, 該階段 epoch 數), ...]。同一階段內每個 epoch 重新抽樣計數，key 集合固定。"""
    out: list[Epoch] = []
    keys_all = random_keys(n_items, np.random.default_rng(seed))
    for pi, (s, n) in enumerate(phases):
        for _ in range(n):
            rng = np.random.default_rng(np.random.SeedSequence((seed, len(out))))
            c = zipf_counts(n_items, n_total, s, rng)
            nz = c > 0
            out.append(Epoch(len(out), f"zipf{s:g}", pi, keys_all[nz], c[nz]))
    return out


def mixed_schedule(phases: list[tuple[str, int]], n_total: int, seed: int = 1, pps: int = 3000) -> list[Epoch]:
    out: list[Epoch] = []
    for pi, (name, n) in enumerate(phases):
        for _ in range(n):
            plan = plan_traffic(SCENARIOS[name], pps, n_total, seed * 1000 + len(out))
            k, c = plan_truth(plan)
            out.append(Epoch(len(out), name, pi, k, c))
    return out


def pcap_epochs(path: str, window: int, max_windows: int | None = None, max_packets: int | None = None) -> list[Epoch]:
    stream = load_src_ips(path, max_packets)
    return [Epoch(i, "pcap", 0, k, c) for i, (k, c) in enumerate(split_windows(stream, window, max_windows))]


DEFAULT_ZIPF = [(0.5, 6), (1.5, 6), (2.0, 6), (1.0, 6), (0.5, 6)]
DEFAULT_MIXED = [("flat", 6), ("e50_k2", 6), ("e90_k4", 6), ("mice_zipf1", 6), ("e30_k1", 6)]
