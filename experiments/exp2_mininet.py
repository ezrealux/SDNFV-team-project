"""實驗 2b：Adaptive Sketch Sizing 的 Mininet + BMv2 閉環（設計見 docs/exp2-design.md）。

每個 epoch：controller 決定 w → 重設交換器並下發 w → 送一個 epoch 的 Elephant/Mice 流量 → 讀回 register →
controller 以 ground truth 的取樣計數估 α̂、決定下一個 epoch 的 w。流量是實驗 1b 的情境依階段串接
（例 ``flat:4 e50_k2:4 e90_k4:4``），所以偏斜度在階段交界突變。

交換器上只能同時跑一種 w，所以每個 epoch 只送一次包（用 controller 決定的 w）。ground truth（tcpdump，與 1b 相同的守門檢查）
存下來之後，同一份 truth 離線重播兩次：以 adaptive 的 w（與交換器實測交叉驗證）與以靜態 w = ⌈e/ε⌉（對照組），
所以靜態與 adaptive 看到的是完全相同的流量。輸出三種策略（sequence = "mn"）：
  mn_adaptive_sw  交換器實測（8 // d 個 trial，統計力弱，只用來交叉驗證）
  mn_adaptive     adaptive 的 w，離線重播（R 次 hash 抽樣）
  mn_static       靜態 w，離線重播

    just exp2-mn --dry-run
    just exp2-mn --phases flat:1 e90_k4:1 --eps 0.01        # 第一次：短序列
    just exp2-mn                                             # 5 階段 × 4 epoch

中斷後以同一個 --out 重跑即續跑（已完成的 epoch 由 raw/ 重播，並檢查 controller 重算出的 w 與當初相同）。
**尚未在真實 Mininet 上執行過**；離線部分由 tests/test_exp2.py 以 FakeBench 驗證。流量限速、速率上限同 1b。
"""

from __future__ import annotations

import argparse
import json
import math
import sys
import time
from pathlib import Path

import numpy as np

REPO = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(REPO / "src"), str(REPO / "experiments")]
from seeds import with_seed, write_run_info  # noqa: E402

import exp1_mininet as mn1  # noqa: E402  pass_errors、golden_registers、ROWS
import exp2_offline as e2  # noqa: E402
from adaptive import SampledAlpha, SlackTable, WidthPolicy  # noqa: E402
from adaptive.streams import Epoch  # noqa: E402
from metrics import ErrorHHAccumulator, estimate_alpha  # noqa: E402
from metrics.epoch import absent_keys, N_ABSENT  # noqa: E402
from sdn.controller import AdaptiveController  # noqa: E402
from sdn.exp1_bench import PassFailed  # noqa: E402
from sketches import FAMILIES  # noqa: E402
from traffic.mixed import SCENARIOS, plan_traffic  # noqa: E402

MIN_PPS = 200
DEFAULT_PHASES = ["flat:4", "e50_k2:4", "e90_k4:4", "mice_zipf1:4", "e30_k1:4"]


def parse_phases(specs: list[str]) -> list[tuple[str, int]]:
    out = []
    for s in specs:
        name, _, n = s.partition(":")
        if name not in SCENARIOS or not n.isdigit() or int(n) < 1:
            raise SystemExit(f"--phases 格式為 <情境>:<epoch 數>，情境 ∈ {list(SCENARIOS)}；收到 {s!r}")
        out.append((name, int(n)))
    return out


def switch_row(acc: ErrorHHAccumulator, E: np.ndarray, n_present: int, eps: float, N: int) -> dict:
    """交換器實測的列（欄位與 e2.epoch_row 相同）。"""
    s = acc.summary()
    s.pop("n_distinct", None)
    s["exceed_frac"] = float((E[:, :n_present] > eps * N).mean())
    return s


