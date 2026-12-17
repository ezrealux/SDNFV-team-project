"""實驗 2（adaptive sizing）的測試：策略、controller、離線閉環 2a、掃描 2c，以及 2b 的 FakeBench 端到端。
Mininet / BMv2 的實際執行無法在這裡測試。"""

import csv
import importlib.util
import math
import sys
from pathlib import Path

import numpy as np
import pytest

from adaptive import SampledAlpha, SlackTable, TrueAlpha, WidthPolicy
from adaptive.streams import mixed_schedule, zipf_schedule
from metrics import estimate_alpha
from metrics.epoch import eval_epoch
from sdn.controller import AdaptiveController, StaticController
from sdn.exp1_bench import PassFailed, PassResult
from traffic.mixed import plan_truth
from traffic.synthetic import random_keys, zipf_counts

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "experiments"))


def load(name):
    spec = importlib.util.spec_from_file_location(name, REPO / "experiments" / f"{name}.py")
    m = importlib.util.module_from_spec(spec)
    sys.modules[name] = m
    spec.loader.exec_module(m)
    return m


e2 = load("exp2_offline")
sweep = load("exp2_sweep")
mn2 = load("exp2_mininet")

ALPHA = np.array([0.0, 0.5, 1.0, 1.5, 2.0])
SLACK = np.array([0.4, 0.4, 0.3, 0.1, 0.01])


def make_table(margin=0.0, eps=0.05):
    return SlackTable(ALPHA, np.full(5, eps), SLACK, bin_width=0.5, alpha_margin=margin)


def write_slack_csv(path, eps=0.05):
    with open(path, "w", newline="") as f:
        wr = csv.writer(f)
        wr.writerow(["source", "alpha", "eps", "slack_q99"])
        for a, s in zip(ALPHA, SLACK):
            wr.writerow([f"zipf{a}", a, eps, s])


# ---- 策略 ----
def test_slack_table_envelope_and_margin():
    t = make_table(margin=0.0)
    assert t.slack_at(1.0, 0.05) == pytest.approx(0.3)
    assert t.slack_at(float("nan"), 0.05) == 1.0
    assert t.slack_at(9.0, 0.05) == pytest.approx(0.01)       # 超出範圍：最近的資料點
    # bin_width 0.5 → α=0.75 的範圍涵蓋 [0.5, 1.0]，取包絡線的最大值
    assert t.slack_at(0.75, 0.05) == pytest.approx(0.4)
    assert make_table(margin=0.5).slack_at(1.5, 0.05) >= 0.3  # margin 讓較小 α 的 slack 也被納入
    assert make_table().slack_at(1.0, 0.04) == pytest.approx(0.3)  # ε 取最接近的一組


def test_width_policy_quantum_clip_and_nan():
    p = WidthPolicy(0.05, make_table(), safety=1.5, w_min=16, quantum=8, hold=1)
    assert p.w_static == 55 and p.w == 55
    assert p.propose(float("nan")) == 55
    assert p.propose(0.0) == 40                      # 55 × 0.4 × 1.5 = 33 → 取整到 8 的倍數 = 40
    assert p.propose(2.0) == 16                      # 下限 w_min
    assert WidthPolicy(0.05, make_table(), safety=10, hold=1).propose(0.0) == 55   # 上限 w_static
    with pytest.raises(ValueError):
        WidthPolicy(0.0001, None)                    # ⌈e/ε⌉ > W_MAX


def test_width_policy_hysteresis():
    p = WidthPolicy(0.05, make_table(), safety=1.0, w_min=8, quantum=1, hold=2)
    assert p.update(2.0) == 55                       # 第一次建議縮小：不動
    w = p.update(2.0)
    assert w == 8                                    # 連續 2 次 → 縮
    assert p.update(0.0) == 22                       # 建議放大：立刻
    p.update(2.0)                                    # 單次縮小建議
    assert p.w == 22
    assert p.update(0.0) == 22 and p._down == []     # 放大建議清除縮小計數


# ---- α 估計與 controller ----
def test_alpha_estimators():
    rng = np.random.default_rng(0)
    c = zipf_counts(5000, 200_000, 1.2, rng)
    k = np.arange(5000, dtype=np.uint64)
    a_true, n = TrueAlpha().estimate(k, c)
    assert a_true == pytest.approx(estimate_alpha(c)) and n == 200_000
    a1, n1 = SampledAlpha(0.1).estimate(k, c, (1, 2))
    assert a1 == SampledAlpha(0.1).estimate(k, c, (1, 2))[0]          # 同 seed 可重現
    assert abs(a1 - 1.2) < 0.25 and 0.08 * 200_000 < n1 < 0.12 * 200_000
    assert SampledAlpha(1.0).estimate(k, c, (0,))[0] == pytest.approx(a_true)
    with pytest.raises(ValueError):
        SampledAlpha(0.0)


