"""畫實驗 2 的圖（讀 results/csv_exp2/ 的 summary.csv、epochs.csv、sweep.csv）-> results/figures_exp2/

F1  節省率 vs 違反率（每個點是一個策略；左下角最好）：adaptive 與靜態、oracle 的相對位置
F2  時間序列：α、w、靜態 w、slack_q99（y = 1 是 Theorem 1 的 bound）；階段交界以虛線標示
F3  HH precision vs 節省率（safety 掃描連成一條 Pareto 曲線）
F4  其他因素的掃描：取樣率、hold、α margin、epoch 長度 對 節省率與違反率的影響
2b（Mininet）的結果用 --mn-dir 指定後，F2 會多畫交換器實測的 w。
--agg-dir 指定 experiments/aggregate_seeds.py 的輸出時，F1、F3、F4 改用多個 seed 的平均值，並畫 95% CI 誤差棒；
F2 是單一 seed 的時間序列，仍讀 --dir。
"""

from __future__ import annotations

import argparse
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import pandas as pd  # noqa: E402

REPO = Path(__file__).resolve().parents[1]
def err(r, m):
    """r 有 m_ci 欄位（多 seed 彙整）時回傳 CI 半寬，否則 None。"""
    v = r.get(f"{m}_ci") if hasattr(r, "get") else None
    return None if v is None or pd.isna(v) else v


def errs(g, m):
    return g[f"{m}_ci"].fillna(0).to_numpy() if f"{m}_ci" in g.columns else None


MARK = {"static": "k*", "adaptive_oracle": "gD", "adaptive_lag": "bs", "adaptive": "ro", "oracle_fixed": "c^", "oracle_epoch": "mv"}


def f1(summ, out):
    seqs = sorted(summ.sequence.unique())
    eps = sorted(summ.eps.unique(), reverse=True)
    fig, axes = plt.subplots(len(seqs), len(eps), figsize=(4.2 * len(eps), 3.6 * len(seqs)), squeeze=False)
    for i, sq in enumerate(seqs):
        for j, e in enumerate(eps):
            ax = axes[i][j]
            for _, r in summ[(summ.sequence == sq) & (summ.eps == e)].iterrows():
                ax.errorbar(r.saving, r.viol_rate, xerr=err(r, "saving"), yerr=err(r, "viol_rate"),
                            fmt=MARK.get(r.strategy, "x"), ms=8, capsize=3, label=r.strategy)
            n = f" (mean ± 95% CI, {int(summ.n_seeds.min())} seeds)" if "n_seeds" in summ.columns else ""
            ax.set(title=f"{sq}, ε={e:g}{n}", xlabel="SRAM saving (1 − mean w / w_static)", ylabel="epochs with q99 error > εN",
                   xlim=(-0.05, 0.85), ylim=(-0.03, 0.5))
            if i == 0 and j == 0:
                ax.legend(fontsize=7)
    fig.tight_layout()
    fig.savefig(out / "exp2_F1_saving_vs_violation.png", dpi=150)


def f2(ep, out, mn=None):
    eps = sorted(ep.eps.unique(), reverse=True)[0]
    seqs = sorted(ep.sequence.unique())
    fig, axes = plt.subplots(3, len(seqs), figsize=(5.5 * len(seqs), 7), sharex="col", squeeze=False)
    for j, sq in enumerate(seqs):
        d = ep[(ep.sequence == sq) & (ep.eps == eps)]
        a = d[d.strategy == "adaptive"].sort_values("epoch")
        s = d[d.strategy == "static"].sort_values("epoch")
        axes[0][j].plot(a.epoch, a.alpha, "k-", label="true α")
        axes[0][j].plot(a.epoch, a.alpha_hat, "r.--", label="α̂ used (sampled)")
        axes[0][j].set(title=f"{sq}, ε={eps:g}", ylabel="α")
        axes[1][j].step(s.epoch, s.w, "k-", where="mid", label="static w")
        for name, c in (("adaptive", "r"), ("adaptive_oracle", "g"), ("oracle_epoch", "m")):
            g = d[d.strategy == name].sort_values("epoch")
            if len(g):
                axes[1][j].step(g.epoch, g.w, c + "-", where="mid", label=name)
        axes[1][j].set(ylabel="w (counters per row)")
        for name, c in (("static", "k"), ("adaptive", "r")):
            g = d[d.strategy == name].sort_values("epoch")
            axes[2][j].plot(g.epoch, g.slack_q99, c + "o-", ms=3, label=name)
        axes[2][j].axhline(1, color="gray", ls="--", lw=1)
        axes[2][j].set(xlabel="epoch", ylabel="q99 error / (εN)", yscale="log")
        for p in a[a.phase.diff().fillna(0) != 0].epoch:
            for ax in axes[:, j]:
                ax.axvline(p - 0.5, color="gray", ls=":", lw=1)
        if mn is not None and sq == seqs[0]:
            m = mn[(mn.strategy == "mn_adaptive_sw") & (mn.eps == eps)].sort_values("epoch")
            axes[1][j].plot(m.epoch, m.w, "bx", label="Mininet/BMv2 w")
        for ax in axes[:, j]:
            ax.legend(fontsize=7)
    fig.tight_layout()
    fig.savefig(out / "exp2_F2_timeseries.png", dpi=150)


