"""實驗 2a：Adaptive Sketch Sizing 的離線閉環模擬（純 Python，不需要 Mininet；設計見 docs/exp2-design.md）。

在偏斜度隨時間變化的 epoch 序列上，比較 w 的決定方式（每個 epoch 一份 ground truth，以 R 次 hash 抽樣評估誤差）：
  static          w = ⌈e/ε⌉（Theorem 1 的最壞情況）
  adaptive_oracle controller 直接用「當前 epoch」的真 α（lag 0、不取樣）：此策略的上限
  adaptive_lag    用「上一個 epoch」的真 α（lag 1、不取樣）：只含反應延遲
  adaptive        用上一個 epoch 的取樣計數估 α̂（lag 1、取樣率 --rate）：實際可部署的版本
  oracle_fixed    事後挑「整段序列只用一個 w」的最小值（違反率不超過 static）
  oracle_epoch    事後逐 epoch 挑最小的 w（slack ≤ 1）：節省率的理論上限
後兩者由 w = f·w_static 的網格掃描得到。

    python3 experiments/exp2_offline.py --sequence zipf mixed --eps 0.01 0.005
    python3 experiments/exp2_offline.py --sequence pcap --pcap data/mawi_F_20240115.pcap --window-packets 100000

輸出 <out>/epochs.csv（每列一個 序列×策略×ε×epoch）與 <out>/summary.csv（每列一個 序列×策略×ε）。
slack 表來自實驗 1a 的 results/csv_exp1/exp1.csv，所以先跑 1a（`just exp1 …`）。
"""

from __future__ import annotations

import argparse
import csv
import math
import os
import sys
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path

import numpy as np

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))
from seeds import BASE_SEED, with_seed, write_run_info  # noqa: E402

from adaptive import SampledAlpha, SlackTable, TrueAlpha, WidthPolicy  # noqa: E402
from adaptive.streams import DEFAULT_MIXED, DEFAULT_ZIPF, Epoch, mixed_schedule, pcap_epochs, zipf_schedule  # noqa: E402
from metrics.epoch import eval_epoch  # noqa: E402
from sdn.controller import AdaptiveController, StaticController  # noqa: E402

PHIS = (0.01, 0.005)
STRATEGIES = ["static", "adaptive_oracle", "adaptive_lag", "adaptive"]
GRID = [0.1, 0.15, 0.2, 0.3, 0.4, 0.5, 0.7, 1.0]   # w = f·w_static，供 oracle_fixed / oracle_epoch
BOUNDARY_EPOCHS = 2                                  # 階段交界後的前幾個 epoch 算「暴露期」


@dataclass(frozen=True)
class Config:
    d: int = 4
    R: int = 50
    rate: float = 0.01
    safety: float = 1.5
    hold: int = 2
    alpha_margin: float = 0.1
    w_min: int = 16
    quantum: int = 8
    seed: int = BASE_SEED
    phis: tuple[float, ...] = PHIS


def make_controller(strategy: str, eps: float, cfg: Config, table: SlackTable | None):
    if strategy == "static":
        return StaticController(eps)
    if table is None:
        raise ValueError("adaptive 策略需要 slack 表")
    t = SlackTable(table.alpha, table.eps, table.slack, table.bin_width, cfg.alpha_margin)
    pol = WidthPolicy(eps, t, cfg.safety, cfg.w_min, cfg.quantum, cfg.hold)
    est = SampledAlpha(cfg.rate) if strategy == "adaptive" else TrueAlpha()
    return AdaptiveController(pol, est, seed=cfg.seed)


def epoch_row(ep: Epoch, w: int, w_static: int, eps: float, eps_idx: int, cfg: Config) -> dict:
    s = eval_epoch(ep.keys, ep.counts, w, eps, cfg.d, cfg.R, (cfg.seed, ep.idx, eps_idx), list(cfg.phis))
    s.pop("n_distinct", None)
    return {"epoch": ep.idx, "label": ep.label, "phase": ep.phase, "eps": eps, "w": w, "w_static": w_static,
            "saving": 1 - w / w_static, "violated": int(s["slack_q99"] > 1), "d": cfg.d, "R": cfg.R} | s


