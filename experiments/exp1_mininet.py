"""實驗 1b：Mininet + iperf3 Elephant/Mice 混流經過 BMv2 上的 CM Sketch，量測不同偏斜度下的真實誤差。

    just exp1-mn --dry-run                         # 只列出各情境的流量規劃，不需要 Mininet
    just exp1-mn --passes 10 --scenarios flat e50_k2 e90_k4
    just exp1-mn --passes 10 --eps 0.01 0.005

每個 (情境, ε)：重複 --passes 次「抽 8 列 hash → 設定交換器 → 送 Elephant + Mice → 讀回 register」。
一次送包同時啟用 8 列，d = 4 時得到 2 個獨立 trial。每次送包的 ground truth 來自 s1 各 ingress 介面的擷取
（不是送端的計數），並以兩個守門檢查確認交換器沒有丟包：擷取的封包數 == total register、register == Python golden model 逐位元相同。
失敗的送包自動重試，連續失敗 2 次就把速率降 20%（N 不變，時間拉長）。

誤差與 HH 的統計與 1a 完全相同（metrics.ErrorHHAccumulator），輸出格式也相同（source 以 "mn_" 開頭），
visualization/exp1.py 可把 1a、1b 畫在同一張圖。每次送包的 ground truth 存在 <out>/raw/，
experiments/exp1_compare.py（1c）用它離線重播，並可用來續跑（已完成的送包不會重送）。

流量必須限速：BMv2 是軟體交換器，吞吐量見 docs/dev-env.md；預設 total 3000 pps，上限 --max-pps 8000。
需要 root、Mininet、iperf3，在容器內以 just 執行（Docker image 需重新建置以包含 iperf3）。
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import sys
import time
from pathlib import Path

import numpy as np

REPO = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(REPO / "src"), str(REPO / "experiments")]
from seeds import BASE_SEED, with_seed, write_run_info  # noqa: E402

import exp1_real_error as e1  # noqa: E402  共用 absent_keys、PHIS
from metrics import ErrorHHAccumulator  # noqa: E402
from sdn.exp1_bench import PassFailed  # noqa: E402  不 import mininet
from sketches import FAMILIES, CountMinSketch  # noqa: E402
from traffic.mixed import SCENARIOS, Scenario, plan_traffic  # noqa: E402

ROWS = 8      # cms.p4 的 D_MAX：一次送包同時啟用的列數
MIN_PPS = 200


def pass_errors(hashes, w: int, d: int, regs: np.ndarray, keys: np.ndarray, counts: np.ndarray,
                absent: np.ndarray) -> tuple[np.ndarray, int, np.ndarray]:
    """由交換器 register 算出 query 的誤差。回傳 (q_counts, n_present, E)，E shape (len(hashes)//d, Q)。

    query 集合 = 資料流內的 key + 不在資料流內的 key（量誤報）；每個 trial 取連續 d 列的最小值。
    """
    q_keys = np.concatenate([keys, absent])
    q_counts = np.concatenate([counts, np.zeros(len(absent), dtype=np.int64)]).astype(np.int64)
    est = np.stack([regs[j][h(q_keys).astype(np.intp)] for j, h in enumerate(hashes)])  # (rows, Q)
    X = est - q_counts
    return q_counts, len(keys), X.reshape(len(hashes) // d, d, -1).min(axis=1)


def golden_registers(hashes, w: int, keys: np.ndarray, counts: np.ndarray) -> np.ndarray:
    cms = CountMinSketch(w, hashes)
    cms.update(keys, counts)
    return cms.count


def run_scenario(bench, sc: Scenario, sc_idx: int, eps_idx: int, eps: float, args, out: Path) -> dict:
    d, w = args.d, math.ceil(math.e / eps)
    per_pass = ROWS // d
    name = f"{sc.name}_eps{eps:g}"
    raw = out / "raw" / name
    raw.mkdir(parents=True, exist_ok=True)
    params = {"seed": args.seed, "scenario": sc.__dict__, "eps": eps, "d": d, "w": w, "n_total": args.n_total,
              "family": args.family}
    pfile = raw / "params.json"
    if pfile.exists() and json.loads(pfile.read_text()) != params:
        raise RuntimeError(f"{raw} 的參數與這次不同；請換 --out 或刪掉該目錄")
    pfile.write_text(json.dumps(params))

    fam = FAMILIES[args.family]
    rng = np.random.default_rng(np.random.SeedSequence((args.seed, sc_idx, eps_idx)))
    all_hashes = [[fam.sample(w, rng) for _ in range(ROWS)] for _ in range(args.passes)]
    plan_seed = args.seed * 1000 + sc_idx
    acc = ErrorHHAccumulator(eps, e1.PHIS)

    def feed(k: int, keys, counts, regs) -> None:
        absent = e1.absent_keys(keys, e1.N_ABSENT, np.random.default_rng(np.random.SeedSequence((args.seed, sc_idx, eps_idx, k, 1))))
        q_counts, n_present, E = pass_errors(all_hashes[k], w, d, regs, keys, counts, absent)
        acc.begin_dataset(q_counts, n_present)
        acc.add_trials(E)

    pps, retries, ok_streak, min_pps, t0 = args.pps, 0, 0, args.pps, time.time()
    label = f"[{name}]"
    for k in range(args.passes):
        f = raw / f"pass{k:05d}.npz"
        if f.exists():  # 續跑：交換器的 register 與 golden model 逐位元相同，直接重播
            z = np.load(f)
            feed(k, z["keys"], z["counts"], golden_registers(all_hashes[k], w, z["keys"], z["counts"]))
            print(f"{label} pass {k + 1}/{args.passes} resumed", flush=True)
            continue
        fails = 0
        for attempt in range(args.max_retries + 1):
            plan = plan_traffic(sc, pps, args.n_total, plan_seed, max_pps=args.max_pps)
            try:
                res = bench.run_pass(plan, w, args.family, all_hashes[k], args.wait_margin)
                if not np.array_equal(res.regs, golden_registers(all_hashes[k], w, res.keys, res.counts)):
                    raise PassFailed("register 與 golden model 不同（ground truth 或 sketch 有誤）")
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
            if ok_streak >= 5 and pps < args.pps:
                pps, ok_streak = min(args.pps, int(pps * 1.25) + 1), 0
        np.savez(f, keys=res.keys, counts=res.counts, total=res.total, pps=pps, info=json.dumps(res.info))
        feed(k, res.keys, res.counts, res.regs)
        el = time.time() - t0
        print(f"{label} pass {k + 1}/{args.passes}  pps={pps}  retries={retries}  N={res.total}  {el:.0f}s", flush=True)

    return {"source": f"mn_{sc.name}", "window": 0, "eps": eps, "w": w, "d": d, "R": acc.trials} | acc.summary() | {
        "passes": args.passes, "retries": retries, "min_pps": min_pps, "final_pps": pps,
        "elephant_share": sc.elephant_share, "n_elephants": sc.n_elephants, "mice_zipf_s": sc.mice_zipf_s}


def write_csv(path: Path, rows: list[dict]) -> None:
    with open(path, "w", newline="") as f:
        wr = csv.DictWriter(f, fieldnames=list(rows[0]))
        wr.writeheader()
        wr.writerows(rows)


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--scenarios", nargs="+", default=list(SCENARIOS), choices=list(SCENARIOS))
    ap.add_argument("--eps", nargs="+", type=float, default=[0.01])
    ap.add_argument("-d", type=int, default=4, choices=[1, 2, 4, 8])
    ap.add_argument("--passes", type=int, default=10, help="每組 (情境, ε) 的送包次數；每次得到 8 // d 個 trial")
    ap.add_argument("--family", default="pairwise", choices=["pairwise", "crc32_salted"])
    ap.add_argument("--n-total", type=int, default=30_000, help="每次送包的預期封包數 N（不含 iperf3 控制封包）")
    ap.add_argument("--pps", type=int, default=3000, help="起始總速率（Elephant + Mice）；丟包時自動降速")
    ap.add_argument("--max-pps", type=int, default=8000, help="速率上限（BMv2 吞吐量，換機器時要重新量）")
    ap.add_argument("--max-retries", type=int, default=3)
    ap.add_argument("--wait-margin", type=float, default=30.0, help="送完後最多再等幾秒讓交換器處理完")
    ap.add_argument("--seed", type=int, default=BASE_SEED)
    ap.add_argument("--out", type=Path, default=REPO / "results" / "csv_exp1_mn")
    ap.add_argument("--dry-run", action="store_true", help="只列出流量規劃，不啟動 Mininet")
    return ap


def dry_run(args) -> None:
    print(f"{'scenario':<12}{'N':>7}{'dur(s)':>7}{'ele':>5}{'ele pps':>9}{'mice':>6}{'mice pps':>9}{'total pps':>10}")
    for i, name in enumerate(args.scenarios):
        p = plan_traffic(SCENARIOS[name], args.pps, args.n_total, args.seed * 1000 + i, max_pps=args.max_pps)
        print(f"{name:<12}{p.n_total:>7}{p.duration:>7}{len(p.elephants):>5}{(p.elephants[0]['pps'] if p.elephants else 0):>9}"
              f"{len(p.mice):>6}{p.mice_pps:>9}{p.total_pps:>10}")
    n_pass = len(args.scenarios) * len(args.eps) * args.passes
    print(f"{n_pass} 次送包，每次約 {args.n_total / args.pps + 12:.0f} 秒 → 約 {n_pass * (args.n_total / args.pps + 12) / 3600:.1f} 小時")


def main(argv=None, bench=None) -> list[dict]:
    args = build_parser().parse_args(argv)
    if ROWS % args.d:
        raise SystemExit("-d 必須整除 8")
    if args.dry_run:
        dry_run(args)
        return []
    write_run_info(args.out, "exp1-mn", args)
    own = bench is None
    if own:
        from sdn.exp1_bench import MininetBench
        bench = MininetBench()
    rows: list[dict] = []
    try:
        for si, name in enumerate(args.scenarios):
            for ei, eps in enumerate(args.eps):
                rows.append({"seed": args.seed} | run_scenario(bench, SCENARIOS[name], si, ei, eps, args, args.out))
                write_csv(args.out / "exp1_mininet.csv", rows)  # 每完成一組就寫一次
    finally:
        if own:
            bench.stop()
    print(f"wrote {args.out / 'exp1_mininet.csv'} ({len(rows)} rows)")
    bad = [r["source"] for r in rows if r["c1_violations"]]
    print("C1（不低估）:", "OK" if not bad else f"FAIL {bad}")
    return rows


if __name__ == "__main__":
    main()
