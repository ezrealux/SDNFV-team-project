"""依 seed 規格（src/seeds.py）跑完一個實驗的全部 seed，再彙整並檢查。

    just seeds exp2                 # 2a：SEEDS + EXTRA_SEEDS
    just seeds exp2-sweep           # 2c
    just seeds exp1                 # 1a（需要 data/mawi_F_20240115.pcap，見 just fetch-mawi）
    just exp1-mn-seeds              # 1b（Mininet + BMv2）
    just exp2-mn-seeds              # 2b（Mininet + BMv2），取樣率 0.01 與 0.1 兩組
    just seeds exp2 --dry-run       # 只列出會跑哪些 seed、輸出到哪裡

每個 seed 的輸出目錄由 seeds.out_dir 決定：BASE_SEED 放在基準目錄（例如 results/csv_exp2_mn），
其他 seed 放在 <基準目錄>_seeds/seed<N>/。已經有 run_<實驗>.json 且 seed 相符的目錄會跳過（--force 重跑）。
交換器實驗（exp1-mn、exp2-mn）若目錄裡有 raw/，會從 raw/ 續跑，不必再送包；舊版程式產生、沒有 seed 紀錄的結果，
以這個方式在原機器上重跑一次就會補上 seed 欄位與 run_<實驗>.json（raw/params.json 已記錄 seed，參數不符時會拒絕續跑）。

其餘參數原樣傳給實驗程式，接在預設參數之後（同一個選項以後面的為準），例如 ``just exp2-mn-seeds --pps 2000``。
"""

from __future__ import annotations

import argparse
import importlib
import sys
from dataclasses import dataclass
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(REPO / "src"), str(REPO / "experiments")]

import aggregate_seeds  # noqa: E402
from seeds import SPEC, out_dir, read_run_info  # noqa: E402

R = REPO / "results"


@dataclass(frozen=True)
class Variant:
    base: Path               # BASE_SEED 的輸出目錄
    argv: tuple[str, ...]    # 預設參數（不含 --seed、--out）


@dataclass(frozen=True)
class Experiment:
    module: str
    csv: str
    variants: tuple[Variant, ...]
    bench: bool = False      # main() 是否接受 bench（交換器實驗）


EXPERIMENTS = {
    "exp1": Experiment("exp1_real_error", "exp1.csv", (Variant(R / "csv_exp1", (
        "--pcap", "data/mawi_F_20240115.pcap", "--window-packets", "100000", "--zipf", "0.0", "0.5", "1.0", "1.5", "2.0")),)),
    "exp2": Experiment("exp2_offline", "summary.csv", (Variant(R / "csv_exp2", (
        "--sequence", "zipf", "mixed", "--eps", "0.01", "0.005", "-R", "50")),)),
    "exp2-sweep": Experiment("exp2_sweep", "sweep.csv", (Variant(R / "csv_exp2", (
        "--sequence", "zipf", "mixed", "--eps", "0.01", "0.005", "-R", "30")),)),
    "exp1-mn": Experiment("exp1_mininet", "exp1_mininet.csv", (Variant(R / "csv_exp1_mn", ("--passes", "10")),), bench=True),
    "exp2-mn": Experiment("exp2_mininet", "summary.csv", (
        Variant(R / "csv_exp2_mn", ("--eps", "0.01", "0.005", "--rate", "0.01")),
        Variant(R / "csv_exp2_mn_rate0.1", ("--eps", "0.01", "0.005", "--rate", "0.1")),
    ), bench=True),
}


def already_done(d: Path, kind: str, csv: str, seed: int) -> bool:
    info = read_run_info(d, kind)
    return info is not None and int(info["seed"]) == seed and (d / csv).exists()


def main(argv=None, bench=None, results_root: Path | None = None) -> dict[Path, list[Path]]:
    """回傳 {基準目錄: [各 seed 的目錄]}。bench、results_root 供測試以 FakeBench 與暫存目錄執行。"""
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter,
                                 allow_abbrev=False)   # 其餘參數原樣傳給實驗程式，不能被縮寫比對吃掉
    ap.add_argument("kind", choices=list(EXPERIMENTS))
    ap.add_argument("--seeds", nargs="+", type=int, default=None, help="預設為 seeds.SPEC 的規格；指定子集時彙整只警告缺少的 seed")
    ap.add_argument("--force", action="store_true", help="已完成的 seed 也重跑")
    ap.add_argument("--no-aggregate", action="store_true")
    ap.add_argument("--dry-run", action="store_true", help="只列出 seed 與輸出目錄")
    args, extra = ap.parse_known_args(argv)
    exp = EXPERIMENTS[args.kind]
    seeds = args.seeds or list(SPEC[args.kind])
    mod = importlib.import_module(exp.module)

    done: dict[Path, list[Path]] = {}
    for v in exp.variants:
        base = v.base if results_root is None else results_root / v.base.relative_to(R)
        dirs = []
        for s in seeds:
            d = out_dir(base, s)
            dirs.append(d)
            label = f"[{args.kind} seed {s}] {d}"
            if args.dry_run:
                print(f"{label}  {'（已完成，跳過）' if already_done(d, args.kind, exp.csv, s) else ''}")
                continue
            if not args.force and already_done(d, args.kind, exp.csv, s):
                print(f"{label}：已完成，跳過", flush=True)
                continue
            print(f"{label}：開始", flush=True)
            run_argv = [*v.argv, *extra, "--seed", str(s), "--out", str(d)]
            mod.main(run_argv, bench=bench) if exp.bench else mod.main(run_argv)
        done[base] = dirs
        if not args.dry_run and not args.no_aggregate:
            agg_argv = [args.kind, *map(str, dirs)] + (["--allow-missing"] if args.seeds else [])
            aggregate_seeds.main(agg_argv)
    return done


if __name__ == "__main__":
    main()
