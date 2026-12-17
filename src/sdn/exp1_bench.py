"""實驗 1b 的測試台：Mininet（h1~h4 + s1/BMv2/cms.p4）上跑 iperf3 Elephant 與 scapy Mice，並擷取 ground truth。

    h1 ──┐                 ┌── h3   h1：iperf3 UDP Elephant（每條綁一個別名 srcIP 10.0.1.k）→ h3
         ├── s1 (cms.p4) ──┤        h2：scapy 偽造大量 srcIP 的 Mice → h4
    h2 ──┘                 └── h4

``MininetBench.run_pass`` 做一次送包：設定 sketch → 在 s1 各 ingress 介面開 tcpdump → 同時送 Elephant 與 Mice
→ 等 total register 穩定 → 讀回 register；回傳 ground truth（來自擷取）與 register。
擷取遺失、iperf3 失敗、或擷取的封包數與 total register 不符，都丟 ``PassFailed``（BMv2 丟包，該次送包作廢）。

需要 root、Mininet、iperf3、tcpdump，在容器內執行。模組載入時不 import mininet，測試可用 FakeBench 取代整個類別。
"""

from __future__ import annotations

import json
import re
import shutil
import signal
import subprocess
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

import traffic
from traffic.mixed import IPERF_PAYLOAD, MAX_ELEPHANTS, TrafficPlan, elephant_ips, truth_from_captures

SENDER = Path(traffic.__file__).parent / "send_packets.py"
FRAME_LEN = 100  # Mice 的 frame 長度（bytes）


class PassFailed(Exception):
    pass


@dataclass
class PassResult:
    keys: np.ndarray    # ground truth：資料流內的 distinct srcIP
    counts: np.ndarray  # ground truth：各 srcIP 的封包數（來自擷取）
    regs: np.ndarray    # 交換器 register，shape (d_rows, w)
    total: int          # 交換器 total register
    info: dict = field(default_factory=dict)


class MininetBench:
    def __init__(self, n_aliases: int = MAX_ELEPHANTS):
        from mininet.log import setLogLevel

        from sdn import topo
        from sdn.bmv2 import SketchController, ThriftCLI

        setLogLevel("warning")
        self.net = topo.build(4)
        self.h1, self.h2, self.h3, self.h4 = (self.net.get(f"h{i}") for i in range(1, 5))
        self.ctl = SketchController(ThriftCLI(self.net.get("s1").thrift_port))
        # 別名位址：封包以別名為 src 送出，h3 回程（iperf3 控制連線）也要能轉送回別名，所以 s1 要有 fwd 項、h3 要有 static ARP
        for ip in elephant_ips(n_aliases):
            self.h1.cmd(f"ip addr add {ip}/8 dev h1-eth0")
            self.ctl.add_forward(ip, 1)
            self.h3.setARP(ip, self.h1.MAC())

    def stop(self) -> None:
        self.net.stop()

    # ---- 擷取 ----
    def _start_captures(self, tmp: Path) -> list[tuple[subprocess.Popen, Path]]:
        caps = []
        for i in range(1, 5):
            f = tmp / f"s1-eth{i}.pcap"
            p = subprocess.Popen(["tcpdump", "-i", f"s1-eth{i}", "-Q", "in", "-n", "-U", "-w", str(f), "ip"],
                                 stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
            caps.append((p, f))
        time.sleep(1.5)  # 等 tcpdump 開始監聽
        return caps

    @staticmethod
    def _stop_captures(caps) -> int:
        """停止擷取，回傳 kernel 回報的遺失封包數總和。"""
        dropped = 0
        for p, _ in caps:
            if p.poll() is None:
                p.send_signal(signal.SIGINT)
            try:
                err = p.communicate(timeout=10)[1] or ""
            except subprocess.TimeoutExpired:
                p.kill()
                err = p.communicate()[1] or ""
            m = re.search(r"(\d+) packets dropped by kernel", err)
            dropped += int(m.group(1)) if m else 0
        return dropped

    def wait_total(self, timeout: float) -> int:
        """等 total register 連續兩次讀值相同（交換器處理完），或逾時。"""
        deadline = time.time() + timeout
        last = self.ctl.read_total()
        while time.time() < deadline:
            time.sleep(1.0)
            cur = self.ctl.read_total()
            if cur == last:
                return cur
            last = cur
        return last

    # ---- 一次送包 ----
    def run_pass(self, plan: TrafficPlan, w: int, family: str, hashes, wait_margin: float = 30.0) -> PassResult:
        self.ctl.reset()
        self.ctl.configure(w, family, [h.params for h in hashes])
        tmp = Path(tempfile.mkdtemp(prefix="exp1_"))
        caps = self._start_captures(tmp)
        procs: list[subprocess.Popen] = []
        info: dict = {}
        try:
            servers = [self.h3.popen(["iperf3", "-s", "-p", str(e["port"]), "-1"],
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) for e in plan.elephants]
            procs += servers
            time.sleep(1.0)  # 等 iperf3 server 開始監聽
            clients = [self.h1.popen(["iperf3", "-c", self.h3.IP(), "-B", e["ip"], "-p", str(e["port"]), "-u",
                                      "-b", str(e["bps"]), "-l", str(IPERF_PAYLOAD), "-t", str(plan.duration)],
                                     stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
                       for e in plan.elephants]
            procs += clients
            mice = None
            if plan.mice:
                spec = tmp / "mice.json"
                spec.write_text(json.dumps({
                    "iface": "h2-eth0", "dst_mac": self.h4.MAC(), "dst_ip": self.h4.IP(), "dport": 9999,
                    "frame_len": FRAME_LEN, "pps": plan.mice_pps, "pacing": "nocatchup",
                    "packets": [[ip, c] for ip, c in plan.mice]}))
                mice = self.h2.popen(["python3", str(SENDER), str(spec)], stdout=subprocess.PIPE, text=True)
                procs.append(mice)

            for e, c in zip(plan.elephants, clients):
                out = c.communicate(timeout=plan.duration + 60)[0]
                if c.returncode != 0:
                    raise PassFailed(f"iperf3 client {e['ip']} 失敗 (rc={c.returncode}): {out[-300:]}")
            if mice is not None:
                sent = int(mice.communicate(timeout=plan.duration + 120)[0].strip() or 0)
                if sent != sum(c for _, c in plan.mice):
                    raise PassFailed(f"Mice 只送出 {sent}/{sum(c for _, c in plan.mice)}")
            total = self.wait_total(wait_margin)
        finally:
            for p in procs:
                if p.poll() is None:
                    p.kill()
            dropped = self._stop_captures(caps)
            try:
                keys, counts = truth_from_captures([f for _, f in caps])
            finally:
                shutil.rmtree(tmp, ignore_errors=True)

        N = int(counts.sum())
        info.update({"capture_dropped": dropped, "total_register": total, "truth_N": N})
        if dropped:
            raise PassFailed(f"tcpdump 遺失 {dropped} 個封包，ground truth 不可信 {info}")
        if total != N:
            raise PassFailed(f"switch total={total} 與擷取的封包數 {N} 不同（BMv2 丟包或尚未處理完） {info}")
        return PassResult(keys, counts, self.ctl.read_counts(w, len(hashes)), total, info)
