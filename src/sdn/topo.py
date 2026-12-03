"""單一 BMv2 switch + N 台 host 的 Mininet 拓樸，並開啟 CLI。

  python3 -m sdn.topo --hosts 4
hN 接在 s1 的 port N；fwd 表依 dst IP 轉送，ARP 以 static ARP 處理（P4 程式只轉送 IPv4）。
sketch 預設停用（d = 0），可在 CLI 外用 SketchController 設定。
"""

import argparse
from functools import partial

from mininet.cli import CLI
from mininet.log import setLogLevel
from mininet.net import Mininet
from mininet.topo import SingleSwitchTopo

from sdn.bmv2 import BMv2Switch, SketchController, ThriftCLI, compile_p4


def build(n_hosts: int = 2) -> Mininet:
    json_path = compile_p4()
    net = Mininet(topo=SingleSwitchTopo(n_hosts), switch=partial(BMv2Switch, json_path=json_path),
                  controller=None, autoSetMacs=True, autoStaticArp=True)
    net.start()
    s1 = net.get("s1")
    ctl = SketchController(ThriftCLI(s1.thrift_port))
    for i in range(1, n_hosts + 1):
        h = net.get(f"h{i}")
        h.cmd(f"ethtool -K {h.defaultIntf()} tx off rx off >/dev/null 2>&1")
        ctl.add_forward(h.IP(), s1.ports[s1.connectionsTo(h)[0][0]])
    return net


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--hosts", type=int, default=2)
    args = ap.parse_args()
    setLogLevel("info")
    net = build(args.hosts)
    try:
        CLI(net)
    finally:
        net.stop()
