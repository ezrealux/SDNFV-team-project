"""彙整多個 seed 的結果：每組設定的平均值、標準差與 95% CI（t 分布，以 seed 為獨立樣本），並檢查 seed 規格。

每個目錄的 seed 由 CSV 的 seed 欄位與 run_<實驗>.json 確認（src/seeds.py），彙整前檢查：
  - 每個目錄都有 seed 紀錄，且兩者一致
  - 沒有重複的 seed
  - 包含 seeds.SPEC 規定的全部 seed（--allow-missing 時只警告）
  - 除了 seed、輸出目錄、速率等執行細節之外，各目錄的參數相同
任何一項不符就停止，不寫出結果。

    python3 experiments/aggregate_seeds.py exp2 results/csv_exp2 results/csv_exp2_seeds/seed*
    python3 experiments/aggregate_seeds.py exp2-sweep results/csv_exp2 results/csv_exp2_seeds/seed*
    python3 experiments/aggregate_seeds.py exp1 results/csv_exp1 results/csv_exp1_seeds/seed*
    python3 experiments/aggregate_seeds.py exp2-mn results/csv_exp2_mn results/csv_exp2_mn_seeds/seed*

輸出預設寫到 BASE_SEED 那個目錄對應的 <基準目錄>_seeds/（seeds.agg_dir），檔名見 KINDS。
欄位：分組鍵、n_seeds、seeds，每個指標 m 有 m（平均）、m_std、m_ci（95% CI 半寬）。
"""

from __future__ import annotations

import argparse
import sys
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd
from scipy import stats

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))

from seeds import BASE_SEED, SPEC, VOLATILE_ARGS, agg_dir, read_run_info, read_seed  # noqa: E402

EXP2_METRICS = ["saving", "viol_rate", "viol_boundary", "viol_steady", "slack_q99_mean", "slack_q99_max",
                "exceed_frac", "err_mean", "alpha_err", "hh_prec_0.01", "hh_rec_0.01", "hh_prec_0.005", "hh_rec_0.005"]
EXP1_METRICS = ["alpha", "top10_share", "err_mean", "err_q99", "slack_q99", "hh_n_0.01", "hh_prec_0.01", "hh_rec_0.01",
                "hh_prec_0.005", "hh_rec_0.005", "c1_violations"]


@dataclass(frozen=True)
class Kind:
    csv: str
    keys: tuple[str, ...]
    metrics: tuple[str, ...]
    out: str


KINDS = {
    "exp1": Kind("exp1.csv", ("source", "window", "eps"), tuple(EXP1_METRICS), "exp1_agg.csv"),
    "exp1-mn": Kind("exp1_mininet.csv", ("source", "eps"), tuple(EXP1_METRICS), "exp1_mininet_agg.csv"),
    "exp2": Kind("summary.csv", ("sequence", "strategy", "eps"), tuple(EXP2_METRICS), "summary_agg.csv"),
    "exp2-sweep": Kind("sweep.csv", ("factor", "value", "sequence", "strategy", "eps"), tuple(EXP2_METRICS), "sweep_agg.csv"),
    "exp2-mn": Kind("summary.csv", ("sequence", "strategy", "eps"), tuple(EXP2_METRICS), "summary_agg.csv"),
}


class SeedSpecError(Exception):
    pass


def check_dirs(kind: str, dirs: list[Path], allow_missing: bool = False) -> dict[Path, int]:
    """回傳 {目錄: seed}；不符合 seed 規格時丟出 SeedSpecError。"""
    k = KINDS[kind]
    seeds: dict[Path, int] = {}
    errors: list[str] = []
    for d in dirs:
        if not (d / k.csv).exists():
            errors.append(f"{d}：找不到 {k.csv}")
            continue
        try:
            seeds[d] = read_seed(d, kind, k.csv)
        except ValueError as e:
            errors.append(str(e))
    if errors:
        raise SeedSpecError("\n".join(errors))

    by_seed: dict[int, list[Path]] = {}
    for d, s in seeds.items():
        by_seed.setdefault(s, []).append(d)
    dup = {s: ds for s, ds in by_seed.items() if len(ds) > 1}
    if dup:
        raise SeedSpecError("seed 重複：" + "；".join(f"{s} 出現在 {', '.join(map(str, ds))}" for s, ds in dup.items()))

    missing = sorted(set(SPEC[kind]) - set(by_seed))
    if missing:
        msg = f"{kind} 的 seed 規格是 {list(SPEC[kind])}，缺少 {missing}"
        if not allow_missing:
            raise SeedSpecError(msg + "（只想看部分結果時加 --allow-missing）")
        print("警告：" + msg, file=sys.stderr)
    extra = sorted(set(by_seed) - set(SPEC[kind]))
    if extra:
        print(f"注意：{kind} 多了規格以外的 seed {extra}，一併彙整", file=sys.stderr)

    infos = {d: read_run_info(d, kind) for d in seeds}
    with_info = {d: i for d, i in infos.items() if i is not None}
    if with_info:
        ref_d, ref = next(iter(with_info.items()))
        ref_args = {a: v for a, v in ref["args"].items() if a not in VOLATILE_ARGS}
        diffs = []
        for d, info in with_info.items():
            args = {a: v for a, v in info["args"].items() if a not in VOLATILE_ARGS}
            bad = sorted(a for a in set(ref_args) | set(args) if ref_args.get(a) != args.get(a))
            if bad:
                diffs.append(f"{d} 與 {ref_d} 的參數不同：" + "、".join(f"{a}={args.get(a)!r}（{ref_args.get(a)!r}）" for a in bad))
        if diffs:
            raise SeedSpecError("\n".join(diffs))
    return seeds


