"""畫 Theorem 1 重現實驗的圖（讀 experiments/theorem1.py 的輸出）。

    python3 visualization/theorem1.py      # -> results/figures/theorem1_F*.png
"""

from __future__ import annotations

import argparse
import math
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

REPO = Path(__file__).resolve().parents[1]

# 固定順序的 categorical palette（dataviz skill 預設 palette 的 slot 1–6，已驗證 CVD 分離）；
# 對比度不足 3:1 的顏色一律搭配不同 marker 與圖例，不只靠顏色辨識
DIST_STYLE = {
    "uniform":     ("#257de0", "o", "Uniform"),
    "zipf0.5":     ("#f47230", "s", "Zipf s=0.5"),
    "zipf1.0":     ("#00b894", "^", "Zipf s=1.0"),
    "zipf1.5":     ("#f2a600", "D", "Zipf s=1.5"),
    "zipf2.0":     ("#ee7fac", "v", "Zipf s=2.0"),
    "adversarial": ("#008a17", "P", "Adversarial"),
}
FAMILY_STYLE = {
    "pairwise":     ("#257de0", "o", "pairwise ((ax+b) mod p) mod w"),
    "crc32_salted": ("#f47230", "s", "salted CRC32"),
    "modulo":       ("#00b894", "^", "x mod w"),
}
INK, MUTED, GRID = "#1f1f1f", "#6b6b6b", "#e6e6e6"

plt.rcParams.update({
    "figure.dpi": 150, "savefig.dpi": 200, "savefig.bbox": "tight",
    "font.size": 9, "axes.titlesize": 10, "axes.labelsize": 9,
    "axes.edgecolor": MUTED, "axes.labelcolor": INK, "xtick.color": MUTED, "ytick.color": MUTED,
    "axes.grid": True, "grid.color": GRID, "grid.linewidth": 0.6,
    "axes.spines.top": False, "axes.spines.right": False,
    "lines.linewidth": 2, "lines.markersize": 6, "legend.frameon": False,
})


def legend_handles(style, with_bound=True):
    from matplotlib.lines import Line2D
    hs = [Line2D([], [], ls="--", color=INK, lw=1.2, label=r"bound $e^{-d}$ (= δ)")] if with_bound else []
    return hs + [Line2D([], [], color=c, marker=m, label=lab) for c, m, lab in style.values()]


def bound_line(ax, ds):
    ax.plot(ds, np.exp(-np.asarray(ds, float)), ls="--", color=INK, lw=1.2, label=r"bound $e^{-d}$ (= δ)")


def f1_failure_vs_d(df, out, only_eps=None):
    """C4：整體失敗率 vs d，各 ε 分面；only_eps 時只畫那一格（報告用的精簡版，檔名加 _eps<ε>）。"""
    pw = df[df.family == "pairwise"]
    eps_list = [only_eps] if only_eps is not None else sorted(pw.eps.unique(), reverse=True)
    size = (5.4, 3.6) if only_eps is not None else (3 * len(eps_list), 3.2)
    fig, axes = plt.subplots(1, len(eps_list), figsize=size, sharey=True)
    floor = 1 / (pw.R.iloc[0] * pw.Q.max())
    for ax, eps in zip(np.atleast_1d(axes), eps_list):
        sub = pw[pw.eps == eps]
        ds = sorted(sub.d.unique())
        bound_line(ax, ds)
        for dist, (c, m, lab) in DIST_STYLE.items():
            s = sub[(sub.dist == dist) & (sub.c4_fail > 0)].sort_values("d")
            if len(s):
                ax.plot(s.d, s.c4_fail, color=c, marker=m, label=lab)
        ax.axhline(floor, color=MUTED, ls=":", lw=1)
        ax.set_yscale("log")
        ax.set_ylim(floor / 3, 1)
        ax.set_xticks(ds)
        ax.set_title(f"ε = {eps}  (w = {sub.w.iloc[0]})")
        ax.set_xlabel("d (rows)")
    np.atleast_1d(axes)[0].set_ylabel(r"Pr[$\hat a_i - a_i > \varepsilon N$]")
    if only_eps is not None:
        fig.legend(handles=legend_handles(DIST_STYLE), loc="upper center", ncol=4, bbox_to_anchor=(0.5, -0.02), fontsize=8)
        fig.suptitle("C4: failure probability vs depth (pairwise)\n"
                     "zero-failure points omitted; dotted = 1/(R·Q) detection floor", y=1.06, fontsize=9)
        fig.savefig(out / f"theorem1_F1_failure_vs_d_eps{only_eps:g}.png")
    else:
        fig.legend(handles=legend_handles(DIST_STYLE), loc="upper center", ncol=7, bbox_to_anchor=(0.5, -0.02))
        fig.suptitle("C4: failure probability vs depth (pairwise). Zero-failure points omitted; "
                     "dotted line = 1/(R·Q) detection floor", y=1.02)
        fig.savefig(out / "theorem1_F1_failure_vs_d.png")
    plt.close(fig)


