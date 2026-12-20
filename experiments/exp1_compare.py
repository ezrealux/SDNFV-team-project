"""實驗 1c：彙整 1a（離線模擬）與 1b（BMv2 交換器）。

    just exp1-compare                         # 預設讀 results/csv_exp1/exp1.csv 與 results/csv_exp1_mn/

做兩件事：
  1. 交叉驗證：把 1b 每次送包的 ground truth（<mn-dir>/raw/）拿到離線模擬重播（R 次 hash 抽樣，遠多於交換器上的 trial 數），
     比較「交換器實測」與「同一份流量的模擬」的 slack_q99、平均誤差、HH precision。
     兩者使用相同的統計程式（metrics.ErrorHHAccumulator），差異只來自 hash 抽樣的隨機性。
  2. 合併：1a 與 1b 的列合併成 <out>/exp1_all.csv，visualization/exp1.py 直接讀它，把兩邊畫在同一張圖。

另外印出 Markdown 摘要表，貼進 docs/exp1-design.md。
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import sys
from pathlib import Path

import numpy as np

REPO = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(REPO / "src"), str(REPO / "experiments")]
from seeds import BASE_SEED  # noqa: E402

import exp1_real_error as e1  # noqa: E402
from metrics import ErrorHHAccumulator  # noqa: E402

TOL = (0.5, 2.0)  # 交換器 slack / 模擬 slack 落在這個範圍內視為一致（trial 數有限，bin 解析度約 6%）


def read_csv(path: Path) -> list[dict]:
    with open(path) as f:
        return list(csv.DictReader(f))


def load_truths(raw: Path) -> list[tuple[np.ndarray, np.ndarray]]:
    out = []
    for f in sorted(raw.glob("pass*.npz")):
        z = np.load(f)
        out.append((z["keys"], z["counts"]))
    return out


def compare_row(row: dict, mn_dir: Path, R: int, seed: int) -> dict:
    eps = float(row["eps"])
    name = f"{row['source'].removeprefix('mn_')}_eps{eps:g}"
    raw = mn_dir / "raw" / name
    params = json.loads((raw / "params.json").read_text())
    truths = load_truths(raw)
    if not truths:
        raise RuntimeError(f"{raw} 沒有任何送包資料")
    acc = ErrorHHAccumulator(eps, e1.PHIS)
    for k, (keys, counts) in enumerate(truths):
        e1.simulate_into(acc, keys, counts, eps, params["d"], R, (seed, k, int(round(eps * 1e6))), params["family"])
    sim = acc.summary()
    phi = e1.PHIS[0]
    ratio = float(row["slack_q99"]) / sim["slack_q99"] if sim["slack_q99"] else math.nan
    return {
        "source": row["source"], "eps": eps, "passes": len(truths), "alpha": float(row["alpha"]),
        "top10_share": float(row["top10_share"]),
        "slack_switch": float(row["slack_q99"]), "slack_sim": sim["slack_q99"], "slack_ratio": ratio,
        "err_mean_switch": float(row["err_mean"]), "err_mean_sim": sim["err_mean"],
        f"prec_switch_{phi}": float(row[f"hh_prec_{phi}"]), f"prec_sim_{phi}": sim[f"hh_prec_{phi}"],
        "c1_switch": int(row["c1_violations"]), "c1_sim": sim["c1_violations"],
        "agree": bool(TOL[0] <= ratio <= TOL[1]) if not math.isnan(ratio) else False,
    }


def merge_rows(sim_rows: list[dict], mn_rows: list[dict]) -> list[dict]:
    keys: list[str] = []
    for r in sim_rows + mn_rows:
        keys += [k for k in r if k not in keys]
    return [{k: r.get(k, "") for k in keys} for r in sim_rows + mn_rows]


def markdown(rows: list[dict]) -> str:
    phi = e1.PHIS[0]
    lines = ["| 情境 | ε | α | slack（交換器） | slack（模擬） | 比值 | HH precision（交換器 / 模擬） | 一致 |", "|---|---|---|---|---|---|---|---|"]
    for r in rows:
        lines.append(f"| {r['source']} | {r['eps']:g} | {r['alpha']:.2f} | {r['slack_switch']:.3f} | {r['slack_sim']:.3f} | "
                     f"{r['slack_ratio']:.2f} | {r[f'prec_switch_{phi}']:.2f} / {r[f'prec_sim_{phi}']:.2f} | {'是' if r['agree'] else '否'} |")
    return "\n".join(lines)


def main(argv=None) -> list[dict]:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--sim-csv", type=Path, default=REPO / "results" / "csv_exp1" / "exp1.csv", help="1a 的結果")
    ap.add_argument("--mn-dir", type=Path, default=REPO / "results" / "csv_exp1_mn", help="1b 的輸出目錄")
    ap.add_argument("--out", type=Path, default=REPO / "results" / "csv_exp1")
    ap.add_argument("-R", type=int, default=200, help="每次送包的 ground truth 上的模擬 trial 數")
    ap.add_argument("--seed", type=int, default=BASE_SEED)
    args = ap.parse_args(argv)

    mn_rows = read_csv(args.mn_dir / "exp1_mininet.csv")
    cmp_rows = [compare_row(r, args.mn_dir, args.R, args.seed) for r in mn_rows]
    args.out.mkdir(parents=True, exist_ok=True)
    for name, data in (("exp1_compare.csv", cmp_rows),
                       ("exp1_all.csv", merge_rows(read_csv(args.sim_csv), mn_rows) if args.sim_csv.exists() else mn_rows)):
        with open(args.out / name, "w", newline="") as f:
            wr = csv.DictWriter(f, fieldnames=list(data[0]))
            wr.writeheader()
            wr.writerows(data)
        print(f"wrote {args.out / name} ({len(data)} rows)")
    print()
    print(markdown(cmp_rows))
    bad = [r for r in cmp_rows if not r["agree"]]
    print(f"\n一致（比值在 {TOL}）：{len(cmp_rows) - len(bad)}/{len(cmp_rows)}")
    if any(r["c1_switch"] or r["c1_sim"] for r in cmp_rows):
        print("警告：有低估（C1 違反）")
    return cmp_rows


if __name__ == "__main__":
    main()