def aggregate(df: pd.DataFrame, keys: list[str], metrics: list[str]) -> pd.DataFrame:
    metrics = [m for m in metrics if m in df.columns]
    rows = []
    for k, g in df.groupby(keys, sort=False, dropna=False):
        row = dict(zip(keys, k if isinstance(k, tuple) else (k,)))
        row["n_seeds"] = g.seed.nunique()
        row["seeds"] = " ".join(str(s) for s in sorted(g.seed.unique()))
        for m in metrics:
            v = g[m].dropna().to_numpy(dtype=float)
            n = len(v)
            row[m] = v.mean() if n else np.nan
            row[f"{m}_std"] = v.std(ddof=1) if n > 1 else np.nan
            row[f"{m}_ci"] = stats.t.ppf(0.975, n - 1) * row[f"{m}_std"] / np.sqrt(n) if n > 1 else np.nan
        rows.append(row)
    return pd.DataFrame(rows)


def load(kind: str, seeds: dict[Path, int]) -> pd.DataFrame:
    frames = []
    for d, s in seeds.items():
        df = pd.read_csv(d / KINDS[kind].csv)
        df["seed"] = s
        frames.append(df)
    return pd.concat(frames, ignore_index=True)


def fmt(r: pd.Series, m: str, nd: int = 2) -> str:
    return f"{r[m]:.{nd}f} ± {r[f'{m}_ci']:.{nd}f}" if np.isfinite(r[f"{m}_ci"]) else f"{r[m]:.{nd}f}"


def markdown(kind: str, agg: pd.DataFrame) -> str:
    if kind in ("exp2", "exp2-mn"):
        lines = ["| 序列 | ε | 策略 | n | SRAM 節省 | 違反率 | HH precision | HH recall |", "|---|---|---|---|---|---|---|---|"]
        for _, r in agg.sort_values(["sequence", "eps", "strategy"], ascending=[True, False, True]).iterrows():
            lines.append(f"| {r.sequence} | {r.eps:g} | {r.strategy} | {r.n_seeds} | {fmt(r, 'saving')} | {fmt(r, 'viol_rate')} | "
                         f"{fmt(r, 'hh_prec_0.01')} | {fmt(r, 'hh_rec_0.01')} |")
        return "\n".join(lines)
    if kind in ("exp1", "exp1-mn"):
        lines = ["| 資料 | ε | n | α | slack_q99 | HH precision φ=0.01 |", "|---|---|---|---|---|---|"]
        sel = agg[agg.source.str.startswith(("zipf", "mn_"))]
        for _, r in sel.iterrows():
            lines.append(f"| {r.source} | {r.eps:g} | {r.n_seeds} | {fmt(r, 'alpha')} | {fmt(r, 'slack_q99', 3)} | {fmt(r, 'hh_prec_0.01')} |")
        rest = agg[~agg.source.str.startswith(("zipf", "mn_"))]
        for eps, g in rest.groupby("eps"):
            lines.append(f"\n{g.source.iloc[0]}（{len(g)} 窗）ε={eps:g}：slack_q99 {g.slack_q99.min():.3f}–{g.slack_q99.max():.3f}，"
                         f"seed 間 CI 半寬 ≤ {g.slack_q99_ci.max():.3f}")
        return "\n".join(lines)
    return f"{len(agg)} 列"


def main(argv=None) -> pd.DataFrame:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("kind", choices=list(KINDS))
    ap.add_argument("dirs", nargs="+", type=Path, help="每個 seed 一個結果目錄")
    ap.add_argument("--out", type=Path, default=None, help="預設：<BASE_SEED 的目錄>_seeds/")
    ap.add_argument("--allow-missing", action="store_true", help="缺少規格中的 seed 時只警告")
    args = ap.parse_args(argv)
    try:
        seeds = check_dirs(args.kind, args.dirs, args.allow_missing)
    except SeedSpecError as e:
        raise SystemExit(f"seed 規格檢查未通過：\n{e}")
    k = KINDS[args.kind]
    agg = aggregate(load(args.kind, seeds), list(k.keys), list(k.metrics))
    base = [d for d, s in seeds.items() if s == BASE_SEED]
    if args.out is None and not base:
        raise SystemExit(f"沒有 seed {BASE_SEED} 的目錄，無法決定輸出位置；請用 --out 指定")
    out = args.out or agg_dir(base[0])
    out.mkdir(parents=True, exist_ok=True)
    agg.to_csv(out / k.out, index=False)
    print(f"seed {sorted(seeds.values())} 通過檢查；wrote {out / k.out} ({len(agg)} rows)\n")
    print(markdown(args.kind, agg))
    return agg


if __name__ == "__main__":
    main()
