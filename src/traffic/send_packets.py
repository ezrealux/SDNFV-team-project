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
# 落後時不補送：被卡住後若追趕，會把積欠的封包連續送出，形成突發，BMv2 的輸入緩衝滿了就丟包；
# 這裡以「現在」為基準繼續等間隔送，寧可送得比 pps 慢，也不產生突發。
pacing = spec.get("pacing", "nocatchup")  # "catchup" 是舊行為，只用於對照實驗
t0 = t_next = last = time.perf_counter()
max_gap = send_sum = send_max = sleep_sum = oversleep_max = 0.0  # 相鄰 send 的最大間隔；send / sleep 各自花的時間
late = 0  # 落後超過 10 ms 的次數
for i, raw in enumerate(pkts):
    if gap:
        now = time.perf_counter()
        target = t0 + i * gap if pacing == "catchup" else t_next
        if target > now:
            time.sleep(target - now)
            slept = time.perf_counter() - now
            sleep_sum += slept
            oversleep_max = max(oversleep_max, slept - (target - now))
        elif now - target > 0.01:
            late += 1
        t_next = max(t_next, now) + gap
    s = time.perf_counter()
    sock.send(raw)
    now = time.perf_counter()
    send_sum += now - s
    send_max = max(send_max, now - s)
    max_gap, last = max(max_gap, now - last), now
sock.close()
if spec.get("stats"):  # 診斷資訊寫檔，不印在 stdout（呼叫端把 stdout 當封包數解析）
    json.dump({"sent": len(pkts), "elapsed": round(last - t0, 2), "max_gap": round(max_gap, 3), "late": late,
               "send_sum": round(send_sum, 2), "send_max": round(send_max, 3),
               "sleep_sum": round(sleep_sum, 2), "oversleep_max": round(oversleep_max, 3)},
              open(spec["stats"], "w"))
print(len(pkts))
