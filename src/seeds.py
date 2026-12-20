"""seed 規格：所有實驗的 seed、輸出目錄與執行紀錄都由這裡決定（設計見 README「seed 規格」）。

- 每支實驗程式的 ``--seed`` 預設值都是 ``BASE_SEED``。
- 需要重複的實驗（``SPEC``）至少跑 ``SEEDS``；2a 另外加 ``EXTRA_SEEDS``。
- ``BASE_SEED`` 的結果放在基準目錄（例如 ``results/csv_exp2``），其他 seed 放在 ``<基準目錄>_seeds/seed<N>/``。
- 每次執行在輸出目錄寫 ``run_<實驗>.json``（實驗名稱、seed、全部參數），CSV 另有 ``seed`` 欄位。
  檔名帶實驗名稱，因為 2a 與 2c 共用同一個輸出目錄。
  ``experiments/aggregate_seeds.py`` 依這兩者確認每個目錄的 seed，不再靠推斷。
"""

from __future__ import annotations

import csv
import json
import sys
from pathlib import Path

BASE_SEED = 20051
SEEDS: tuple[int, ...] = (20051, 20052, 20053)
EXTRA_SEEDS: tuple[int, ...] = (20054, 20055)

# 每個需要重複的實驗至少要有的 seed。Theorem 1（Python 與 P4）不在此列：
# 它的機率是對 hash 抽樣而言，重複由 R 次 hash 抽樣承擔，只用 BASE_SEED。
SPEC: dict[str, tuple[int, ...]] = {
    "exp1": SEEDS,                  # 1a
    "exp1-mn": SEEDS,               # 1b（每個 seed 內另有 --passes 次送包）
    "exp2": SEEDS + EXTRA_SEEDS,    # 2a
    "exp2-sweep": SEEDS,            # 2c
    "exp2-mn": SEEDS,               # 2b
}

# run_<實驗>.json 中與 seed 無關、不同 seed 之間允許不同的參數
VOLATILE_ARGS = {"seed", "out", "jobs", "dry_run", "pps", "max_pps", "max_retries", "wait_margin"}


def out_dir(base: Path, seed: int) -> Path:
    """``BASE_SEED`` → base；其他 seed → ``<base>_seeds/seed<N>``。"""
    base = Path(base)
    return base if seed == BASE_SEED else base.parent / f"{base.name}_seeds" / f"seed{seed}"


def agg_dir(base: Path) -> Path:
    """彙整結果（*_agg.csv）的目錄。"""
    base = Path(base)
    return base.parent / f"{base.name}_seeds"


def _jsonable(v):
    if isinstance(v, Path):
        return str(v)
    if isinstance(v, (list, tuple)):
        return [_jsonable(x) for x in v]
    if isinstance(v, dict):
        return {k: _jsonable(x) for k, x in v.items()}
    return v


def run_file(experiment: str) -> str:
    return f"run_{experiment}.json"


def write_run_info(out: Path, experiment: str, args) -> None:
    """在輸出目錄寫 run_<實驗>.json：實驗名稱、seed、全部命令列參數。"""
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    info = {"experiment": experiment, "seed": int(args.seed),
            "args": {k: _jsonable(v) for k, v in sorted(vars(args).items())}, "argv": sys.argv[1:]}
    (out / run_file(experiment)).write_text(json.dumps(info, indent=1, ensure_ascii=False) + "\n")


def read_run_info(d: Path, experiment: str) -> dict | None:
    p = Path(d) / run_file(experiment)
    return json.loads(p.read_text()) if p.exists() else None


def read_seed(d: Path, experiment: str, csv_name: str) -> int:
    """目錄 d 的 seed：CSV 的 seed 欄位與 run_<實驗>.json；兩者不一致或都沒有時報錯。"""
    d = Path(d)
    seeds: set[int] = set()
    path = d / csv_name
    if path.exists():
        with open(path) as f:
            seeds |= {int(r["seed"]) for r in csv.DictReader(f) if r.get("seed") not in (None, "")}
    info = read_run_info(d, experiment)
    if info is not None:
        seeds.add(int(info["seed"]))
    if len(seeds) > 1:
        raise ValueError(f"{d}：CSV 與 {run_file(experiment)} 的 seed 不一致 {sorted(seeds)}")
    if not seeds:
        raise ValueError(f"{d}：{csv_name} 沒有 seed 欄位，也沒有 {run_file(experiment)}；"
                         f"請用目前的程式重跑（交換器實驗以同一個 --out 重跑即可從 raw/ 續跑，不必再送包）")
    return seeds.pop()


def with_seed(rows: list[dict], seed: int) -> list[dict]:
    """在每一列最前面加上 seed 欄位。"""
    return [{"seed": seed} | {k: v for k, v in r.items() if k != "seed"} for r in rows]
