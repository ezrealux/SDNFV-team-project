"""實驗 1a：不同偏斜度 α 下，CM Sketch 的真實誤差與 Heavy Hitter 偵測（純 Python 模擬，設計見 docs/exp1-design.md）。

資料來源（可混用）：
  --zipf 0.5 1.0 1.5 2.0         合成 Zipf（n 個 distinct key、N 個封包，s 即真值 α）
  --pcap a.pcap b.pcap.gz        真實 trace，依 --window-packets 切窗，每窗一個資料點

每個 (資料集, ε) 固定 d，重複抽 R 次 pairwise hash，量測：
  - 點查詢誤差 (â−a)/N 的分位數與平均（只看資料流內的 key）
  - slack = 觀察到的 99% 分位誤差 / (εN)：< 1 表示 w = ⌈e/ε⌉ 比實際需要的寬
  - Heavy Hitter（a ≥ φN）的 precision / recall；query 集合含不在資料流內的 key，用來量誤報

    python3 experiments/exp1_real_error.py --quick --zipf 0.5 1.0 1.5 2.0
    python3 experiments/exp1_real_error.py --pcap data/mawi.pcap.gz --window-packets 100000
"""

from __future__ import annotations

import argparse
import csv
import math
import os
import sys
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

import numpy as np

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))

from metrics import HIST_EDGES, estimate_alpha, hist_quantile, row_errors, top_share  # noqa: E402
from sketches import FAMILIES  # noqa: E402
from traffic.pcap_loader import load_src_ips, split_windows  # noqa: E402
from traffic.synthetic import random_keys, zipf_counts  # noqa: E402

EPS = [0.1, 0.05, 0.01, 0.005]
PHIS = [0.01, 0.005]
D = 4
N_ABSENT = 1000


def absent_keys(present: np.ndarray, n: int, rng: np.random.Generator) -> np.ndarray:
    """n 個不在 present 內的隨機 uint32 key（誤報 query）。"""
    seen = set(present.tolist())
    out: list[int] = []
    while len(out) < n:
        for x in rng.integers(1, 1 << 32, size=2 * n):
            x = int(x)
            if x not in seen:
                seen.add(x)
                out.append(x)
                if len(out) == n:
                    break
    return np.asarray(out, dtype=np.uint64)


def zipf_dataset(s: float, n_items: int, n_total: int, seed: int) -> tuple[np.ndarray, np.ndarray]:
    rng = np.random.default_rng(seed)
    counts = zipf_counts(n_items, n_total, s, rng)
    keys = random_keys(n_items, rng)
    nz = counts > 0
    return keys[nz], counts[nz]


def measure(keys: np.ndarray, counts: np.ndarray, eps: float, d: int, R: int, seed: tuple[int, ...],
            phis: list[float], family: str = "pairwise", chunk: int = 20) -> dict:
    """對一份資料集與一個 ε，回傳誤差與 HH 的統計列。keys/counts 只含資料流內的 key。"""
    n_present = len(keys)
    rng = np.random.default_rng(np.random.SeedSequence(seed))
    q_keys = np.concatenate([keys, absent_keys(keys, N_ABSENT, rng)])
    q_counts = np.concatenate([counts, np.zeros(N_ABSENT, dtype=np.int64)])
    N = int(counts.sum())
    w = math.ceil(math.e / eps)
    fam = FAMILIES[family]
    thr = eps * N
    present = np.arange(len(q_keys)) < n_present

    hist = np.zeros(len(HIST_EDGES), dtype=np.int64)
    err_sum, err_max, c1 = 0.0, 0, 0
    rec: dict[float, list[float]] = {p: [] for p in phis}
    prec_by: dict[float, list[float]] = {p: [] for p in phis}
    n_true_hh = {p: int((counts >= p * N).sum()) for p in phis}

    done = 0
    while done < R:
        T = min(chunk, R - done)
        X = row_errors([fam.sample(w, rng) for _ in range(T * d)], w, q_keys, q_counts).reshape(T, d, -1)
        E = X.min(axis=1)  # (T, Q)：d 列取最小的高估量，各 trial 用互不重疊的列
        c1 += int((E < 0).sum())
        Ep = E[:, present]
        err_sum += float(Ep.sum())
        err_max = max(err_max, int(Ep.max()))
        idx = np.searchsorted(HIST_EDGES, Ep.ravel() / thr, side="right") - 1
        hist += np.bincount(idx, minlength=len(HIST_EDGES))
        est = q_counts + E
        for p in phis:
            pred = est >= p * N
            true = q_counts >= p * N
            tp = (pred & true).sum(axis=1)
            npred = pred.sum(axis=1)
            ntrue = int(true.sum())
            prec_by[p] += [t / n for t, n in zip(tp, npred) if n > 0]
            if ntrue:
                rec[p] += list(tp / ntrue)
        done += T

    row = {
        "eps": eps, "w": w, "d": d, "R": R, "N": N, "n_distinct": n_present,
        "alpha": estimate_alpha(counts), "top10_share": top_share(counts, 10),
        "c1_violations": c1,
        "err_mean": err_sum / (R * n_present) / N,
        "err_q50": hist_quantile(hist, 0.5) * eps,
        "err_q90": hist_quantile(hist, 0.9) * eps,
        "err_q99": hist_quantile(hist, 0.99) * eps,
        "err_max": err_max / N,
    }
    row["slack_q99"] = row["err_q99"] / eps  # 99% 分位誤差佔 εN 的比例；< 1 代表實際誤差小於 bound
    for p in phis:
        row[f"hh_n_{p}"] = n_true_hh[p]
        row[f"hh_prec_{p}"] = float(np.mean(prec_by[p])) if prec_by[p] else math.nan
        row[f"hh_rec_{p}"] = float(np.mean(rec[p])) if rec[p] else math.nan
    return row


