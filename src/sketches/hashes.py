"""Hash families for Count-Min Sketch rows.

每個 family 提供 ``sample(w, rng) -> HashFn``；HashFn 接受 uint32 key 陣列（IPv4 位址的整數值），
回傳 [0, w) 的 bucket 陣列，並在 ``h.params`` 帶出參數（讓 P4 switch 用同一組參數）。全部以 numpy 向量化。

- ``PairwiseFamily``：論文假設的 pairwise-independent family，h(x) = ((a·x + b) mod p) mod w。
  對應 p4/cms.p4 的 hash_mode = 0。
- ``Crc32SaltedFamily``：硬體常見做法，h(x) = crc32(seed ‖ x) mod w（seed、x 皆 32-bit big-endian）。
  對應 p4/cms.p4 的 hash_mode = 1（BMv2 HashAlgorithm.crc32）。
- ``ModuloFamily``：反例，h(x) = x mod w（無隨機性）。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Protocol

import numpy as np

HashFn = Callable[[np.ndarray], np.ndarray]

# 2^32 + 15：大於 2^32 的最小質數，確保 p 大於 key universe（IPv4 共 2^32 個值）
PRIME_P = 4294967311


class HashFamily(Protocol):
    name: str

    def sample(self, w: int, rng: np.random.Generator) -> HashFn: ...


def _as_u64(keys) -> np.ndarray:
    return np.asarray(keys, dtype=np.uint64)


# ---------------------------------------------------------------------------
# Pairwise-independent: ((a x + b) mod p) mod w
# ---------------------------------------------------------------------------
def _mulmod_p(a: int, x: np.ndarray) -> np.ndarray:
    """(a * x) mod p，a < p、x < 2^32；把 x 拆成兩個 16-bit 避免 uint64 溢位（與 P4 實作相同的拆法）。"""
    p = np.uint64(PRIME_P)
    a = np.uint64(a)
    x_hi = x >> np.uint64(16)
    x_lo = x & np.uint64(0xFFFF)
    hi = (a * x_hi) % p  # < 2^33 * 2^16
    return ((hi << np.uint64(16)) + a * x_lo) % p  # < 2^49 + 2^49


def pairwise_hash(keys, a: int, b: int, w: int) -> np.ndarray:
    x = _as_u64(keys)
    return ((_mulmod_p(a, x) + np.uint64(b)) % np.uint64(PRIME_P)) % np.uint64(w)


@dataclass
class PairwiseFamily:
    name: str = "pairwise"

    def sample(self, w: int, rng: np.random.Generator) -> HashFn:
        return self.fixed(w, int(rng.integers(1, PRIME_P)), int(rng.integers(0, PRIME_P)))

    def fixed(self, w: int, a: int, b: int) -> HashFn:
        def h(keys):
            return pairwise_hash(keys, a, b, w)

        h.params = {"a": a, "b": b}  # type: ignore[attr-defined]
        return h


# ---------------------------------------------------------------------------
# Salted CRC32: crc32(seed || x) mod w
# ---------------------------------------------------------------------------
def _crc32_table() -> np.ndarray:
    poly = 0xEDB88320  # CRC-32 (IEEE 802.3), reflected
    table = np.zeros(256, dtype=np.uint32)
    for i in range(256):
        c = i
        for _ in range(8):
            c = (c >> 1) ^ poly if c & 1 else c >> 1
        table[i] = c
    return table


_CRC_TABLE = _crc32_table()


def crc32_salted(keys, seed: int) -> np.ndarray:
    """crc32(seed.to_bytes(4,'big') + key.to_bytes(4,'big'))，與 zlib.crc32 相同，向量化。"""
    x = _as_u64(keys).astype(np.uint32)
    crc = np.full(x.shape, 0xFFFFFFFF, dtype=np.uint32)
    for word in (np.full(x.shape, seed & 0xFFFFFFFF, dtype=np.uint32), x):
        for shift in (24, 16, 8, 0):
            byte = (word >> np.uint32(shift)) & np.uint32(0xFF)
            crc = _CRC_TABLE[(crc ^ byte) & np.uint32(0xFF)] ^ (crc >> np.uint32(8))
    return crc ^ np.uint32(0xFFFFFFFF)


@dataclass
class Crc32SaltedFamily:
    name: str = "crc32_salted"

    def sample(self, w: int, rng: np.random.Generator) -> HashFn:
        return self.fixed(w, int(rng.integers(0, 1 << 32)))

    def fixed(self, w: int, seed: int) -> HashFn:
        def h(keys):
            return crc32_salted(keys, seed).astype(np.uint64) % np.uint64(w)

        h.params = {"seed": seed}  # type: ignore[attr-defined]
        return h


# ---------------------------------------------------------------------------
# Counter-example: x mod w
# ---------------------------------------------------------------------------
@dataclass
class ModuloFamily:
    name: str = "modulo"

    def sample(self, w: int, rng: np.random.Generator) -> HashFn:
        def h(keys):
            return _as_u64(keys) % np.uint64(w)

        h.params = {}  # type: ignore[attr-defined]
        return h


FAMILIES: dict[str, HashFamily] = {
    "pairwise": PairwiseFamily(),
    "crc32_salted": Crc32SaltedFamily(),
    "modulo": ModuloFamily(),
}
