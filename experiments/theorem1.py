"""重現 CM Sketch Theorem 1（純 Python 模擬，設計見 docs/theorem1-design.md）。

    python3 experiments/theorem1.py            # 完整版 R = 2000
    python3 experiments/theorem1.py --quick    # R = 200

輸出 results/csv/theorem1.csv（每組 family × dist × ε × d 一列）
與 results/csv/theorem1_hist.csv（(â−a)/(εN) 的直方圖，只存非零 bin）。
"""

from __future__ import annotations

import argparse
import csv
import math
import os
import sys
import time
from statistics import NormalDist
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

import numpy as np

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))

from metrics import HIST_EDGES, Theorem1Accumulator, row_errors  # noqa: E402
from sketches import FAMILIES  # noqa: E402
from traffic.synthetic import random_keys, zipf_counts  # noqa: E402

FAMILY_NAMES = ["pairwise", "crc32_salted", "modulo"]
DISTS = {"uniform": 0.0, "zipf0.5": 0.5, "zipf1.0": 1.0, "zipf1.5": 1.5, "zipf2.0": 2.0, "adversarial": None}
EPS = [0.1, 0.05, 0.01, 0.005, 0.001]
D_MAX = 5
N_ITEMS = 10_000
N_TOTAL = 1_000_000
N_ABSENT = 1_000
ADV_LIGHT = 1_000


def make_dataset(dist: str, eps: float, seed: int) -> tuple[np.ndarray, np.ndarray]:
    """回傳 (keys, counts)；最後 N_ABSENT 個 key 的 count 為 0（不在資料流中的 query）。

    非 adversarial 的分布與 ε 無關（同一個 seed），所以不同 ε、不同 family 看到的是同一份資料。
    """
    rng = np.random.default_rng(seed)
    if dist != "adversarial":
        keys = random_keys(N_ITEMS + N_ABSENT, rng)
        counts = np.concatenate([zipf_counts(N_ITEMS, N_TOTAL, DISTS[dist], rng),
                                 np.zeros(N_ABSENT, dtype=np.int64)])
        return keys, counts

    # m 個 heavy item 各自略大於 εN；light item 失敗 ⇔ 至少和一個 heavy 碰撞，單列失敗率 ≈ m/w ≈ 1/e
    m = math.ceil(1 / eps - 1e-9) - 1
    gap = 1 - eps * m  # > 0
    heavy = math.floor(2 * eps * ADV_LIGHT / gap) + 1  # 保證 heavy·gap > ε·L，即 heavy > εN
    keys = random_keys(m + ADV_LIGHT + N_ABSENT, rng)
    counts = np.concatenate([np.full(m, heavy), np.ones(ADV_LIGHT), np.zeros(N_ABSENT)]).astype(np.int64)
    N = int(counts.sum())
    assert heavy > eps * N, "heavy item 必須大於 εN"
    assert ADV_LIGHT <= eps * N, "只有 light item 碰撞時不應失敗"
    return keys, counts


def run_config(family: str, dist: str, eps: float, R: int, seed: tuple[int, ...],
               data_seed: int, z_pass: float, chunk: int = 100) -> tuple[list[dict], np.ndarray]:
    keys, counts = make_dataset(dist, eps, data_seed)
    w = math.ceil(math.e / eps)
    fam = FAMILIES[family]
    rng = np.random.default_rng(np.random.SeedSequence(seed))
    acc = Theorem1Accumulator(counts, eps, w, D_MAX)
    done = 0
    while done < R:
        T = min(chunk, R - done)
        X = row_errors([fam.sample(w, rng) for _ in range(T * D_MAX)], w, keys, counts)
        acc.add(X.reshape(T, D_MAX, -1))
        done += T
    meta = {"family": family, "dist": dist}
    return [meta | row for row in acc.summary(z_pass)], acc.hist


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--quick", action="store_true", help="R = 200")
    ap.add_argument("-R", type=int, default=None, help="hash 抽樣次數（覆蓋 --quick）")
    ap.add_argument("--seed", type=int, default=20051)
    ap.add_argument("--jobs", type=int, default=os.cpu_count())
    ap.add_argument("--families", nargs="+", default=FAMILY_NAMES, choices=FAMILY_NAMES)
    ap.add_argument("--dists", nargs="+", default=list(DISTS), choices=list(DISTS))
    ap.add_argument("--eps", nargs="+", type=float, default=EPS)
    ap.add_argument("--out", type=Path, default=REPO / "results" / "csv")
    args = ap.parse_args(argv)
    R = args.R or (200 if args.quick else 2000)

    configs = []
    for fi, fam in enumerate(args.families):
        for di, dist in enumerate(args.dists):
            for ei, eps in enumerate(args.eps):
                # seed 只由設定決定，和執行順序、job 數無關
                cfg_seed = (args.seed, FAMILY_NAMES.index(fam), list(DISTS).index(dist), int(round(eps * 1e6)))
                data_seed = args.seed * 1000 + list(DISTS).index(dist)
                configs.append((fam, dist, eps, R, cfg_seed, data_seed))

    # Bonferroni：每個 family 各有 len(configs)/len(families) × D_MAX 個檢定，整體 α = 0.05
    n_tests = len(configs) // len(args.families) * D_MAX
    z_pass = float(NormalDist().inv_cdf(1 - 0.05 / (2 * n_tests)))
    configs = [c + (z_pass,) for c in configs]

    print(f"{len(configs)} configs, R = {R}, jobs = {args.jobs}, z_pass = {z_pass:.2f}", flush=True)
    t0 = time.time()
    results = {}
    with ProcessPoolExecutor(max_workers=args.jobs) as ex:
        futs = {ex.submit(run_config, *c): c[:3] for c in configs}
        for i, f in enumerate(as_completed(futs), 1):
            results[futs[f]] = f.result()
            print(f"[{i}/{len(configs)}] {futs[f]}  {time.time() - t0:.0f}s", flush=True)

    args.out.mkdir(parents=True, exist_ok=True)
    rows, hist_rows = [], []
    for c in configs:
        summary, hist = results[c[:3]]
        rows += summary
        for k in range(D_MAX):
            for b in np.flatnonzero(hist[k]):
                hi = HIST_EDGES[b + 1] if b + 1 < len(HIST_EDGES) else math.inf
                hist_rows.append({"family": c[0], "dist": c[1], "eps": c[2], "d": k + 1,
                                  "bin_lo": HIST_EDGES[b], "bin_hi": hi, "count": int(hist[k, b])})

    for name, data in (("theorem1.csv", rows), ("theorem1_hist.csv", hist_rows)):
        with open(args.out / name, "w", newline="") as f:
            wr = csv.DictWriter(f, fieldnames=list(data[0]))
            wr.writeheader()
            wr.writerows(data)
    print(f"wrote {args.out / 'theorem1.csv'} ({len(rows)} rows), theorem1_hist.csv")

    # 簡要檢查：pairwise 是否全部通過
    pw = [r for r in rows if r["family"] == "pairwise"]
    for c in ("pass_c1", "pass_c2", "pass_c3", "pass_c4"):
        bad = [(r["dist"], r["eps"], r["d"]) for r in pw if not r[c]]
        print(f"pairwise {c}: {'OK' if not bad else f'FAIL {bad}'}")


if __name__ == "__main__":
    main()
