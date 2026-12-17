"""讀真實封包 trace（CAIDA / MAWI pcap），轉成與 synthetic.py 相同的 (keys, counts)。

key 與 p4/cms.p4 一致：IPv4 srcAddr（uint32）。只處理 IPv4，其他封包略過。

- ``load_src_ips``  : pcap（可 .gz）→ 每個封包的 srcIP（uint32 陣列）；用 RawPcapReader 直接取位元組，比逐封包 dissect 快
- ``split_windows`` : 依「封包數」切成不重疊的時間窗，每窗回傳 (keys, counts)
- ``cache_path``    : 解析結果快取成 .npy，大 trace 只需解析一次

支援的 link type：Ethernet（1，含單層 802.1Q VLAN）、raw IP（101、228、12，MAWI 常見）、Linux cooked（113）。
"""

from __future__ import annotations

import struct
from pathlib import Path
from typing import Iterator

import numpy as np
from scapy.utils import RawPcapReader

LINKTYPE_ETHERNET = 1
LINKTYPE_RAW_IP = {12, 101, 228}
LINKTYPE_LINUX_SLL = 113


def _src_ip(raw: bytes, linktype: int) -> int | None:
    """回傳 IPv4 srcAddr；非 IPv4 或封包太短時回傳 None。"""
    if linktype == LINKTYPE_ETHERNET:
        off = 12
        ethertype = raw[off:off + 2]
        if ethertype == b"\x81\x00":  # 802.1Q
            off += 4
            ethertype = raw[off:off + 2]
        if ethertype != b"\x08\x00":
            return None
        ip = off + 2
    elif linktype == LINKTYPE_LINUX_SLL:
        if raw[14:16] != b"\x08\x00":
            return None
        ip = 16
    elif linktype in LINKTYPE_RAW_IP:
        ip = 0
    else:
        raise ValueError(f"unsupported pcap link type {linktype}")
    if len(raw) < ip + 20 or raw[ip] >> 4 != 4:
        return None
    return struct.unpack_from("!I", raw, ip + 12)[0]


def cache_path(pcap: str | Path, max_packets: int | None) -> Path:
    p = Path(pcap)
    tag = "all" if max_packets is None else str(max_packets)
    return p.with_name(f"{p.name}.srcip.{tag}.npy")


def load_src_ips(pcap: str | Path, max_packets: int | None = None, use_cache: bool = True) -> np.ndarray:
    """讀 pcap，回傳每個 IPv4 封包的 srcIP（uint32），順序同封包順序。max_packets 限制「IPv4 封包」數。"""
    cp = cache_path(pcap, max_packets)
    if use_cache and cp.exists() and cp.stat().st_mtime >= Path(pcap).stat().st_mtime:
        return np.load(cp)
    out: list[int] = []
    reader = RawPcapReader(str(pcap))
    try:
        linktype = reader.linktype
        for raw, _meta in reader:
            ip = _src_ip(raw, linktype)
            if ip is None:
                continue
            out.append(ip)
            if max_packets is not None and len(out) >= max_packets:
                break
    finally:
        reader.close()
    arr = np.asarray(out, dtype=np.uint32)
    if use_cache:
        try:
            np.save(cp, arr)
        except OSError:  # 唯讀目錄：不快取
            pass
    return arr


def counts_from_stream(stream: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """逐封包串流 → (distinct keys, counts)，keys 為 uint64（與 synthetic 一致）。"""
    keys, counts = np.unique(stream, return_counts=True)
    return keys.astype(np.uint64), counts.astype(np.int64)


def split_windows(stream: np.ndarray, window_packets: int, max_windows: int | None = None
                  ) -> Iterator[tuple[np.ndarray, np.ndarray]]:
    """依封包數切窗；最後不足一窗的部分丟棄，讓每窗的 N 相同（誤差 /N 才可比較）。"""
    n = len(stream) // window_packets
    if max_windows is not None:
        n = min(n, max_windows)
    for i in range(n):
        yield counts_from_stream(stream[i * window_packets:(i + 1) * window_packets])