def f2_expectation(df, out):
    """C2：mean(X) / (‖a_{−i}‖₁/w)，應 ≤ 1（pairwise 取等號）。"""
    one = df[df.d == 1]
    fams = [f for f in FAMILY_STYLE if f in one.family.unique()]
    eps_list = sorted(one.eps.unique(), reverse=True)
    fig, axes = plt.subplots(1, len(fams), figsize=(4.2 * len(fams), 3.2))  # x mod w 偏離很大，各自 y 軸
    for ax, fam in zip(np.atleast_1d(axes), fams):
        sub = one[one.family == fam]
        x = np.arange(len(eps_list))
        for k, (dist, (c, m, lab)) in enumerate(DIST_STYLE.items()):
            s = sub[sub.dist == dist].set_index("eps")
            if not set(eps_list) <= set(s.index):
                continue  # 子集實驗（例如只跑 adversarial）沒有的分佈就略過
            s = s.loc[eps_list]
            xs = x + (k - 2.5) * 0.12
            ax.errorbar(xs, s.c2_mean_ratio, yerr=[s.c2_mean_ratio - s.c2_ci_lo, s.c2_ci_hi - s.c2_mean_ratio],
                        fmt=m, color=c, ms=5, lw=1, capsize=2, label=lab)
        ax.axhline(1, color=INK, ls="--", lw=1.2)
        ax.set_xticks(x, [str(e) for e in eps_list])
        ax.set_xlabel("ε")
        ax.set_title(FAMILY_STYLE[fam][2])
    np.atleast_1d(axes)[0].set_ylabel(r"$E[X_{i,j}]\;/\;(\|a_{-i}\|_1 / w)$")
    fig.legend(handles=legend_handles(DIST_STYLE, False), loc="upper center", ncol=6, bbox_to_anchor=(0.5, -0.02))
    fig.suptitle("C2: expected per-row overestimate relative to the pairwise bound (95% CI)", y=1.02)
    fig.savefig(out / "theorem1_F2_expectation.png")
    plt.close(fig)


def f3_cdf(hist, eps, d, out):
    """(â−a)/(εN) 的 CDF；x = 1 即 Theorem 1 的誤差門檻。"""
    sub = hist[(hist.family == "pairwise") & (hist.eps == eps) & (hist.d == d)]
    fig, ax = plt.subplots(figsize=(5.5, 3.6))
    for dist, (c, m, lab) in DIST_STYLE.items():
        s = sub[sub.dist == dist].sort_values("bin_lo")
        if not len(s):
            continue
        cdf = s["count"].cumsum() / s["count"].sum()
        xs = s.bin_hi.replace(np.inf, s.bin_lo.max() * 1.2)
        ax.step(xs, cdf, where="post", color=c, label=lab)
    delta = math.exp(-d)
    ax.axvline(1, color=INK, ls="--", lw=1.2, label=r"error = $\varepsilon N$")
    ax.axhline(1 - delta, color=MUTED, ls=":", lw=1, label=f"1 − δ = {1 - delta:.3f}")
    ax.set_xscale("log")
    ax.set_xlim(1e-4, 1e1)
    ax.set_ylim(0, 1.02)
    ax.set_xlabel(r"$(\hat a_i - a_i) / (\varepsilon N)$")
    ax.set_ylabel("CDF over (hash draw, query)")
    ax.set_title(f"Error distribution, pairwise, ε = {eps}, d = {d}")
    ax.legend(loc="lower right", fontsize=8)
    fig.savefig(out / "theorem1_F3_error_cdf.png")
    plt.close(fig)


def f4_error_vs_eps(df, d, out):
    """(1−δ) 分位誤差 /N vs ε；Theorem 1 說它 ≤ ε。"""
    sub = df[(df.family == "pairwise") & (df.d == d)]
    fig, ax = plt.subplots(figsize=(5.5, 3.6))
    es = np.array(sorted(sub.eps.unique()))
    ax.plot(es, es, ls="--", color=INK, lw=1.2, label=r"bound $\varepsilon$")
    for dist, (c, m, lab) in DIST_STYLE.items():
        s = sub[sub.dist == dist].sort_values("eps")
        ax.plot(s.eps, s.err_q1md, color=c, marker=m, label=lab)
    ax.set_xscale("log")
    ax.set_yscale("log")
    ax.set_xlabel("ε  (w = ⌈e/ε⌉)")
    ax.set_ylabel(r"$(1-\delta)$-quantile of $(\hat a_i - a_i)/N$")
    ax.set_title(f"Observed error vs ε, pairwise, d = {d} (δ = {math.exp(-d):.3f})")
    ax.legend(fontsize=8, ncol=2)
    fig.savefig(out / "theorem1_F4_error_vs_eps.png")
    plt.close(fig)


