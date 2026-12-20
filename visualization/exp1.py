"""畫實驗 1a 的圖（讀 results/csv_exp1/exp1.csv）-> results/figures_exp1/exp1_F*.png

F1  slack = (99% 分位誤差)/(εN) vs α，依 ε 分色；y = 1 是 Theorem 1 的 bound
F2  Heavy Hitter precision vs α（φ = 第一個門檻），依 ε 分色
F3  各資料點的 α 分布（真實 trace 落在哪個範圍）
合成 Zipf 用圓點，真實 trace（1a）用方塊，Mininet + BMv2（1b，source 以 mn_ 開頭）用三角形。
預設讀 exp1_all.csv（experiments/exp1_compare.py 合併 1a、1b 的結果）；沒有時讀 exp1.csv。
--agg-csv 指定 experiments/aggregate_seeds.py 的 exp1_agg.csv 時，1a 的點改用多個 seed 的平均值並畫 95% CI 誤差棒
（Zipf：流量與 hash 都換 seed；MAWI：只有 hash 換 seed），1b 的點仍取自 --csv。
"""

from __future__ import annotations

import argparse
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import pandas as pd  # noqa: E402

REPO = Path(__file__).resolve().parents[1]


def scatter(ax, df, y, eps_list):
    cmap = plt.get_cmap("viridis")
    for i, eps in enumerate(eps_list):
        c = cmap(i / max(1, len(eps_list) - 1))
        kinds = {"o": df.source.str.startswith("zipf"), "^": df.source.str.startswith("mn_")}
        kinds["s"] = ~(kinds["o"] | kinds["^"])
        for marker, sel in kinds.items():
            sub = df[(df.eps == eps) & sel]
            if f"{y}_ci" in sub.columns and sub[f"{y}_ci"].notna().any():
                ax.errorbar(sub.alpha, sub[y], xerr=sub["alpha_ci"].fillna(0), yerr=sub[f"{y}_ci"].fillna(0),
                            color=c, fmt=marker, ms=5, alpha=0.8, capsize=2, label=f"ε={eps}" if marker == "o" else None)
            else:
                ax.scatter(sub.alpha, sub[y], color=c, marker=marker, s=28, alpha=0.8,
                           label=f"ε={eps}" if marker == "o" else None)


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    d = REPO / "results" / "csv_exp1"
    ap.add_argument("--csv", type=Path, default=d / "exp1_all.csv" if (d / "exp1_all.csv").exists() else d / "exp1.csv")
    ap.add_argument("--agg-csv", type=Path, default=None, help="多 seed 彙整的 exp1_agg.csv")
    ap.add_argument("--out", type=Path, default=REPO / "results" / "figures_exp1")
    args = ap.parse_args(argv)
    df = pd.read_csv(args.csv)
    if args.agg_csv:
        df = pd.concat([pd.read_csv(args.agg_csv), df[df.source.str.startswith("mn_")]], ignore_index=True)
    args.out.mkdir(parents=True, exist_ok=True)
    eps_list = sorted(df.eps.unique(), reverse=True)

    fig, ax = plt.subplots(figsize=(6, 4))
    scatter(ax, df, "slack_q99", eps_list)
    ax.axhline(1, color="k", ls="--", lw=1, label="Theorem 1 bound")
    ax.set(xlabel="α (estimated Zipf exponent)", ylabel="99th pct error / (εN)", yscale="log")
    ax.legend(fontsize=8)
    fig.tight_layout()
    fig.savefig(args.out / "exp1_F1_slack_vs_alpha.png", dpi=150)

    phi = [c for c in df.columns if c.startswith("hh_prec_")][0]
    fig, ax = plt.subplots(figsize=(6, 4))
    scatter(ax, df, phi, eps_list)
    ax.set(xlabel="α", ylabel=f"HH precision (φ={phi.removeprefix('hh_prec_')})", ylim=(-0.02, 1.02))
    ax.legend(fontsize=8)
    fig.tight_layout()
    fig.savefig(args.out / "exp1_F2_hh_precision_vs_alpha.png", dpi=150)

    one = df[df.eps == eps_list[0]]
    fig, ax = plt.subplots(figsize=(6, 4))
    for name, g in one.groupby("source"):
        ax.hist(g.alpha.dropna(), bins=20, alpha=0.6, label=name) if len(g) > 1 else ax.axvline(g.alpha.iloc[0], color="gray", lw=1)
    ax.set(xlabel="α", ylabel="windows")
    ax.legend(fontsize=8)
    fig.tight_layout()
    fig.savefig(args.out / "exp1_F3_alpha_distribution.png", dpi=150)
    print(f"wrote 3 figures to {args.out}")


if __name__ == "__main__":
    main()
