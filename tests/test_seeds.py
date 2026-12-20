"""seed 規格（src/seeds.py）、多 seed 執行（experiments/run_seeds.py）與彙整檢查（experiments/aggregate_seeds.py）的測試。
交換器實驗以 FakeBench（Python golden model 充當交換器）代替 Mininet。"""

import csv
import json
import sys
from pathlib import Path

import pandas as pd
import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(REPO / "src"), str(REPO / "experiments"), str(Path(__file__).parent)]

import seeds  # noqa: E402
import test_exp1_mininet as t1  # noqa: E402  FakeBench（1b）
import test_exp2 as t2  # noqa: E402  FakeBench（2b）、write_slack_csv

import aggregate_seeds as agg  # noqa: E402
import run_seeds  # noqa: E402


def read_rows(path):
    with open(path) as f:
        return list(csv.DictReader(f))


def mn2_argv(slack, **kw):
    argv = ["--phases", "flat:1", "e90_k4:1", "--eps", "0.05", "-R", "4", "--n-mixed", "6000",
            "--slack-csv", str(slack), "--safety", "1.0", "--hold", "1"]
    for k, v in kw.items():
        argv += [f"--{k}", str(v)]
    return argv


@pytest.fixture
def slack(tmp_path):
    p = tmp_path / "slack.csv"
    t2.write_slack_csv(p)
    return p


# ---- 第 1 層：規格與目錄 ----
def test_spec_and_out_dir(tmp_path):
    assert seeds.BASE_SEED == seeds.SEEDS[0] == 20051
    assert all(set(seeds.SEEDS) <= set(s) for s in seeds.SPEC.values())
    assert seeds.SPEC["exp2"] == seeds.SEEDS + seeds.EXTRA_SEEDS
    base = tmp_path / "csv_exp2_mn"
    assert seeds.out_dir(base, 20051) == base
    assert seeds.out_dir(base, 20052) == tmp_path / "csv_exp2_mn_seeds" / "seed20052"
    assert seeds.agg_dir(base) == tmp_path / "csv_exp2_mn_seeds"


def test_seed_defaults_come_from_spec():
    for name in ("exp1_real_error", "exp2_offline", "exp1_mininet", "exp2_mininet", "theorem1"):
        src = (REPO / "experiments" / f"{name}.py").read_text()
        assert "20051" not in src, f"{name} 寫死了 seed"
    assert t2.mn2.build_parser().parse_args([]).seed == seeds.BASE_SEED
    assert t2.e2.Config().seed == seeds.BASE_SEED


# ---- 第 2、3 層：2b 全部 seed（FakeBench）----
def test_exp2_mn_all_seeds_recorded_and_aggregated(tmp_path, slack):
    bench = t2.FakeBench()
    done = run_seeds.main(["exp2-mn", *mn2_argv(slack)], bench=bench, results_root=tmp_path)
    assert bench.calls == 2 * 3 * 2                                  # 2 種取樣率 × 3 個 seed × 2 個 epoch
    assert set(done) == {tmp_path / "csv_exp2_mn", tmp_path / "csv_exp2_mn_rate0.1"}
    for base, dirs in done.items():
        assert dirs == [seeds.out_dir(base, s) for s in seeds.SEEDS]
        for d, s in zip(dirs, seeds.SEEDS):
            rows = read_rows(d / "summary.csv")
            assert {r["seed"] for r in rows} == {str(s)}               # CSV 有 seed 欄位
            assert {r["seed"] for r in read_rows(d / "epochs.csv")} == {str(s)}
            info = json.loads((d / "run_exp2-mn.json").read_text())
            assert info["seed"] == s and info["experiment"] == "exp2-mn" and info["args"]["eps"] == [0.05]
        a = pd.read_csv(seeds.agg_dir(base) / "summary_agg.csv")
        assert (a.n_seeds == 3).all() and set(a.seeds) == {"20051 20052 20053"}
        assert {"saving_ci", "viol_rate_ci", "hh_prec_0.01_ci"} <= set(a.columns)
    rate = {base: json.loads((dirs[0] / "run_exp2-mn.json").read_text())["args"]["rate"] for base, dirs in done.items()}
    assert rate == {tmp_path / "csv_exp2_mn": 0.01, tmp_path / "csv_exp2_mn_rate0.1": 0.1}

    again = t2.FakeBench()
    run_seeds.main(["exp2-mn", *mn2_argv(slack)], bench=again, results_root=tmp_path)
    assert again.calls == 0                                          # 已完成的 seed 跳過


def test_legacy_result_gets_seed_by_resuming_raw(tmp_path, slack):
    """舊版程式的結果沒有 seed 紀錄：彙整拒絕；在原機器上以同一個 --out 重跑，從 raw/ 續跑補上紀錄，不再送包。"""
    base = tmp_path / "csv_exp2_mn"
    run_seeds.main(["exp2-mn", *mn2_argv(slack)], bench=t2.FakeBench(), results_root=tmp_path)
    for f in (base / "summary.csv", base / "epochs.csv"):            # 模擬舊版輸出：沒有 seed 欄位、沒有 run json
        df = pd.read_csv(f).drop(columns="seed")
        df.to_csv(f, index=False)
    (base / "run_exp2-mn.json").unlink()
    dirs = [seeds.out_dir(base, s) for s in seeds.SEEDS]
    with pytest.raises(agg.SeedSpecError, match="沒有 seed 欄位"):
        agg.check_dirs("exp2-mn", dirs)

    bench = t2.FakeBench()
    run_seeds.main(["exp2-mn", *mn2_argv(slack)], bench=bench, results_root=tmp_path)
    assert bench.calls == 0                                          # 全部由 raw/ 重播
    assert agg.check_dirs("exp2-mn", dirs) == dict(zip(dirs, seeds.SEEDS))