def run_strategy(seq: str, epochs: list[Epoch], eps: float, eps_idx: int, strategy: str, cfg: Config,
                 table: SlackTable | None) -> list[dict]:
    ctl = make_controller(strategy, eps, cfg, table)
    w_static = math.ceil(math.e / eps)
    rows = []
    alpha_used = math.nan   # 決定「這個 epoch 的 w」所依據的 α̂
    for ep in epochs:
        dec = None
        if strategy == "adaptive_oracle":   # lag 0：先看當前 epoch 再決定它的 w
            dec = ctl.observe(ep.keys, ep.counts)
            alpha_used = dec.alpha_hat
        row = epoch_row(ep, ctl.w, w_static, eps, eps_idx, cfg) | {"sequence": seq, "strategy": strategy,
                                                                  "alpha_hat": alpha_used}
        if dec is None:                      # lag 1：epoch 結束後才決定下一個 epoch 的 w
            dec = ctl.observe(ep.keys, ep.counts)
            alpha_used = dec.alpha_hat
        rows.append(row | {"sampled_pkts": dec.sampled_pkts})   # 取樣封包數記在被取樣的 epoch 上
    return rows


def run_grid(seq: str, epochs: list[Epoch], eps: float, eps_idx: int, f: float, cfg: Config) -> list[dict]:
    w_static = math.ceil(math.e / eps)
    w = max(cfg.w_min, math.ceil(f * w_static))
    return [epoch_row(ep, w, w_static, eps, eps_idx, cfg) | {"sequence": seq, "strategy": f"grid{f:g}", "f": f}
            for ep in epochs]


def oracle_rows(grid: dict[float, list[dict]], static: list[dict]) -> list[dict]:
    """由網格掃描導出 oracle_fixed 與 oracle_epoch。grid: f -> 該 f 的逐 epoch 列。"""
    fs = sorted(grid)
    static_viol = sum(r["violated"] for r in static)
    fixed_f = next((f for f in fs if sum(r["violated"] for r in grid[f]) <= static_viol), fs[-1])
    out = [r | {"strategy": "oracle_fixed"} for r in grid[fixed_f]]
    for i in range(len(static)):
        f = next((f for f in fs if not grid[f][i]["violated"]), fs[-1])
        out.append(grid[f][i] | {"strategy": "oracle_epoch"})
    return out


def _nanmean(xs) -> float:
    xs = [x for x in xs if not math.isnan(x)]
    return float(np.mean(xs)) if xs else math.nan


def summarize(rows: list[dict]) -> list[dict]:
    """每個 (sequence, strategy, eps) 一列；grid 的中間列不輸出。"""
    groups: dict[tuple, list[dict]] = {}
    for r in rows:
        if not r["strategy"].startswith("grid"):
            groups.setdefault((r["sequence"], r["strategy"], r["eps"]), []).append(r)
    out = []
    for (seq, strat, eps), g in groups.items():
        g = sorted(g, key=lambda r: r["epoch"])
        w_static = g[0]["w_static"]
        first = {}
        for r in g:
            first.setdefault(r["phase"], r["epoch"])
        boundary = [r for r in g if r["phase"] > 0 and r["epoch"] - first[r["phase"]] < BOUNDARY_EPOCHS]
        steady = [r for r in g if not (r["phase"] > 0 and r["epoch"] - first[r["phase"]] < BOUNDARY_EPOCHS)]
        v = lambda xs: float(np.mean([r["violated"] for r in xs])) if xs else math.nan  # noqa: E731
        err = [abs(r["alpha_hat"] - r["alpha"]) for r in g if "alpha_hat" in r and not math.isnan(r["alpha_hat"])
               and not math.isnan(r["alpha"])]
        row = {"sequence": seq, "strategy": strat, "eps": eps, "n_epochs": len(g), "w_static": w_static,
               "w_mean": float(np.mean([r["w"] for r in g])),
               "saving": 1 - float(np.mean([r["w"] for r in g])) / w_static,
               "viol_rate": v(g), "viol_boundary": v(boundary), "viol_steady": v(steady), "n_boundary": len(boundary),
               "slack_q99_mean": float(np.mean([r["slack_q99"] for r in g])),
               "slack_q99_max": float(np.max([r["slack_q99"] for r in g])),
               "exceed_frac": float(np.mean([r["exceed_frac"] for r in g])),
               "err_mean": float(np.mean([r["err_mean"] for r in g])),
               "c1_violations": int(sum(r["c1_violations"] for r in g)),
               "alpha_err": float(np.mean(err)) if err else math.nan}
        for p in PHIS:
            row[f"hh_prec_{p}"] = _nanmean([r[f"hh_prec_{p}"] for r in g])
            row[f"hh_rec_{p}"] = _nanmean([r[f"hh_rec_{p}"] for r in g])
        row["sampled_frac"] = float(sum(r.get("sampled_pkts", 0) for r in g) / max(1, sum(r["N"] for r in g)))
        out.append(row)
    return out


