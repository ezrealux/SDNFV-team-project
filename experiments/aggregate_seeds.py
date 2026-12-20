"""彙整多個 seed 的結果：每組設定的平均值、標準差與 95% CI（t 分布，以 seed 為獨立樣本）。

seed 會同時改變流量（Zipf 的計數與 key、mixed 的情境規劃）、controller 的取樣與 hash 抽樣；
MAWI 的窗只有 hash 抽樣不同（trace 只有一份）。

    # 實驗 2（2a 的 summary.csv；每個目錄都有 sweep.csv 時一併彙整 2c）
    python3 experiments/aggregate_seeds.py exp2 results/csv_exp2 results/csv_exp2_seeds/seed* --out results/csv_exp2_seeds
    # 實驗 1a
    python3 experiments/aggregate_seeds.py exp1 results/csv_exp1 results/csv_exp1_seeds/seed* --out results/csv_exp1_seeds

輸出（--out 目錄）：
  exp2：summary_agg.csv、sweep_agg.csv（若有）
  exp1：exp1_agg.csv
欄位：分組鍵、n_seeds，每個指標 m 有 m（平均）、m_std、m_ci（95% CI 半寬）。
"""

from __future__ import annotations

import argparse
from pathlib import Path

import numpy as np
import pandas as pd
from scipy import stats

KEYS = {
    "summary": ["sequence", "strategy", "eps"],
    "sweep": ["factor", "value", "sequence", "strategy", "eps"],
    "exp1": ["source", "window", "eps"],
}
METRICS = {
    "summary": ["saving", "viol_rate", "viol_boundary", "viol_steady", "slack_q99_mean", "slack_q99_max",
                "exceed_frac", "err_mean", "alpha_err", "hh_prec_0.01", "hh_rec_0.01", "hh_prec_0.005", "hh_rec_0.005"],
    "exp1": ["alpha", "top10_share", "err_mean", "err_q99", "slack_q99", "hh_n_0.01", "hh_prec_0.01", "hh_rec_0.01",
             "hh_prec_0.005", "hh_rec_0.005", "c1_violations"],
}
METRICS["sweep"] = METRICS["summary"]


def load(dirs: list[Path], name: str) -> pd.DataFrame:
    frames = []
    for d in dirs:
        df = pd.read_csv(d / name)
        df.insert(0, "run", d.name)
        frames.append(df)
    return pd.concat(frames, ignore_index=True)


def aggregate(df: pd.DataFrame, keys: list[str], metrics: list[str]) -> pd.DataFrame:
    metrics = [m for m in metrics if m in df.columns]
    rows = []
    for k, g in df.groupby(keys, sort=False, dropna=False):
        row = dict(zip(keys, k if isinstance(k, tuple) else (k,)))
        row["n_seeds"] = g.run.nunique()
        for m in metrics:
            v = g[m].dropna().to_numpy(dtype=float)
            n = len(v)
            row[m] = v.mean() if n else np.nan
            row[f"{m}_std"] = v.std(ddof=1) if n > 1 else np.nan
            row[f"{m}_ci"] = stats.t.ppf(0.975, n - 1) * row[f"{m}_std"] / np.sqrt(n) if n > 1 else np.nan
        rows.append(row)
    return pd.DataFrame(rows)


def fmt(r: pd.Series, m: str, nd: int = 2) -> str:
    return f"{r[m]:.{nd}f} ± {r[f'{m}_ci']:.{nd}f}" if np.isfinite(r[f"{m}_ci"]) else f"{r[m]:.{nd}f}"


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("kind", choices=["exp1", "exp2"])
    ap.add_argument("dirs", nargs="+", type=Path, help="每個 seed 一個結果目錄")
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args(argv)
    args.out.mkdir(parents=True, exist_ok=True)

    if args.kind == "exp1":
        agg = aggregate(load(args.dirs, "exp1.csv"), KEYS["exp1"], METRICS["exp1"])
        agg.to_csv(args.out / "exp1_agg.csv", index=False)
        print(f"wrote {args.out / 'exp1_agg.csv'} ({len(agg)} rows)\n")
        z = agg[agg.source.str.startswith("zipf")]
        print("| 資料 | ε | n | α | slack_q99 | HH precision φ=0.01 |\n|---|---|---|---|---|---|")
        for _, r in z.iterrows():
            print(f"| {r.source} | {r.eps:g} | {r.n_seeds} | {fmt(r, 'alpha')} | {fmt(r, 'slack_q99', 3)} | {fmt(r, 'hh_prec_0.01')} |")
        m = agg[~agg.source.str.startswith("zipf")]
        if len(m):
            print("\nMAWI（各窗的 seed 間 CI 半寬，取最大值）：")
            for eps, g in m.groupby("eps"):
                print(f"  ε={eps:g}: slack_q99 {g.slack_q99.min():.3f}–{g.slack_q99.max():.3f}，CI 半寬 ≤ {g.slack_q99_ci.max():.3f}")
        return

    agg = aggregate(load(args.dirs, "summary.csv"), KEYS["summary"], METRICS["summary"])
    agg.to_csv(args.out / "summary_agg.csv", index=False)
    print(f"wrote {args.out / 'summary_agg.csv'} ({len(agg)} rows)\n")
    print("| 序列 | ε | 策略 | n | SRAM 節省 | 違反率 | HH precision | HH recall |\n|---|---|---|---|---|---|---|---|")
    for _, r in agg.sort_values(["sequence", "eps", "strategy"], ascending=[True, False, True]).iterrows():
        print(f"| {r.sequence} | {r.eps:g} | {r.strategy} | {r.n_seeds} | {fmt(r, 'saving')} | {fmt(r, 'viol_rate')} | "
              f"{fmt(r, 'hh_prec_0.01')} | {fmt(r, 'hh_rec_0.01')} |")

    sweep_dirs = [d for d in args.dirs if (d / "sweep.csv").exists()]
    if sweep_dirs:
        sw = aggregate(load(sweep_dirs, "sweep.csv"), KEYS["sweep"], METRICS["sweep"])
        sw.to_csv(args.out / "sweep_agg.csv", index=False)
        print(f"\nwrote {args.out / 'sweep_agg.csv'} ({len(sw)} rows, {len(sweep_dirs)} seeds)")


if __name__ == "__main__":
    main()