def test_resume_with_wrong_seed_is_rejected(tmp_path, slack):
    """raw/params.json 記錄了 seed：拿別的 seed 續跑同一個目錄會被拒絕。"""
    out = tmp_path / "mn"
    t2.mn2.main([*mn2_argv(slack), "--out", str(out)], bench=t2.FakeBench())
    with pytest.raises(RuntimeError, match="參數與這次不同"):
        t2.mn2.main([*mn2_argv(slack), "--out", str(out), "--seed", "20052"], bench=t2.FakeBench())


# ---- 第 4 層：彙整時的檢查 ----
def run_one(out, slack, seed, **kw):
    t2.mn2.main([*mn2_argv(slack, **kw), "--seed", str(seed), "--out", str(out)], bench=t2.FakeBench())
    return out


def test_aggregate_rejects_missing_duplicate_and_mismatched(tmp_path, slack):
    a = run_one(tmp_path / "a", slack, 20051)
    b = run_one(tmp_path / "b", slack, 20052)
    c = run_one(tmp_path / "c", slack, 20053)
    assert sorted(agg.check_dirs("exp2-mn", [a, b, c]).values()) == list(seeds.SEEDS)

    with pytest.raises(agg.SeedSpecError, match="缺少 \\[20053\\]"):
        agg.check_dirs("exp2-mn", [a, b])
    assert agg.check_dirs("exp2-mn", [a, b], allow_missing=True)       # 只警告

    dup = run_one(tmp_path / "dup", slack, 20052)
    with pytest.raises(agg.SeedSpecError, match="seed 重複"):
        agg.check_dirs("exp2-mn", [a, b, c, dup])

    other = run_one(tmp_path / "other", slack, 20053, safety=2.0)
    with pytest.raises(agg.SeedSpecError, match="safety"):
        agg.check_dirs("exp2-mn", [a, b, other])

    fast = run_one(tmp_path / "fast", slack, 20053, pps=2000)          # 速率不同不算參數不同
    assert agg.check_dirs("exp2-mn", [a, b, fast])

    with pytest.raises(SystemExit, match="seed 規格檢查未通過"):
        agg.main(["exp2-mn", str(a), str(b)])


def test_aggregate_rejects_csv_and_run_json_disagreeing(tmp_path, slack):
    a = run_one(tmp_path / "a", slack, 20051)
    info = json.loads((a / "run_exp2-mn.json").read_text())
    info["seed"] = 20052
    (a / "run_exp2-mn.json").write_text(json.dumps(info))
    with pytest.raises(ValueError, match="不一致"):
        seeds.read_seed(a, "exp2-mn", "summary.csv")


# ---- 1b（FakeBench）與離線實驗 ----
def test_exp1_mn_all_seeds(tmp_path):
    bench = t1.FakeBench()
    argv = ["exp1-mn", "--scenarios", "flat", "e90_k4", "--passes", "1", "--n-total", "6000", "--eps", "0.05"]
    done = run_seeds.main(argv, bench=bench, results_root=tmp_path)
    assert bench.calls == 3 * 2
    (base, dirs), = done.items()
    for d, s in zip(dirs, seeds.SEEDS):
        assert {r["seed"] for r in read_rows(d / "exp1_mininet.csv")} == {str(s)}
    a = pd.read_csv(seeds.agg_dir(base) / "exp1_mininet_agg.csv")
    assert list(a.source) == ["mn_flat", "mn_e90_k4"] and (a.n_seeds == 3).all()


def test_offline_exp2_all_seeds(tmp_path, slack):
    argv = ["exp2", "--sequence", "mixed", "--eps", "0.05", "-R", "3", "--n-mixed", "6000", "--jobs", "1",
            "--no-oracles", "--slack-csv", str(slack)]
    done = run_seeds.main(argv, results_root=tmp_path)
    (base, dirs), = done.items()
    assert len(dirs) == len(seeds.SPEC["exp2"]) == 5
    a = pd.read_csv(seeds.agg_dir(base) / "summary_agg.csv")
    assert (a.n_seeds == 5).all()


def test_seed_subset_and_dry_run(tmp_path, slack, capsys):
    argv = ["exp2-mn", *mn2_argv(slack), "--seeds", "20051", "20052"]
    run_seeds.main([*argv, "--dry-run"], bench=t2.FakeBench(), results_root=tmp_path)
    assert "seed 20052" in capsys.readouterr().out and not (tmp_path / "csv_exp2_mn").exists()
    run_seeds.main(argv, bench=t2.FakeBench(), results_root=tmp_path)   # 子集：彙整只警告缺少 20053
    assert "缺少 [20053]" in capsys.readouterr().err
