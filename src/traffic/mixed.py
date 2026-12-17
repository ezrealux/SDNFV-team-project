"""實驗 1b 的 Elephant / Mice 混流規劃與 ground truth。

key 是 IPv4 srcAddr，所以「Elephant」要有自己的 srcIP：h1 上加 k 個別名位址 10.0.1.1..k，
每個別名各跑一條 iperf3 UDP 流（綁定該位址）到 h3；「Mice」由 h2 以 scapy 偽造大量不同的 srcIP，依 Zipf 分配封包數，送到 h4。
偏斜度由「Elephant 佔總封包的比例」與「Elephant 數量」控制，α 則是事後由 ground truth 估計，不是設定值。

ground truth 一律由 s1 各 ingress 介面的 tcpdump 擷取得到（含 iperf3 控制連線與回程封包），不信任送端的計數；
再與交換器的 `total` register 對照，兩者不同代表 BMv2 丟包，該次送包作廢。
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from traffic.pcap_loader import counts_from_stream, load_src_ips
from traffic.synthetic import int_to_ip, ip_to_int, random_keys, zipf_counts

ELEPHANT_BASE = "10.0.1."   # h1 的別名位址：10.0.1.1 .. 10.0.1.k
ELEPHANT_PORT0 = 5201
MAX_ELEPHANTS = 8
IPERF_PAYLOAD = 1000        # iperf3 -l：大封包


@dataclass(frozen=True)
class Scenario:
    name: str
    elephant_share: float  # Elephant 佔總封包數的比例（0 = 只有 Mice）
    n_elephants: int       # Elephant 流數（= h1 的別名位址數）
    mice_zipf_s: float     # Mice 的 Zipf 指數
    n_mice: int = 2000     # Mice 的 distinct srcIP 數


# 從幾乎無偏斜（全是 Mice、uniform）到由少數 Elephant 主導
SCENARIOS: dict[str, Scenario] = {s.name: s for s in [
    Scenario("flat", 0.0, 0, 0.0),
    Scenario("mice_zipf1", 0.0, 0, 1.0),
    Scenario("e30_k1", 0.3, 1, 0.5),
    Scenario("e50_k2", 0.5, 2, 0.5),
    Scenario("e70_k4", 0.7, 4, 0.5),
    Scenario("e90_k4", 0.9, 4, 1.0),
]}


@dataclass
class TrafficPlan:
    elephants: list[dict] = field(default_factory=list)  # {"ip","port","pps","bps"}
    mice: list[tuple[str, int]] = field(default_factory=list)  # (srcIP, 封包數)
    mice_pps: int = 0
    duration: int = 0
    n_total: int = 0   # 預期總封包數（Elephant 與 Mice 的標稱值，不含 iperf3 控制封包）

    @property
    def total_pps(self) -> int:
        return sum(e["pps"] for e in self.elephants) + self.mice_pps


def elephant_ips(k: int) -> list[str]:
    return [f"{ELEPHANT_BASE}{i + 1}" for i in range(k)]


def plan_traffic(sc: Scenario, total_pps: int, n_total: int, seed: int, *, max_pps: int | None = None) -> TrafficPlan:
    """依情境決定每條流的速率與 Mice 的封包分配。N 固定為 n_total，速率下調時改成拉長時間。"""
    if sc.n_elephants > MAX_ELEPHANTS:
        raise ValueError(f"最多 {MAX_ELEPHANTS} 條 Elephant")
    if (sc.elephant_share > 0) != (sc.n_elephants > 0):
        raise ValueError("elephant_share 與 n_elephants 必須同時為 0 或同時大於 0")
    if max_pps is not None and total_pps > max_pps:
        raise ValueError(f"total_pps={total_pps} 超過上限 {max_pps}（BMv2 吞吐量，見 docs/dev-env.md）")
    duration = max(1, math.ceil(n_total / total_pps))  # 無條件進位：實際速率不會超過 total_pps
    ele_total = round(sc.elephant_share * n_total)
    mice_total = n_total - ele_total

    plan = TrafficPlan(duration=duration, n_total=n_total)
    if sc.n_elephants:
        ele_pps = max(1, round(ele_total / duration / sc.n_elephants))
        plan.elephants = [{"ip": ip, "port": ELEPHANT_PORT0 + i, "pps": ele_pps,
                           "bps": ele_pps * IPERF_PAYLOAD * 8}
                          for i, ip in enumerate(elephant_ips(sc.n_elephants))]
    if mice_total > 0:
        rng = np.random.default_rng(seed)
        reserved = {ip_to_int(f"10.0.0.{i}") for i in range(1, 17)} | {ip_to_int(ip) for ip in elephant_ips(MAX_ELEPHANTS)}
        keys = [int(k) for k in random_keys(sc.n_mice + 64, rng) if int(k) not in reserved][: sc.n_mice]
        counts = zipf_counts(sc.n_mice, mice_total, sc.mice_zipf_s, rng)
        plan.mice = [(int_to_ip(k), int(c)) for k, c in zip(keys, counts) if c > 0]
        plan.mice_pps = max(1, round(mice_total / duration))
    return plan


def truth_from_captures(paths: list[str | Path]) -> tuple[np.ndarray, np.ndarray]:
    """合併多個 ingress 介面的擷取檔，得到每個 srcIP 的封包數 (keys, counts)。"""
    streams = [load_src_ips(p, use_cache=False) for p in paths]
    streams = [s for s in streams if len(s)]
    if not streams:
        return np.zeros(0, dtype=np.uint64), np.zeros(0, dtype=np.int64)
    return counts_from_stream(np.concatenate(streams))


def plan_truth(plan: TrafficPlan) -> tuple[np.ndarray, np.ndarray]:
    """由規劃還原「應該送出」的 (keys, counts)；Elephant 以標稱速率 × 時間計。
    離線（不經網路）產生與 1b/2b 相同分布的 epoch，不含 iperf3 控制封包。"""
    c = {ip_to_int(ip): n for ip, n in plan.mice}
    for e in plan.elephants:
        c[ip_to_int(e["ip"])] = e["pps"] * plan.duration
    keys = np.array(sorted(c), dtype=np.uint64)
    return keys, np.array([c[int(k)] for k in keys], dtype=np.int64)