def f5_families(df, eps, out):
    """三種 hash family 的失敗率 vs d。"""
    dists = ["adversarial", "zipf1.0", "zipf2.0"]
    sub = df[df.eps == eps]
    dists = [x for x in dists if x in sub.dist.unique()]
    fig, axes = plt.subplots(1, len(dists), figsize=(3.6 * len(dists), 3.2), sharey=True)
    floor = 1 / (sub.R.iloc[0] * sub.Q.max())
    axes = np.atleast_1d(axes)
    for ax, dist in zip(axes, dists):
        s0 = sub[sub.dist == dist]
        ds = sorted(s0.d.unique())
        bound_line(ax, ds)
        for fam, (c, m, lab) in FAMILY_STYLE.items():
            s = s0[(s0.family == fam) & (s0.c4_fail > 0)].sort_values("d")
            if len(s):
                ax.plot(s.d, s.c4_fail, color=c, marker=m, label=lab)
        ax.axhline(floor, color=MUTED, ls=":", lw=1)
        ax.set_yscale("log")
        ax.set_ylim(floor / 3, 1)
        ax.set_xticks(ds)
        ax.set_xlabel("d (rows)")
        ax.set_title(DIST_STYLE[dist][2])
    axes[0].set_ylabel(r"Pr[$\hat a_i - a_i > \varepsilon N$]")
    fig.legend(handles=legend_handles(FAMILY_STYLE), loc="upper center", ncol=4, bbox_to_anchor=(0.5, -0.02))
    fig.suptitle(f"Hash family matters: failure probability vs d (ε = {eps})", y=1.02)
    fig.savefig(out / "theorem1_F5_hash_families.png")
    plt.close(fig)


def f6_independence(df, out):
    """C5：實測 d 列失敗率 vs 單列失敗率^d（列獨立時落在 y = x 上）。"""
    sub = df[(df.d >= 2) & (df.c4_fail > 0) & (df.c5_pred > 0) & (df.family != "modulo")]
    fig, ax = plt.subplots(figsize=(4.6, 4.2))
    lo = min(sub.c5_pred.min(), sub.c4_fail.min()) / 2
    ax.plot([lo, 1], [lo, 1], ls="--", color=INK, lw=1.2, label="y = x (independent rows)")
    for fam in ("pairwise", "crc32_salted"):
        c, m, lab = FAMILY_STYLE[fam]
        s = sub[sub.family == fam]
        ax.scatter(s.c5_pred, s.c4_fail, color=c, marker=m, s=22, alpha=0.8, label=lab,
                   edgecolors="white", linewidths=0.6)
    floor = 1 / (df.R.iloc[0] * df.Q.max())
    ax.axhline(floor, color=MUTED, ls=":", lw=1, label="1/(R·Q) detection floor")
    ax.set_xscale("log")
    ax.set_yscale("log")
    ax.set_xlabel(r"predicted: (single-row failure rate)$^d$")
    ax.set_ylabel("measured d-row failure rate")
    ax.set_title("C5: are the d rows independent?")
    ax.legend(fontsize=8, loc="upper left")
    fig.savefig(out / "theorem1_F6_independence.png")
    plt.close(fig)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--csv", type=Path, default=REPO / "results" / "csv")
    ap.add_argument("--out", type=Path, default=REPO / "results" / "figures")
    ap.add_argument("--eps", type=float, default=0.01, help="F3 / F5 與精簡版 F1 用的 ε")
    ap.add_argument("-d", type=int, default=3, help="F3 / F4 用的 d")
    args = ap.parse_args(argv)
    df = pd.read_csv(args.csv / "theorem1.csv")
    hist = pd.read_csv(args.csv / "theorem1_hist.csv")
    args.out.mkdir(parents=True, exist_ok=True)
    f1_failure_vs_d(df, args.out)
    if args.eps in set(df.eps):
        f1_failure_vs_d(df, args.out, only_eps=args.eps)   # 精簡版：只畫 --eps 那一格
    f2_expectation(df, args.out)
    f3_cdf(hist, args.eps, args.d, args.out)
    f4_error_vs_eps(df, args.d, args.out)
    f5_families(df, args.eps, args.out)
    f6_independence(df, args.out)
    print(f"wrote figures to {args.out}")


if __name__ == "__main__":
    main()
