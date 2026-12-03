"""Count-Min Sketch (Cormode & Muthukrishnan 2005), cash-register / non-negative case."""

from __future__ import annotations

import math
from typing import Sequence

import numpy as np

from .hashes import HashFamily, HashFn


def dims_from_eps_delta(eps: float, delta: float) -> tuple[int, int]:
    """論文 §3.1：w = ⌈e/ε⌉, d = ⌈ln(1/δ)⌉。"""
    if not (0 < eps and 0 < delta < 1):
        raise ValueError("need eps > 0 and 0 < delta < 1")
    return math.ceil(math.e / eps), math.ceil(math.log(1 / delta))


class CountMinSketch:
    def __init__(self, w: int, hashes: Sequence[HashFn], dtype=np.int64):
        self.w = w
        self.d = len(hashes)
        self.hashes = list(hashes)
        self.count = np.zeros((self.d, w), dtype=dtype)

    @classmethod
    def from_family(cls, family: HashFamily, w: int, d: int, rng: np.random.Generator, **kw):
        return cls(w, [family.sample(w, rng) for _ in range(d)], **kw)

    @classmethod
    def from_eps_delta(cls, family: HashFamily, eps: float, delta: float, rng, **kw):
        w, d = dims_from_eps_delta(eps, delta)
        return cls.from_family(family, w, d, rng, **kw)

    def update(self, keys, counts=1) -> None:
        """批次 update：count[j, h_j(i_t)] += c_t。keys 可重複（逐封包串流）。"""
        keys = np.asarray(keys)
        counts = np.broadcast_to(np.asarray(counts, dtype=self.count.dtype), keys.shape)
        if np.any(counts < 0):
            raise ValueError("Theorem 1 assumes the non-negative (cash-register) case")
        for j, h in enumerate(self.hashes):
            np.add.at(self.count[j], h(keys).astype(np.intp), counts)

    def buckets(self, keys) -> np.ndarray:
        """shape (d, len(keys)) 的 bucket index。"""
        keys = np.asarray(keys)
        return np.stack([h(keys).astype(np.intp) for h in self.hashes])

    def query(self, keys) -> np.ndarray:
        """Point query：â_i = min_j count[j, h_j(i)]。"""
        b = self.buckets(keys)
        rows = np.arange(self.d)[:, None]
        return self.count[rows, b].min(axis=0)
