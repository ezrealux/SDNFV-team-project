"""在 Mininet host 內以 scapy 送出 UDP 封包。

spec (JSON): {"iface", "dst_mac", "dst_ip", "dport", "frame_len", "pps", "packets": [[src_ip, count], ...]}
frame_len : 補 payload 讓每個 Ethernet frame 固定長度（bytes 模式的 ground truth = count × frame_len）
pps       : 0 表示不限速；BMv2 很慢，送太快會在 switch 前被丟掉
"""

import json
import random
import sys
import time

from scapy.all import IP, UDP, Ether, Raw, conf

spec = json.load(open(sys.argv[1]))
frame_len = spec.get("frame_len", 100)
pps = spec.get("pps", 0)

pkts = []
for src, cnt in spec["packets"]:
    p = Ether(dst=spec["dst_mac"]) / IP(src=src, dst=spec["dst_ip"]) / UDP(sport=12345, dport=spec["dport"])
    p = p / Raw(b"\x00" * max(0, frame_len - len(p)))
    raw = bytes(p)
    pkts += [raw] * cnt
random.Random(0).shuffle(pkts)

conf.verb = 0
sock = conf.L2socket(iface=spec["iface"])
gap = 1.0 / pps if pps else 0.0
t0 = time.perf_counter()
for i, raw in enumerate(pkts):
    if gap:
        delay = t0 + i * gap - time.perf_counter()
        if delay > 0:
            time.sleep(delay)
    sock.send(raw)
sock.close()
print(len(pkts))
