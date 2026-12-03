"""BMv2 (simple_switch) 與 Mininet 的整合，以及 p4/cms.p4 的控制平面。

- ``compile_p4``          : p4c-bm2-ss 編譯成 BMv2 JSON
- ``BMv2Switch``          : Mininet Switch，啟動 simple_switch 並把 Mininet 介面接成 BMv2 port
- ``ThriftCLI``           : 包裝 simple_switch_CLI（thrift）
- ``SketchController``    : 設定 sketch 參數（w、d、hash 參數）、讀 register、歸零
"""

from __future__ import annotations

import re
import socket
import subprocess
import time
from pathlib import Path
from typing import Sequence

import numpy as np
from mininet.node import Switch

REPO = Path(__file__).resolve().parents[2]
P4_SRC = REPO / "p4" / "cms.p4"
BUILD = REPO / "build"

# 需與 p4/cms.p4 一致
D_MAX = 8
W_MAX = 8192
HASH_MODES = {"pairwise": 0, "crc32_salted": 1}
COUNT_MODES = {"packets": 0, "bytes": 1}


def compile_p4(src: Path = P4_SRC, out: Path | None = None) -> Path:
    out = out or BUILD / (src.stem + ".json")
    out.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["p4c-bm2-ss", "--std", "p4-16", "-o", str(out), str(src)], check=True)
    return out


def _wait_port(port: int, timeout: float = 10.0) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        with socket.socket() as s:
            if s.connect_ex(("127.0.0.1", port)) == 0:
                return
        time.sleep(0.1)
    raise TimeoutError(f"thrift port {port} not up after {timeout}s")


class BMv2Switch(Switch):
    """在 root namespace 執行 simple_switch；Mininet 的 s1-ethN 對應 BMv2 port N。"""

    next_thrift_port = 9090

    def __init__(self, name, json_path: str | Path, thrift_port: int | None = None,
                 log_file: str | None = None, **kw):
        super().__init__(name, **kw)
        self.json_path = str(json_path)
        if thrift_port is None:
            thrift_port = BMv2Switch.next_thrift_port
            BMv2Switch.next_thrift_port += 1
        self.thrift_port = thrift_port
        self.log_file = log_file
        self.proc: subprocess.Popen | None = None

    def start(self, controllers):
        args = ["simple_switch", "--device-id", str(self.dpid and int(self.dpid, 16) or 0),
                "--thrift-port", str(self.thrift_port)]
        for port, intf in self.intfs.items():
            if intf.name != "lo":
                args += ["-i", f"{port}@{intf.name}"]
        if self.log_file:
            args += ["--log-file", self.log_file, "--log-flush"]
        args.append(self.json_path)
        self.proc = subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
        _wait_port(self.thrift_port)

    def stop(self, deleteIntfs=True):
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        super().stop(deleteIntfs)


class ThriftCLI:
    def __init__(self, thrift_port: int = 9090):
        self.port = thrift_port

    def run(self, commands: Sequence[str]) -> str:
        out = subprocess.run(["simple_switch_CLI", "--thrift-port", str(self.port)],
                             input="\n".join(commands) + "\n", text=True,
                             capture_output=True, check=True).stdout
        if "Error" in out or "Invalid" in out:
            raise RuntimeError(f"simple_switch_CLI error:\n{out}")
        return out

    def register_read(self, name: str) -> np.ndarray:
        out = self.run([f"register_read {name}"])
        m = re.search(rf"{re.escape(name)}=\s*([0-9,\s]+)", out)
        if not m:
            raise RuntimeError(f"cannot parse register_read output:\n{out}")
        return np.array([int(v) for v in m.group(1).replace(",", " ").split()], dtype=np.int64)


class SketchController:
    """p4/cms.p4 的控制平面。"""

    def __init__(self, cli: ThriftCLI, prefix: str = "MyIngress"):
        self.cli = cli
        self.p = prefix

    def add_forward(self, dst_ip: str, out_port: int) -> None:
        self.cli.run([f"table_add {self.p}.fwd {self.p}.set_egress {dst_ip} => {out_port}"])

    def reset(self) -> None:
        regs = [f"row{j}" for j in range(D_MAX)] + ["total"]
        self.cli.run([f"register_reset {self.p}.{r}" for r in regs])

    def configure(self, w: int, hash_mode: str, row_params: Sequence[dict],
                  count_mode: str = "packets") -> None:
        """row_params：每列一個 dict，pairwise 用 {"a","b"}，crc32_salted 用 {"seed"}（即 HashFn.params）。"""
        d = len(row_params)
        if not 1 <= w <= W_MAX:
            raise ValueError(f"w must be in [1, {W_MAX}]")
        if not 1 <= d <= D_MAX:
            raise ValueError(f"d must be in [1, {D_MAX}]")
        cmds = [f"register_write {self.p}.cfg 1 0"]  # 先停用，避免設定到一半時更新
        for j, prm in enumerate(row_params):
            if hash_mode == "pairwise":
                cmds += [f"register_write {self.p}.hash_a {j} {prm['a']}",
                         f"register_write {self.p}.hash_b {j} {prm['b']}"]
            elif hash_mode == "crc32_salted":
                cmds.append(f"register_write {self.p}.hash_seed {j} {prm['seed']}")
            else:
                raise ValueError(hash_mode)
        cmds += [f"register_write {self.p}.cfg 0 {w}",
                 f"register_write {self.p}.cfg 2 {HASH_MODES[hash_mode]}",
                 f"register_write {self.p}.cfg 3 {COUNT_MODES[count_mode]}",
                 f"register_write {self.p}.cfg 1 {d}"]
        self.cli.run(cmds)

    def read_counts(self, w: int, d: int) -> np.ndarray:
        """shape (d, w) 的 count 陣列。"""
        return np.stack([self.cli.register_read(f"{self.p}.row{j}")[:w] for j in range(d)])

    def read_total(self) -> int:
        return int(self.cli.register_read(f"{self.p}.total")[0])