_G: dict = {}


def _init(seqs, cfg, table):
    _G.update(seqs=seqs, cfg=cfg, table=table)


def _work(t):
    kind, seq, eps, ei, s, f = t
    if kind == "s":
        return t, run_strategy(seq, _G["seqs"][seq], eps, ei, s, _G["cfg"], _G["table"])
    return t, run_grid(seq, _G["seqs"][seq], eps, ei, f, _G["cfg"])


def run_all(seqs: dict[str, list[Epoch]], eps_list: list[float], cfg: Config, table: SlackTable | None,
            jobs: int = 1, strategies: list[str] | None = None, oracles: bool = True, verbose: bool = True
            ) -> tuple[list[dict], list[dict]]:
    strategies = strategies or STRATEGIES
    tasks = []
    for seq in seqs:
        for ei, eps in enumerate(eps_list):
            tasks += [("s", seq, eps, ei, s, None) for s in strategies]
            if oracles:
                tasks += [("g", seq, eps, ei, None, f) for f in GRID]

    results, t0 = [], time.time()

    def note(n, t):
        if verbose:
            print(f"[{n}/{len(tasks)}] {t[1]} ε={t[2]} {t[4] or 'grid' + str(t[5])}  {time.time() - t0:.0f}s", flush=True)

    if jobs <= 1:
        _init(seqs, cfg, table)
        for n, t in enumerate(tasks, 1):
            results.append(_work(t))
            note(n, t)
    else:
        with ProcessPoolExecutor(max_workers=jobs, initializer=_init, initargs=(seqs, cfg, table)) as ex:
            futs = {ex.submit(_work, t): t for t in tasks}
            for n, f in enumerate(as_completed(futs), 1):
                results.append(f.result())
                note(n, futs[f])

    rows: list[dict] = []
    grids: dict[tuple, dict] = {}
    for t, r in results:
        if t[0] == "s":
            rows += r
        else:
            grids.setdefault((t[1], t[2]), {})[t[5]] = r
    if oracles:
        for (seq, eps), grid in grids.items():
            static = sorted((r for r in rows if r["sequence"] == seq and r["eps"] == eps and r["strategy"] == "static"),
                            key=lambda r: r["epoch"]) or grid[1.0]
            rows += oracle_rows(grid, static)
    rows.sort(key=lambda r: (r["sequence"], r["eps"], r["strategy"], r["epoch"]))
    return rows, summarize(rows)


def write_csv(path: Path, rows: list[dict]) -> None:
    keys: list[str] = []
    for r in rows:
        keys += [k for k in r if k not in keys]
    with open(path, "w", newline="") as f:
        wr = csv.DictWriter(f, fieldnames=keys, restval="")
        wr.writeheader()
        wr.writerows(rows)


def build_sequences(args) -> dict[str, list[Epoch]]:
    seqs: dict[str, list[Epoch]] = {}
    for name in args.sequence:
        if name == "zipf":
            seqs["zipf"] = zipf_schedule(DEFAULT_ZIPF, args.n_total, seed=args.seed)
        elif name == "mixed":
            seqs["mixed"] = mixed_schedule(DEFAULT_MIXED, args.n_mixed, seed=args.seed)
        elif name == "pcap":
            if not args.pcap:
                raise SystemExit("--sequence pcap 需要 --pcap")
            for p in args.pcap:
                seqs[f"pcap:{Path(p).name}"] = pcap_epochs(p, args.window_packets, args.max_windows, args.max_packets)
    return seqs


