"""P4 / BMv2 smoke test（需要 root 與 Mininet，在容器內以 `just smoke` 執行；檔名不以 test_ 開頭，pytest 不會收集）。

拓樸：h1 ── s1 (BMv2, p4/cms.p4) ── h2；h1 以 scapy 送出 Zipf 分佈、不同 src IP 的 UDP 封包。
每個情境都檢查：
  1. switch 收到的封包數 == 送出數（total register）
  2. BMv2 register == Python golden model（bit-exact）
  3. 由 switch register 算出的 point query 滿足 â_i ≥ a_i
情境涵蓋兩種 hash、bytes 計數，以及不重新編譯、在執行期改變 w。
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
import time
from functools import partial
from pathlib import Path

import numpy as np
from mininet.log import setLogLevel
from mininet.net import Mininet
from mininet.topo import SingleSwitchTopo

import traffic
from sdn.bmv2 import BMv2Switch, SketchController, ThriftCLI, compile_p4
from sketches import FAMILIES, CountMinSketch
from traffic.synthetic import int_to_ip, random_keys, zipf_counts

PASS, FAIL = "\033[32mPASS\033[0m", "\033[31mFAIL\033[0m"
results: list[bool] = []
FRAME_LEN = 100

SCENARIOS = [
    # (hash_mode, w, d, count_mode)
    ("pairwise", 272, 5, "packets"),
    ("crc32_salted", 272, 5, "packets"),
    ("pairwise", 1000, 3, "bytes"),       # 執行期換 w、d，不重新編譯
    ("crc32_salted", 64, 8, "packets"),
]


def check(name: str, ok: bool, detail: str = "") -> None:
    results.append(ok)
    print(f"  [{PASS if ok else FAIL}] {name}" + (f"  ({detail})" if detail else ""))


def wait_total(ctl: SketchController, expect: int, timeout: float) -> int:
    deadline = time.time() + timeout
    got = ctl.read_total()
    while got < expect and time.time() < deadline:
        time.sleep(0.5)
        got = ctl.read_total()
    return got


def run_scenario(h1, h2, ctl, rng, hash_mode, w, d, count_mode, n_keys, n_pkts, pps):
    print(f"== {hash_mode}, w={w}, d={d}, count={count_mode} ==")
    fam = FAMILIES[hash_mode]
    hashes = [fam.sample(w, rng) for _ in range(d)]
    ctl.reset()
    ctl.configure(w, hash_mode, [h.params for h in hashes], count_mode)

    keys = random_keys(n_keys, rng)
    counts = zipf_counts(n_keys, n_pkts, 1.1, rng)
    spec = {"iface": "h1-eth0", "dst_mac": h2.MAC(), "dst_ip": h2.IP(), "dport": 9999,
            "frame_len": FRAME_LEN, "pps": pps,
            "packets": [[int_to_ip(k), int(c)] for k, c in zip(keys, counts) if c > 0]}
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
        json.dump(spec, f)
    t0 = time.time()
    sent = int(h1.cmd(f"python3 {Path(traffic.__file__).parent / 'send_packets.py'} {f.name}").strip())
    unit = 1 if count_mode == "packets" else FRAME_LEN
    total = wait_total(ctl, sent * unit, timeout=30)
    print(f"     sent {sent} pkts from {len(spec['packets'])} src IPs in {time.time() - t0:.1f}s")

    check("switch counted every packet (total register)", total == sent * unit,
          f"total={total}, expected={sent * unit}")

    got = ctl.read_counts(w, d)
    golden = CountMinSketch(w, hashes)
    golden.update(keys, counts * unit)
    diff = int(np.abs(got - golden.count).sum())
    check("BMv2 registers == Python golden model (bit-exact)", diff == 0, f"L1 diff {diff}")

    rows = np.arange(d)[:, None]
    est = got[rows, golden.buckets(keys)].min(axis=0)
    check("point query from switch never underestimates", bool(np.all(est >= counts * unit)))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--keys", type=int, default=300)
    ap.add_argument("--packets", type=int, default=3000)
    ap.add_argument("--pps", type=int, default=2000, help="sender rate limit (0 = unlimited)")
    ap.add_argument("--seed", type=int, default=0)
    args = ap.parse_args()
    rng = np.random.default_rng(args.seed)
    setLogLevel("warning")

    print("compiling p4/cms.p4 ...")
    json_path = compile_p4()

    net = Mininet(topo=SingleSwitchTopo(2), switch=partial(BMv2Switch, json_path=json_path),
                  controller=None, autoSetMacs=True)
    net.start()
    try:
        h1, h2 = net.get("h1", "h2")
        for h in (h1, h2):
            h.cmd(f"ethtool -K {h.defaultIntf()} tx off rx off >/dev/null 2>&1")
        ctl = SketchController(ThriftCLI(net.get("s1").thrift_port))
        ctl.add_forward(h1.IP(), 1)
        ctl.add_forward(h2.IP(), 2)
        for sc in SCENARIOS:
            run_scenario(h1, h2, ctl, rng, *sc, args.keys, args.packets, args.pps)
    finally:
        net.stop()

    print(f"\n{sum(results)}/{len(results)} checks passed")
    sys.exit(0 if all(results) else 1)


if __name__ == "__main__":
    main()