def test_controller_lags_one_epoch():
    rng = np.random.default_rng(0)
    k = random_keys(5000, rng)
    skewed = zipf_counts(5000, 100_000, 2.0, rng)
    ctl = AdaptiveController(WidthPolicy(0.05, make_table(), safety=1.0, w_min=8, quantum=1, hold=1), TrueAlpha())
    assert ctl.w == 55                               # 觀察前用靜態寬度
    dec = ctl.observe(k, skewed)
    assert dec.alpha_hat > 1.5 and ctl.w == dec.w_next < 55 and dec.sampled_pkts == 100_000
    s = StaticController(0.05)
    assert s.observe(k, skewed).w_next == 55 and s.w == 55


# ---- epoch 評估與序列 ----
def test_eval_epoch_monotone_in_w():
    rng = np.random.default_rng(0)
    k = random_keys(2000, rng)
    c = zipf_counts(2000, 50_000, 1.0, rng)
    nz = c > 0
    k, c = k[nz], c[nz]
    small = eval_epoch(k, c, 20, 0.05, 4, 20, (1,), [0.01])
    big = eval_epoch(k, c, 200, 0.05, 4, 20, (1,), [0.01])
    assert small["c1_violations"] == big["c1_violations"] == 0
    assert big["err_mean"] < small["err_mean"] and big["slack_q99"] < small["slack_q99"]
    assert 0 <= big["exceed_frac"] <= small["exceed_frac"] <= 1
    assert small["N"] == 50_000


def test_schedules():
    z = zipf_schedule([(0.5, 2), (2.0, 3)], 20_000, n_items=500)
    assert [e.phase for e in z] == [0, 0, 1, 1, 1] and [e.idx for e in z] == list(range(5))
    assert estimate_alpha(z[-1].counts) > estimate_alpha(z[0].counts) + 1
    assert all(int(e.counts.sum()) == 20_000 for e in z)
    m = mixed_schedule([("flat", 1), ("e90_k4", 2)], 6000, seed=3)
    assert [e.label for e in m] == ["flat", "e90_k4", "e90_k4"]
    assert estimate_alpha(m[1].counts) > estimate_alpha(m[0].counts)
    assert abs(int(m[1].counts.sum()) - 6000) < 100


# ---- 2a ----
def small_cfg(**kw):
    return e2.Config(R=6, **kw)


def test_run_all_offline():
    seqs = {"z": zipf_schedule([(0.5, 3), (2.0, 4)], 20_000, n_items=1000)}
    rows, summ = e2.run_all(seqs, [0.05], small_cfg(hold=1), make_table(), jobs=1, verbose=False)
    by = {s["strategy"]: s for s in summ}
    assert set(by) == {"static", "adaptive_oracle", "adaptive_lag", "adaptive", "oracle_fixed", "oracle_epoch"}
    assert not any(r["strategy"].startswith("grid") for r in rows)
    assert by["static"]["saving"] == 0 and by["static"]["w_mean"] == 55
    for s in summ:
        assert s["c1_violations"] == 0 and s["n_epochs"] == 7
    assert by["adaptive_oracle"]["saving"] > 0 and by["oracle_epoch"]["saving"] >= by["oracle_fixed"]["saving"] - 1e-9
    # lag 1：第一個 epoch 還沒有 α̂，一定用靜態 w；lag 0 的 oracle 第一個 epoch 就已縮小
    first = lambda s: min((r for r in rows if r["strategy"] == s), key=lambda r: r["epoch"])  # noqa: E731
    assert first("adaptive_lag")["w"] == 55 and math.isnan(first("adaptive_lag")["alpha_hat"])
    assert first("adaptive_oracle")["w"] < 55
    # 階段交界（第 3 個 epoch 起 α 由 0.5 變 2.0）：epoch t 的 w 依據 epoch t−1 的 α̂
    lag = sorted((r for r in rows if r["strategy"] == "adaptive_lag"), key=lambda r: r["epoch"])
    assert lag[3]["alpha_hat"] == pytest.approx(lag[2]["alpha"], abs=0.2) or lag[3]["alpha_hat"] < 1.0
    assert by["adaptive"]["sampled_frac"] == pytest.approx(0.01, rel=0.2)
    assert by["adaptive"]["n_boundary"] == 2


def test_main_writes_csv(tmp_path):
    slack = tmp_path / "slack.csv"
    write_slack_csv(slack)
    out = tmp_path / "out"
    rows, summ = e2.main(["--sequence", "mixed", "--eps", "0.05", "-R", "4", "--n-mixed", "6000", "--jobs", "1",
                          "--slack-csv", str(slack), "--out", str(out)])
    assert (out / "epochs.csv").exists() and (out / "summary.csv").exists()
    with open(out / "summary.csv") as f:
        assert {r["strategy"] for r in csv.DictReader(f)} >= {"static", "adaptive", "oracle_epoch"}
    with pytest.raises(SystemExit):
        e2.main(["--slack-csv", str(tmp_path / "missing.csv")])