def add_common_args(ap: argparse.ArgumentParser) -> None:
    ap.add_argument("--sequence", nargs="+", default=["zipf", "mixed"], choices=["zipf", "mixed", "pcap"])
    ap.add_argument("--eps", nargs="+", type=float, default=[0.01, 0.005])
    ap.add_argument("-d", type=int, default=4)
    ap.add_argument("-R", type=int, default=50, help="每個 epoch 的 hash 抽樣次數")
    ap.add_argument("--rate", type=float, default=0.01, help="controller 的封包取樣率")
    ap.add_argument("--safety", type=float, default=1.5, help="w = w_static × slack × safety")
    ap.add_argument("--hold", type=int, default=2, help="連續幾個 epoch 建議縮小才縮小")
    ap.add_argument("--alpha-margin", type=float, default=0.1, help="查表時涵蓋 ±margin 的 α̂ 誤差")
    ap.add_argument("--n-total", type=int, default=100_000, help="zipf 序列每個 epoch 的封包數")
    ap.add_argument("--n-mixed", type=int, default=30_000, help="mixed 序列每個 epoch 的封包數（與 1b 相同）")
    ap.add_argument("--pcap", nargs="*", default=[])
    ap.add_argument("--window-packets", type=int, default=100_000)
    ap.add_argument("--max-windows", type=int, default=None)
    ap.add_argument("--max-packets", type=int, default=None)
    ap.add_argument("--slack-csv", type=Path, default=REPO / "results" / "csv_exp1" / "exp1.csv")
    ap.add_argument("--slack-sources", nargs="*", default=None, help="只用這些 source 前綴建 slack 表（預設全部）")
    ap.add_argument("--seed", type=int, default=BASE_SEED)
    ap.add_argument("--jobs", type=int, default=os.cpu_count())


def load_table(args) -> SlackTable:
    if not args.slack_csv.exists():
        raise SystemExit(f"找不到 {args.slack_csv}；先執行實驗 1a（just exp1 …）或用 --slack-csv 指定")
    return SlackTable.from_csv(args.slack_csv, tuple(args.slack_sources) if args.slack_sources else None)


def config_from(args) -> Config:
    return Config(d=args.d, R=args.R, rate=args.rate, safety=args.safety, hold=args.hold,
                  alpha_margin=args.alpha_margin, seed=args.seed)


def main(argv=None) -> tuple[list[dict], list[dict]]:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    add_common_args(ap)
    ap.add_argument("--no-oracles", action="store_true", help="略過網格掃描（oracle_fixed / oracle_epoch）")
    ap.add_argument("--out", type=Path, default=REPO / "results" / "csv_exp2")
    args = ap.parse_args(argv)
    rows, summ = run_all(build_sequences(args), args.eps, config_from(args), load_table(args), args.jobs,
                         oracles=not args.no_oracles)
    args.out.mkdir(parents=True, exist_ok=True)
    rows, summ = with_seed(rows, args.seed), with_seed(summ, args.seed)
    write_csv(args.out / "epochs.csv", rows)
    write_csv(args.out / "summary.csv", summ)
    write_run_info(args.out, "exp2", args)
    print(f"wrote {args.out}/epochs.csv ({len(rows)} rows), summary.csv ({len(summ)} rows)")
    print(f"{'sequence':<8}{'strategy':<16}{'ε':>7}{'saving':>8}{'viol':>6}{'bndry':>6}{'prec':>6}{'rec':>6}")
    for s in summ:
        print(f"{s['sequence']:<8}{s['strategy']:<16}{s['eps']:>7g}{s['saving']:>8.2f}{s['viol_rate']:>6.2f}"
              f"{s['viol_boundary']:>6.2f}{s['hh_prec_0.01']:>6.2f}{s['hh_rec_0.01']:>6.2f}")
    bad = [s for s in summ if s["c1_violations"]]
    print("C1（不低估）:", "OK" if not bad else f"FAIL {[(s['sequence'], s['strategy']) for s in bad]}")
    return rows, summ


if __name__ == "__main__":
    main()
