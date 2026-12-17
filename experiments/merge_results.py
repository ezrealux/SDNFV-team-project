"""合併多個 theorem1 結果目錄，並印出可貼進 docs 的 Markdown 摘要表。

    python3 experiments/merge_results.py results/csv_p4_n20000 results/csv_p4_zipf ... --out results/csv_p4_all
    python3 experiments/merge_results.py results/csv_p4_n4000 --summary-only

- 合併 theorem1.csv、theorem1_hist.csv、p4_meta.csv（若有），寫到 --out，visualization/theorem1.py 可直接讀。
- 同一組 (family, dist, eps) 出現在多個目錄時直接報錯（例如 N 不同的兩次 adversarial ε=0.01），請分開合併。
- 摘要表：每組設定在 -d 的結果、失敗率 vs d、每組的執行資訊。
"""

from __future__ import annotations

import argparse
import math
from pathlib import Path

import pandas as pd

KEY = ["family", "dist", "eps"]


def load(dirs: list[Path], name: str) -> pd.DataFrame | None:
    parts = [pd.read_csv(d / name).assign(_src=d.name) for d in dirs if (d / name).exists()]
    return pd.concat(parts, ignore_index=True) if parts else None


def check_unique(df: pd.DataFrame) -> None:
    dup = df[df.duplicated(KEY + ["d"], keep=False)]
    if len(dup):
        bad = sorted(set(map(tuple, dup[KEY + ["_src"]].values.tolist())))
        raise SystemExit(f"同一組設定出現不只一次，請分開合併：{bad}")


def fmt(x: float, digits: int = 4) -> str:
    if isinstance(x, float) and (math.isnan(x) or math.isinf(x)):
        return str(x)
    return f"{x:.{digits}g}"


def table(headers: list[str], rows: list[list]) -> str:
    out = ["| " + " | ".join(headers) + " |", "|" + "---|" * len(headers)]
    out += ["| " + " | ".join(str(c) for c in r) + " |" for r in rows]
    return "\n".join(out)


def summary(df: pd.DataFrame, meta: pd.DataFrame | None, d: int) -> str:
    df = df.sort_values(["dist", "eps", "family"], ascending=[True, False, False])
    parts = []

    at = df[df.d == d]
    rows = []
    for _, r in at.iterrows():
        ratio = r.c4_fail / r.c5_pred if r.c5_pred > 0 else float("nan")
        passes = "".join("✓" if r[f"pass_c{k}"] else "✗" for k in (1, 2, 3, 4))
        rows.append([r.family, r.dist, r.eps, r.w, r.N, r.R, r.c1_violations,
                     f"{fmt(r.c2_mean_ratio)} ({fmt(r.c2_ci_lo)}–{fmt(r.c2_ci_hi)})",
                     fmt(r.c3_row_fail),
                     f"{fmt(r.c4_fail)} ({fmt(r.c4_ci_lo)}–{fmt(r.c4_ci_hi)})",
                     fmt(r.delta), fmt(r.c5_pred), fmt(ratio, 3), fmt(r.c4_worst_item), passes])
    parts.append(f"### 各組設定，d = {d}\n\n" + table(
        ["family", "dist", "ε", "w", "N", "R", "C1 低估", "C2 比值 (95% CI)", "C3 單列失敗率",
         "C4 失敗率 (95% CI)", "δ = e^-d", "C5 預測 p^d", "C4 / 預測", "最差單一項目", "C1–C4"], rows))

    rows = []
    for (dist, eps), g in df.groupby(["dist", "eps"], sort=False):
        fams = list(dict.fromkeys(g.family))
        for dd in sorted(g.d.unique()):
            row = [dist, eps, dd, fmt(math.exp(-dd))]
            for f in fams:
                r = g[(g.family == f) & (g.d == dd)].iloc[0]
                row += [fmt(r.c4_fail), fmt(r.c5_pred) if dd > 1 else ""]
            rows.append(row)
        heads = ["dist", "ε", "d", "e^-d"] + [h for f in fams for h in (f"{f} 失敗率", f"{f} 預測 p^d")]
        parts.append(f"### 失敗率 vs d：{dist}, ε = {eps}\n\n" + table(heads, rows))
        rows = []

    if meta is not None:
        cols = [c for c in ["family", "dist", "eps", "N", "Q", "w", "d", "trials", "retries",
                            "start_pps", "min_pps", "final_pps", "seconds_this_run"] if c in meta]
        m = meta.sort_values(["dist", "eps", "family"], ascending=[True, False, False])
        parts.append("### 執行資訊（retries 與 seconds_this_run 只記最後一段續跑）\n\n"
                     + table(cols, m[cols].values.tolist()))
    return "\n\n".join(parts)


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("dirs", nargs="+", type=Path)
    ap.add_argument("--out", type=Path, help="合併後的目錄（省略則只印摘要）")
    ap.add_argument("--summary-only", action="store_true")
    ap.add_argument("-d", type=int, default=4, help="摘要第一張表使用的 d")
    args = ap.parse_args(argv)

    df = load(args.dirs, "theorem1.csv")
    if df is None:
        raise SystemExit("找不到 theorem1.csv")
    check_unique(df)
    hist = load(args.dirs, "theorem1_hist.csv")
    meta = load(args.dirs, "p4_meta.csv")

    if args.out and not args.summary_only:
        args.out.mkdir(parents=True, exist_ok=True)
        df.drop(columns="_src").to_csv(args.out / "theorem1.csv", index=False)
        if hist is not None:
            hist.drop(columns="_src").to_csv(args.out / "theorem1_hist.csv", index=False)
        if meta is not None:
            meta.drop(columns="_src").to_csv(args.out / "p4_meta.csv", index=False)
        print(f"<!-- merged {len(args.dirs)} dirs -> {args.out} ({len(df)} rows) -->\n")

    print(summary(df, meta, args.d))


if __name__ == "__main__":
    main()