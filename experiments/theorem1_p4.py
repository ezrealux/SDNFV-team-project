"""在 BMv2 交換器（p4/cms.p4）上重現 CM Sketch Theorem 1。

    just exp-theorem1-p4 -R 500                 # 預設：pairwise / crc32_salted × adversarial × ε = 0.01
    just exp-theorem1-p4 -R 4 --eps 0.1 --out results/csv_p4_test    # 小規模驗證

和 experiments/theorem1.py 的差別只在「X 從哪來」：這裡讓資料流真的經過交換器的 sketch，
再從暫存器讀回計數。每個 trial 的流程：

  1. 用和 Python 版相同的 seed / 取樣順序抽 hash 參數，經 thrift 寫入交換器（不需重新編譯）
  2. reset 暫存器，從 h1 把固定的資料流送過 s1
  3. 等 total 暫存器 == N，讀回 count[j][·]
  4. 守門檢查：total 等於送出數，且暫存器與 Python golden model 逐位元相同；不符就降速重跑
  5. X[j, i] = count[j, h_j(i)] − a_i，餵給和 Python 版相同的 Theorem1Accumulator

一次送包用滿 8 列（cms.p4 的 D_MAX），以 d 列為一個 trial，所以一次送包得到 8 // d 個獨立 trial
（各列的 hash 都是獨立抽的，列 0..d-1 與列 d..2d-1 與分開兩次送包等價）。

輸出：<out>/theorem1.csv、theorem1_hist.csv（格式同 Python 版，visualization/theorem1.py 可直接讀）、
p4_meta.csv（重跑次數、最終速率等），以及 <out>/raw/<設定>/passNNNNN.npy（每次送包的原始 X，用於中斷續跑）。
需要 root 與 Mininet，在容器內以 just 執行。
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import subprocess
import sys
import tempfile
import time
from functools import partial
from pathlib import Path
from statistics import NormalDist

import numpy as np

REPO = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(REPO / "src"), str(REPO / "experiments")]
from seeds import BASE_SEED, with_seed, write_run_info  # noqa: E402

import theorem1 as sim  # noqa: E402  (experiments/theorem1.py：資料集、seed、CSV 格式都共用)
import traffic  # noqa: E402
from metrics import Theorem1Accumulator  # noqa: E402
from sdn.bmv2 import D_MAX as ROWS, W_MAX, BMv2Switch, SketchController, ThriftCLI, compile_p4  # noqa: E402
from sketches import FAMILIES, CountMinSketch  # noqa: E402
from traffic.synthetic import int_to_ip  # noqa: E402

P4_FAMILIES = ["pairwise", "crc32_salted"]  # cms.p4 只實作這兩種（沒有 modulo）
SENDER = Path(traffic.__file__).parent / "send_packets.py"
FRAME_LEN = 100
MIN_PPS = 100


class PassFailed(Exception):
    pass


class Bench:
    """Mininet 拓樸 h1 ── s1(BMv2, cms.p4) ── h2 與 sketch 控制器。"""

    def __init__(self):
        from mininet.log import setLogLevel
        from mininet.net import Mininet
        from mininet.topo import SingleSwitchTopo

        setLogLevel("warning")
        print("compiling p4/cms.p4 ...", flush=True)
        json_path = compile_p4()
        self.net = Mininet(topo=SingleSwitchTopo(2), switch=partial(BMv2Switch, json_path=json_path),
                           controller=None, autoSetMacs=True)
        self.net.start()
        self.h1, self.h2 = self.net.get("h1", "h2")
        for h in (self.h1, self.h2):
            h.cmd(f"ethtool -K {h.defaultIntf()} tx off rx off >/dev/null 2>&1")
        self.ctl = SketchController(ThriftCLI(self.net.get("s1").thrift_port))
        self.ctl.add_forward(self.h1.IP(), 1)
        self.ctl.add_forward(self.h2.IP(), 2)
        self.pacing = "nocatchup"  # 送包排程；"catchup" 是舊行為，只用於對照實驗
        self.last_stats = None

    def stop(self):
        self.net.stop()

    def link_stats(self) -> str:
        """沿途四個介面的封包／丟包計數（失敗時用來判斷封包是在哪一段不見的）。"""
        def one(txt: str, label: str) -> str:
            st = json.loads(txt)[0]["stats64"]
            return f"{label}: rx={st['rx']['packets']} rx_drop={st['rx']['dropped']} tx={st['tx']['packets']} tx_drop={st['tx']['dropped']}"
        root = lambda ifname: subprocess.run(["ip", "-j", "-s", "link", "show", ifname], capture_output=True, text=True).stdout
        try:
            return "; ".join([one(self.h1.cmd("ip -j -s link show h1-eth0"), "h1-eth0"), one(root("s1-eth1"), "s1-eth1"),
                              one(root("s1-eth2"), "s1-eth2"), one(self.h2.cmd("ip -j -s link show h2-eth0"), "h2-eth0")])
        except Exception as e:  # 診斷用，不能讓它掩蓋原本的錯誤
            return f"(link stats unavailable: {e})"

    def wait_total(self, expect: int, timeout: float) -> int:
        deadline = time.time() + timeout
        got = self.ctl.read_total()
        while got < expect and time.time() < deadline:
            time.sleep(0.5)
            got = self.ctl.read_total()
        return got

    def run_pass(self, family: str, w: int, hashes, keys, counts, spec_path: Path, pps: int,
                 margin: float = 15.0) -> np.ndarray:
        """送一次資料流，回傳 X，shape (len(hashes), len(keys))；守門檢查不過就丟 PassFailed。"""
        N = int(counts.sum())
        spec = {"iface": "h1-eth0", "dst_mac": self.h2.MAC(), "dst_ip": self.h2.IP(), "dport": 9999,
                "frame_len": FRAME_LEN, "pps": pps, "pacing": self.pacing, "stats": str(spec_path.with_suffix(".stats.json")),
                "packets": [[int_to_ip(k), int(c)] for k, c in zip(keys, counts) if c > 0]}
        spec_path.write_text(json.dumps(spec))

        self.ctl.reset()
        self.ctl.configure(w, family, [h.params for h in hashes])
        t_send = time.time()
        sent = int(self.h1.cmd(f"python3 {SENDER} {spec_path}").strip())
        t_sent = time.time() - t_send
        t_wait = time.time()
        total = self.wait_total(N, timeout=margin)
        try:
            self.last_stats = json.loads(spec_path.with_suffix(".stats.json").read_text())  # elapsed / max_gap / late
        except Exception:
            self.last_stats = None
        if sent != N or total != N:
            raise PassFailed(f"sent={sent}, switch total={total}, expected={N} "
                             f"(sender took {t_sent:.0f}s, waited {time.time() - t_wait:.0f}s, "
                             f"sender stats {self.last_stats}) | {self.link_stats()}")

        got = self.ctl.read_counts(w, len(hashes))
        golden = CountMinSketch(w, hashes)
        golden.update(keys, counts)
        diff = int(np.abs(got - golden.count).sum())
        if diff:
            raise PassFailed(f"registers differ from golden model (L1 diff {diff})")
        rows = np.arange(len(hashes))[:, None]
        return got[rows, golden.buckets(keys)] - counts


def run_config(bench: Bench | None, family: str, dist: str, eps: float, R: int, d: int, z_pass: float,
               args, out: Path) -> tuple[list[dict], dict, dict]:
    cfg_seed, data_seed = sim.config_seeds(args.seed, family, dist, eps)
    data_kw = {"n_items": args.n_items, "n_total": args.n_total, "n_absent": args.n_absent,
               "adv_light": args.adv_light}
    keys, counts = sim.make_dataset(dist, eps, data_seed, **data_kw)
    N, Q = int(counts.sum()), len(keys)
    w = math.ceil(math.e / eps)
    if w > W_MAX:
        raise ValueError(f"w = {w} exceeds W_MAX = {W_MAX}")

    rows = args.rows
    per_pass = rows // d
    passes = math.ceil(R / per_pass)
    name = f"{family}_{dist}_eps{eps:g}"
    label = f"[{name}]"
    print(f"{label} N = {N}, Q = {Q}, w = {w}, d = {d}, {passes} passes x {per_pass} trials = {passes * per_pass} trials, "
          f"~{passes * (N / args.pps + 3) / 3600:.1f} h", flush=True)

    # 和 Python 版 run_config 相同的抽樣順序：第 k 個 hash 屬於 trial k // d 的第 k % d 列
    fam = FAMILIES[family]
    rng = np.random.default_rng(np.random.SeedSequence(cfg_seed))
    all_hashes = [[fam.sample(w, rng) for _ in range(rows)] for _ in range(passes)]

    raw = out / "raw" / name
    raw.mkdir(parents=True, exist_ok=True)
    params = {"seed": args.seed, "family": family, "dist": dist, "eps": eps, "d": d, "rows": rows, "N": N, "Q": Q, "w": w,
              **data_kw}
    pfile = raw / "params.json"
    if pfile.exists():
        if json.loads(pfile.read_text()) != params:
            raise RuntimeError(f"{raw} 的參數與這次不同；請換 --out 或刪掉該目錄")
    else:
        pfile.write_text(json.dumps(params))

    acc = Theorem1Accumulator(counts, eps, w, d)
    done = 0
    while done < passes and (raw / f"pass{done:05d}.npy").exists():
        acc.add(np.load(raw / f"pass{done:05d}.npy").astype(np.int64).reshape(per_pass, d, Q))
        done += 1
    if done:
        print(f"{label} resumed {done}/{passes} passes from {raw}", flush=True)

    # 速率調整：隨機停頓造成的偶發失敗先在同樣速率重試，同一次送包連續失敗 2 次才降速；
    # 之後連續 5 次一次成功的送包就回升（×1.25），最高回到起始速率，避免偶發失敗把速率一路壓到下限
    start_pps = args.pps
    pps, retries, t0 = start_pps, 0, time.time()
    min_pps, ok_streak = pps, 0
    with tempfile.TemporaryDirectory() as tmp:
        spec_path = Path(tmp) / "spec.json"
        for k in range(done, passes):
            fails = 0
            for attempt in range(args.max_retries + 1):
                try:
                    X = bench.run_pass(family, w, all_hashes[k], keys, counts, spec_path, pps, args.wait_margin)
                    break
                except PassFailed as e:
                    retries += 1
                    fails += 1
                    ok_streak = 0
                    if fails >= 2:
                        pps = max(MIN_PPS, int(pps * 0.8))
                        min_pps = min(min_pps, pps)
                    print(f"{label} pass {k} attempt {attempt} failed: {e}; retry at {pps} pps", flush=True)
                    if attempt == args.max_retries:
                        raise RuntimeError(f"pass {k} failed {attempt + 1} times: {e}") from e
                    time.sleep(2)
            if fails == 0:
                ok_streak += 1
                if ok_streak >= 5 and pps < start_pps:
                    pps = min(start_pps, int(pps * 1.25) + 1)
                    ok_streak = 0
            np.save(raw / f"pass{k:05d}.npy", X.astype(np.int32))
            acc.add(X.reshape(per_pass, d, Q))
            el = time.time() - t0
            print(f"{label} pass {k + 1}/{passes}  pps={pps}  retries={retries}  sender={bench.last_stats}  "
                  f"{el:.0f}s  eta {el / (k + 1 - done) * (passes - k - 1) / 60:.0f} min", flush=True)

    rows = [{"family": family, "dist": dist} | r for r in acc.summary(z_pass)]
    meta = {"family": family, "dist": dist, "eps": eps, "N": N, "Q": Q, "w": w, "d": d,
            "passes": passes, "trials": passes * per_pass, "retries": retries, "start_pps": start_pps, "min_pps": min_pps, "final_pps": pps,
            "seconds_this_run": round(time.time() - t0)}
    return rows, sim.hist_rows(family, dist, eps, acc.hist), meta


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("-R", type=int, default=500, help="每組設定的 trial 數（hash 重抽次數）；一次送包得到 8 // d 個 trial")
    ap.add_argument("-d", type=int, default=4, choices=[1, 2, 4, 8], help="每個 trial 使用的列數")
    ap.add_argument("--rows", type=int, default=ROWS, choices=[1, 2, 4, 8],
                    help="一次送包同時啟用的列數（必須是 d 的倍數）；每個封包的處理量正比於列數")
    ap.add_argument("--seed", type=int, default=BASE_SEED)
    ap.add_argument("--pps", type=int, default=500, help="起始送包速率；丟包時自動降速")
    ap.add_argument("--max-retries", type=int, default=3)
    ap.add_argument("--wait-margin", type=float, default=15.0, help="送完後最多再等幾秒讓交換器處理完")
    ap.add_argument("--families", nargs="+", default=P4_FAMILIES, choices=P4_FAMILIES)
    ap.add_argument("--dists", nargs="+", default=["adversarial"], choices=list(sim.DISTS))
    ap.add_argument("--eps", nargs="+", type=float, default=[0.01])
    ap.add_argument("--n-items", type=int, default=2000)
    ap.add_argument("--n-total", type=int, default=20_000)
    ap.add_argument("--n-absent", type=int, default=sim.N_ABSENT)
    ap.add_argument("--adv-light", type=int, default=100, help="adversarial 的 light item 數 L（N ≈ 200·L @ ε = 0.01）")
    ap.add_argument("--out", type=Path, default=REPO / "results" / "csv_p4")
    args = ap.parse_args(argv)

    if args.rows % args.d:
        ap.error("--rows 必須是 -d 的倍數")
    configs = [(f, dist, eps) for f in args.families for dist in args.dists for eps in args.eps]
    n_tests = len(configs) // len(args.families) * args.d
    z_pass = float(NormalDist().inv_cdf(1 - 0.05 / (2 * n_tests)))
    print(f"{len(configs)} configs, R = {args.R}, d = {args.d}, pps = {args.pps}, z_pass = {z_pass:.2f}", flush=True)

    args.out.mkdir(parents=True, exist_ok=True)
    bench = Bench()
    rows, hists, metas = [], [], []
    try:
        for family, dist, eps in configs:
            r, h, m = run_config(bench, family, dist, eps, args.R, args.d, z_pass, args, args.out)
            rows += r
            hists += h
            metas.append(m)
            write_run_info(args.out, "theorem1-p4", args)
            sim.write_results(args.out, rows, hists)  # 每完成一組就寫一次，中途中斷也不會全部遺失
            with open(args.out / "p4_meta.csv", "w", newline="") as f:
                wr = csv.DictWriter(f, fieldnames=list(metas[0]))
                wr.writeheader()
                wr.writerows(metas)
    finally:
        bench.stop()

    for fam in args.families:
        sub = [r for r in rows if r["family"] == fam]
        for c in ("pass_c1", "pass_c2", "pass_c3", "pass_c4"):
            bad = [(r["dist"], r["eps"], r["d"]) for r in sub if not r[c]]
            print(f"{fam} {c}: {'OK' if not bad else f'FAIL {bad}'}")


if __name__ == "__main__":
    main()