def run_job(source: str, window: int, keys: np.ndarray, counts: np.ndarray, eps: float, d: int, R: int,
            seed: tuple[int, ...], phis: list[float]) -> dict:
    return {"source": source, "window": window} | measure(keys, counts, eps, d, R, seed, phis)


def build_datasets(args) -> list[tuple[str, int, np.ndarray, np.ndarray]]:
    data: list[tuple[str, int, np.ndarray, np.ndarray]] = []
    for s in args.zipf:
        k, c = zipf_dataset(s, args.n_items, args.n_total, args.seed * 1000 + int(round(s * 100)))
        data.append((f"zipf{s}", 0, k, c))
    for path in args.pcap:
        stream = load_src_ips(path, args.max_packets)
        name = Path(path).name
        print(f"{name}: {len(stream)} IPv4 packets", flush=True)
        for i, (k, c) in enumerate(split_windows(stream, args.window_packets, args.max_windows)):
            data.append((name, i, k, c))
    return data


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--quick", action="store_true", help="R = 20")
    ap.add_argument("-R", type=int, default=None, help="hash 抽樣次數（預設 200；--quick 為 20）")
    ap.add_argument("--seed", type=int, default=20051)
    ap.add_argument("--jobs", type=int, default=os.cpu_count())
    ap.add_argument("--eps", nargs="+", type=float, default=EPS)
    ap.add_argument("--phi", nargs="+", type=float, default=PHIS, help="Heavy Hitter 門檻 φ（a ≥ φN）")
    ap.add_argument("-d", type=int, default=D)
    ap.add_argument("--zipf", nargs="*", type=float, default=[], help="合成 Zipf 的指數 s")
    ap.add_argument("--n-items", type=int, default=10_000, help="Zipf 的 distinct key 數")
    ap.add_argument("--n-total", type=int, default=100_000, help="Zipf 的封包數（建議與 --window-packets 相同）")
    ap.add_argument("--pcap", nargs="*", default=[], help="真實 trace（pcap，可 .gz）")
    ap.add_argument("--window-packets", type=int, default=100_000, help="每個時間窗的封包數")
    ap.add_argument("--max-windows", type=int, default=None, help="每個 pcap 最多取幾窗")
    ap.add_argument("--max-packets", type=int, default=None, help="每個 pcap 最多讀幾個 IPv4 封包")
    ap.add_argument("--out", type=Path, default=REPO / "results" / "csv_exp1")
    args = ap.parse_args(argv)
    if not args.zipf and not args.pcap:
        ap.error("至少指定 --zipf 或 --pcap")
    R = args.R or (20 if args.quick else 200)

    data = build_datasets(args)
    jobs = []
    for si, (name, win, k, c) in enumerate(data):
        for eps in args.eps:
            seed = (args.seed, si, int(round(eps * 1e6)))
            jobs.append((name, win, k, c, eps, args.d, R, seed, args.phi))
    print(f"{len(data)} datasets × {len(args.eps)} ε = {len(jobs)} jobs, R = {R}, jobs = {args.jobs}", flush=True)

    t0 = time.time()
    results = {}
    with ProcessPoolExecutor(max_workers=args.jobs) as ex:
        futs = {ex.submit(run_job, *j): i for i, j in enumerate(jobs)}
        for n, f in enumerate(as_completed(futs), 1):
            results[futs[f]] = f.result()
            r = results[futs[f]]
            print(f"[{n}/{len(jobs)}] {r['source']}#{r['window']} ε={r['eps']}  {time.time() - t0:.0f}s", flush=True)
    rows = [results[i] for i in range(len(jobs))]

    args.out.mkdir(parents=True, exist_ok=True)
    path = args.out / "exp1.csv"
    with open(path, "w", newline="") as f:
        wr = csv.DictWriter(f, fieldnames=list(rows[0]))
        wr.writeheader()
        wr.writerows(rows)
    print(f"wrote {path} ({len(rows)} rows)")
    bad = [r for r in rows if r["c1_violations"]]
    print("C1（不低估）:", "OK" if not bad else f"FAIL {[(r['source'], r['window'], r['eps']) for r in bad]}")


if __name__ == "__main__":
    main()
