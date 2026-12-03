"""資料流產生器。回傳 (keys, counts)：distinct key（uint32 IPv4 整數）與其真實頻率 a_i。"""

from __future__ import annotations

import numpy as np


def ip_to_int(ip: str) -> int:
    a, b, c, d = (int(x) for x in ip.split("."))
    return (a << 24) | (b << 16) | (c << 8) | d


def int_to_ip(x: int) -> str:
    return ".".join(str((int(x) >> s) & 0xFF) for s in (24, 16, 8, 0))


def random_keys(n: int, rng: np.random.Generator) -> np.ndarray:
    """n 個不重複的隨機 IPv4 位址（10.0.0.0/8 內）。"""
    base = ip_to_int("10.0.0.0")
    offs = rng.choice(1 << 24, size=n, replace=False)
    return (base + offs).astype(np.uint64)


def contiguous_keys(n: int, start: str = "10.0.0.1") -> np.ndarray:
    """連續 IP，對 x mod w 這類弱 hash 不利。"""
    return (ip_to_int(start) + np.arange(n)).astype(np.uint64)


def zipf_counts(n: int, total: int, s: float, rng: np.random.Generator) -> np.ndarray:
    """n 個 item 依 Zipf(s) 分配 total 次出現（多項分佈抽樣），s=0 即 uniform。"""
    p = 1.0 / np.arange(1, n + 1) ** s
    p /= p.sum()
    return rng.multinomial(total, p).astype(np.int64)


def expand_stream(keys: np.ndarray, counts: np.ndarray, rng: np.random.Generator) -> np.ndarray:
    """把 (key, count) 展開成打亂順序的逐封包串流。"""
    stream = np.repeat(keys, counts)
    rng.shuffle(stream)
    return stream