# ---- 2c ----
def test_sweep_runs(tmp_path):
    slack = tmp_path / "slack.csv"
    write_slack_csv(slack)
    out = sweep.main(["--sequence", "zipf", "--eps", "0.05", "-R", "3", "--n-total", "10000", "--jobs", "1",
                      "--slack-csv", str(slack), "--out", str(tmp_path), "--factors", "hold", "rate"])
    assert {(r["factor"], r["value"]) for r in out} == {("hold", 1), ("hold", 2), ("hold", 4),
                                                         ("rate", 1.0), ("rate", 0.1), ("rate", 0.01), ("rate", 0.001)}
    assert sum(r["strategy"] == "static" for r in out) == 2    # 每個因素的第一個值附一組對照
    assert (tmp_path / "sweep.csv").exists()
    r1 = next(r for r in out if r["factor"] == "rate" and r["value"] == 1.0 and r["strategy"] == "adaptive")
    r2 = next(r for r in out if r["factor"] == "rate" and r["value"] == 0.001 and r["strategy"] == "adaptive")
    assert r1["sampled_frac"] == pytest.approx(1.0) and r2["sampled_frac"] < 0.01


# ---- 2b（FakeBench）----
class FakeBench:
    """依規劃算出 ground truth，register 取 golden model；記錄每次收到的 w；可設定前幾次送包失敗。"""

    def __init__(self, fail_first=0):
        self.fail_first, self.calls, self.ws = fail_first, 0, []

    def run_pass(self, plan, w, family, hashes, wait_margin=30.0):
        self.calls += 1
        self.ws.append(w)
        if self.calls <= self.fail_first:
            raise PassFailed("fake drop")
        keys, counts = plan_truth(plan)
        return PassResult(keys, counts, mn2.mn1.golden_registers(hashes, w, keys, counts), int(counts.sum()), {})


def mn_argv(tmp_path, **kw):
    slack = tmp_path / "slack.csv"
    write_slack_csv(slack)
    argv = ["--out", str(tmp_path / "mn"), "--phases", "flat:2", "e90_k4:2", "--eps", "0.05", "-R", "6",
            "--n-mixed", "6000", "--pps", "3000", "--slack-csv", str(slack), "--safety", "1.0", "--hold", "1"]
    for k, v in kw.items():
        argv += [f"--{k}", str(v)]
    return argv


def test_mininet_loop_end_to_end_and_resume(tmp_path):
    bench = FakeBench()
    rows, summ = mn2.main(mn_argv(tmp_path), bench=bench)
    assert bench.calls == 4 and bench.ws[0] == 55                       # 第一個 epoch：靜態寬度
    assert all(w <= 55 for w in bench.ws) and min(bench.ws) < 55        # 偏斜後縮小
    assert {s["strategy"] for s in summ} == {"mn_adaptive_sw", "mn_adaptive", "mn_static"}
    sw = [r for r in rows if r["strategy"] == "mn_adaptive_sw"]
    sim = [r for r in rows if r["strategy"] == "mn_adaptive"]
    assert [r["w"] for r in sw] == bench.ws == [r["w"] for r in sim]    # 交換器用的 w = 離線重播的 w
    assert all(r["c1_violations"] == 0 for r in rows) and all(r["R"] == 2 for r in sw)
    st = [r for r in rows if r["strategy"] == "mn_static"]
    assert all(r["w"] == 55 and r["saving"] == 0 for r in st)
    assert (tmp_path / "mn" / "raw" / "eps0.05").glob("epoch*.npz")

    again = FakeBench()
    rows2, _ = mn2.main(mn_argv(tmp_path), bench=again)                 # 續跑：全部重播，不再送包
    assert again.calls == 0
    for a, b in zip(rows, rows2):
        assert a["strategy"] == b["strategy"] and a["slack_q99"] == b["slack_q99"] and a["w"] == b["w"]


def test_mininet_resume_rejects_changed_params(tmp_path):
    mn2.main(mn_argv(tmp_path), bench=FakeBench())
    with pytest.raises(RuntimeError):
        mn2.main(mn_argv(tmp_path, safety=2.0), bench=FakeBench())


def test_mininet_retry(tmp_path):
    bench = FakeBench(fail_first=2)
    mn2.main(mn_argv(tmp_path, phases="flat:1"), bench=bench)
    assert bench.calls == 3 and bench.ws == [55, 55, 55]                 # 前 2 次失敗後重試成功，w 不變


def test_mininet_dry_run_and_bad_phase(tmp_path, capsys):
    mn2.main(["--dry-run"])
    assert "個 epoch" in capsys.readouterr().out
    with pytest.raises(SystemExit):
        mn2.parse_phases(["nope:3"])