def f3_f4(sw, out):
    seqs = sorted(sw.sequence.unique())
    eps = sorted(sw.eps.unique(), reverse=True)
    phi = [c for c in sw.columns if c.startswith("hh_prec_")][0]
    a = sw[sw.strategy == "adaptive"]
    st = sw[sw.strategy == "static"].drop_duplicates(["sequence", "eps", "factor"])

    s = a[a.factor == "safety"].sort_values("value")
    fig, axes = plt.subplots(1, len(seqs), figsize=(5 * len(seqs), 3.8), squeeze=False)
    for j, sq in enumerate(seqs):
        ax = axes[0][j]
        for e in eps:
            g = s[(s.sequence == sq) & (s.eps == e)]
            ax.errorbar(g.saving, g[phi], xerr=errs(g, "saving"), yerr=errs(g, phi), fmt="o-", capsize=3,
                        label=f"adaptive ε={e:g}")
            for _, r in g.iterrows():
                ax.annotate(f"{r.value:g}", (r.saving, r[phi]), fontsize=6, xytext=(2, 3), textcoords="offset points")
            b = st[(st.sequence == sq) & (st.eps == e)]
            if len(b):
                ax.axhline(b[phi].iloc[0], color="gray", ls=":", lw=1)
        ax.set(title=f"{sq} (labels = safety)", xlabel="SRAM saving", ylabel=f"HH precision ({phi.removeprefix('hh_prec_')}); dotted = static")
        ax.legend(fontsize=7)
    fig.tight_layout()
    fig.savefig(out / "exp2_F3_hh_precision_vs_saving.png", dpi=150)

    factors = [f for f in ("rate", "hold", "alpha_margin", "n") if f in set(a.factor)]
    if not factors:
        return
    fig, axes = plt.subplots(2, len(factors), figsize=(3.6 * len(factors), 6), squeeze=False)
    for j, f in enumerate(factors):
        g = a[a.factor == f]
        for sq in seqs:
            for e in eps:
                h = g[(g.sequence == sq) & (g.eps == e)].sort_values("value")
                axes[0][j].errorbar(h.value, h.saving, yerr=errs(h, "saving"), fmt="o-", capsize=3, label=f"{sq} ε={e:g}")
                axes[1][j].errorbar(h.value, h.viol_rate, yerr=errs(h, "viol_rate"), fmt="o-", capsize=3)
        axes[0][j].set(title=f, ylabel="SRAM saving")
        axes[1][j].set(xlabel=f, ylabel="violation rate")
        if f in ("rate", "n"):
            axes[0][j].set_xscale("log"); axes[1][j].set_xscale("log")
    axes[0][0].legend(fontsize=6)
    fig.tight_layout()
    fig.savefig(out / "exp2_F4_sweeps.png", dpi=150)


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dir", type=Path, default=REPO / "results" / "csv_exp2")
    ap.add_argument("--mn-dir", type=Path, default=None, help="2b 的輸出目錄（results/csv_exp2_mn）")
    ap.add_argument("--agg-dir", type=Path, default=None, help="多 seed 彙整的目錄（summary_agg.csv、sweep_agg.csv）")
    ap.add_argument("--out", type=Path, default=REPO / "results" / "figures_exp2")
    args = ap.parse_args(argv)
    args.out.mkdir(parents=True, exist_ok=True)
    summ, ep = pd.read_csv(args.dir / "summary.csv"), pd.read_csv(args.dir / "epochs.csv")
    mn = pd.read_csv(args.mn_dir / "epochs.csv") if args.mn_dir else None
    if args.agg_dir:
        summ = pd.read_csv(args.agg_dir / "summary_agg.csv")
    f1(summ, args.out)
    f2(ep, args.out, mn)
    n = 2
    sweep = args.agg_dir / "sweep_agg.csv" if args.agg_dir else args.dir / "sweep.csv"
    if sweep.exists():
        f3_f4(pd.read_csv(sweep), args.out)
        n += 2
    print(f"wrote {n} figures to {args.out}")


if __name__ == "__main__":
    main()