def run_epoch_on_switch(bench, sc, pps: int, args, plan_seed: int, w: int, hashes, label: str):
    """送一個 epoch，守門檢查不過就重試（連續失敗 2 次降速 20%）。回傳 (PassResult, 實際 pps, 重試次數)。"""
    fails = retries = 0
    for attempt in range(args.max_retries + 1):
        plan = plan_traffic(sc, pps, args.n_mixed, plan_seed, max_pps=args.max_pps)
        try:
            res = bench.run_pass(plan, w, args.family, hashes, args.wait_margin)
            if not np.array_equal(res.regs, mn1.golden_registers(hashes, w, res.keys, res.counts)):
                raise PassFailed("register 與 golden model 不同（ground truth 或 sketch 有誤）")
            return res, pps, retries
        except PassFailed as e:
            retries += 1
            fails += 1
            if fails >= 2:
                pps = max(MIN_PPS, int(pps * 0.8))
            print(f"{label} attempt {attempt} failed: {e}; retry at {pps} pps", flush=True)
            if attempt == args.max_retries:
                raise RuntimeError(f"{label} 失敗 {attempt + 1} 次：{e}") from e
            time.sleep(2)
    raise AssertionError


def run(args, bench) -> tuple[list[dict], list[dict]]:
    phases = parse_phases(args.phases)
    sched = [(name, pi) for pi, (name, n) in enumerate(phases) for _ in range(n)]
    table = e2.load_table(args)
    cfg = e2.config_from(args)
    out = args.out
    write_run_info(out, "exp2-mn", args)
    rows: list[dict] = []
    fam = FAMILIES[args.family]
    per_pass = mn1.ROWS // args.d
    for ei, eps in enumerate(args.eps):
        w_static = math.ceil(math.e / eps)
        raw = out / "raw" / f"eps{eps:g}"
        raw.mkdir(parents=True, exist_ok=True)
        params = {"seed": args.seed, "phases": phases, "eps": eps, "d": args.d, "n_mixed": args.n_mixed,
                  "family": args.family, "rate": args.rate, "safety": args.safety, "hold": args.hold,
                  "alpha_margin": args.alpha_margin, "slack_csv": str(args.slack_csv)}
        pf = raw / "params.json"
        if pf.exists() and json.loads(pf.read_text()) != json.loads(json.dumps(params)):
            raise RuntimeError(f"{raw} 的參數與這次不同；請換 --out 或刪掉該目錄")
        pf.write_text(json.dumps(params))

        t = SlackTable(table.alpha, table.eps, table.slack, table.bin_width, args.alpha_margin)
        ctl = AdaptiveController(WidthPolicy(eps, t, args.safety, cfg.w_min, cfg.quantum, args.hold),
                                 SampledAlpha(args.rate), seed=args.seed)
        pps, t0, alpha_used = args.pps, time.time(), math.nan
        for k, (name, phase) in enumerate(sched):
            sc, w = SCENARIOS[name], ctl.w
            f = raw / f"epoch{k:05d}.npz"
            label = f"[ε={eps:g} epoch {k + 1}/{len(sched)} {name}]"
            rng_h = np.random.default_rng(np.random.SeedSequence((args.seed, ei, k, 7)))
            hashes = [fam.sample(w, rng_h) for _ in range(mn1.ROWS)]
            retries = 0
            if f.exists():                      # 續跑：交換器的 register 與 golden model 逐位元相同
                z = np.load(f)
                if int(z["w"]) != w:
                    raise RuntimeError(f"{label} 續跑時 controller 算出 w={w}，但當初是 {int(z['w'])}；參數或程式變了")
                keys, counts, regs, pps_k = z["keys"], z["counts"], mn1.golden_registers(hashes, w, z["keys"], z["counts"]), int(z["pps"])
                print(f"{label} resumed  w={w}", flush=True)
            else:
                res, pps, retries = run_epoch_on_switch(bench, sc, pps, args, args.seed * 1000 + k, w, hashes, label)
                keys, counts, regs, pps_k = res.keys, res.counts, res.regs, pps
                np.savez(f, keys=keys, counts=counts, w=w, pps=pps_k, total=res.total, info=json.dumps(res.info))
            N = int(counts.sum())

            # 交換器實測（8 // d 個 trial）
            absent = absent_keys(keys, N_ABSENT, np.random.default_rng(np.random.SeedSequence((args.seed, ei, k, 1))))
            acc = ErrorHHAccumulator(eps, list(cfg.phis))
            q_counts, n_present, E = mn1.pass_errors(hashes, w, args.d, regs, keys, counts, absent)
            acc.begin_dataset(q_counts, n_present)
            acc.add_trials(E)
            common = {"sequence": "mn", "epoch": k, "label": name, "phase": phase, "eps": eps, "w_static": w_static,
                      "d": args.d, "alpha_hat": alpha_used, "pps": pps_k, "retries": retries}
            sw = switch_row(acc, E, n_present, eps, N)
            rows.append(common | {"strategy": "mn_adaptive_sw", "w": w, "saving": 1 - w / w_static, "R": per_pass,
                                  "violated": int(sw["slack_q99"] > 1)} | sw)

            # 離線重播同一份 truth：adaptive 的 w 與靜態 w
            ep = Epoch(k, name, phase, keys, counts)
            for strat, ww in (("mn_adaptive", w), ("mn_static", w_static)):
                rows.append(e2.epoch_row(ep, ww, w_static, eps, ei, cfg) | common | {"strategy": strat, "R": cfg.R})

            dec = ctl.observe(keys, counts)     # 之後才決定下一個 epoch 的 w
            alpha_used = dec.alpha_hat
            rows[-2]["sampled_pkts"] = dec.sampled_pkts
            print(f"{label} w={w}/{w_static} (-{100 * (1 - w / w_static):.0f}%)  α={estimate_alpha(counts):.2f} "
                  f"α̂_next={dec.alpha_hat:.2f} w_next={dec.w_next}  pps={pps_k} N={N}  {time.time() - t0:.0f}s", flush=True)
            e2.write_csv(out / "epochs.csv", with_seed(rows, args.seed))   # 每個 epoch 寫一次
    rows, summ = with_seed(rows, args.seed), with_seed(e2.summarize(rows), args.seed)
    e2.write_csv(out / "summary.csv", summ)
    return rows, summ


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    e2.add_common_args(ap)
    ap.add_argument("--phases", nargs="+", default=DEFAULT_PHASES, help="<情境>:<epoch 數> …")
    ap.set_defaults(eps=[0.01], R=100)   # R：離線重播每個 epoch 的 hash 抽樣次數
    ap.add_argument("--family", default="pairwise", choices=["pairwise", "crc32_salted"])
    ap.add_argument("--pps", type=int, default=3000)
    ap.add_argument("--max-pps", type=int, default=8000)
    ap.add_argument("--max-retries", type=int, default=3)
    ap.add_argument("--wait-margin", type=float, default=30.0)
    ap.add_argument("--dry-run", action="store_true", help="只列出各 epoch 的情境與預估時間，不啟動 Mininet")
    ap.add_argument("--out", type=Path, default=REPO / "results" / "csv_exp2_mn")
    return ap


def main(argv=None, bench=None):
    args = build_parser().parse_args(argv)
    if mn1.ROWS % args.d:
        raise SystemExit("-d 必須整除 8")
    if args.dry_run:
        phases = parse_phases(args.phases)
        n = sum(c for _, c in phases) * len(args.eps)
        print("階段：", ", ".join(f"{a}×{b}" for a, b in phases))
        print(f"{n} 個 epoch，每個約 {args.n_mixed / args.pps + 12:.0f} 秒 → 約 {n * (args.n_mixed / args.pps + 12) / 3600:.1f} 小時")
        return [], []
    own = bench is None
    if own:
        from sdn.exp1_bench import MininetBench
        bench = MininetBench()
    try:
        rows, summ = run(args, bench)
    finally:
        if own:
            bench.stop()
    print(f"wrote {args.out}/epochs.csv, summary.csv")
    for s in summ:
        print(f"{s['strategy']:<16}ε={s['eps']:g} saving {s['saving']:.2f}  viol {s['viol_rate']:.2f}  "
              f"hh_prec {s['hh_prec_0.01']:.2f}  c1 {s['c1_violations']}")
    return rows, summ


if __name__ == "__main__":
    main()
