"""1b / 1c 的離線測試：以 FakeBench（Python golden model 充當交換器）取代 Mininet，驗證規劃、統計、重試、續跑與比對流程。
Mininet / BMv2 / iperf3 的實際執行無法在這裡測試。"""

import csv
import importlib.util
import json
import math
import sys
from pathlib import Path

import numpy as np
import pytest
from scapy.all import IP, UDP, Ether, wrpcap

from sdn.exp1_bench import PassFailed, PassResult
from traffic.mixed import ELEPHANT_BASE, SCENARIOS, Scenario, plan_traffic, truth_from_captures
from traffic.synthetic import ip_to_int

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "experiments"))


def load(name):
    spec = importlib.util.spec_from_file_location(name, REPO / "experiments" / f"{name}.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


mn = load("exp1_mininet")
cmp_ = load("exp1_compare")


def plan_counts(plan):
    """由規劃還原「應該送出」的 (keys, counts)，Elephant 以標稱速率 × 時間計。"""
    c = {ip_to_int(ip): n for ip, n in plan.mice}
    for e in plan.elephants:
        c[ip_to_int(e["ip"])] = e["pps"] * plan.duration
    keys = np.array(sorted(c), dtype=np.uint64)
    return keys, np.array([c[int(k)] for k in keys], dtype=np.int64)


class FakeBench:
    """依規劃算出 ground truth，register 取 golden model；可設定前幾次送包失敗。"""

    def __init__(self, fail_first=0):
        self.fail_first, self.calls, self.pps_seen = fail_first, 0, []

    def run_pass(self, plan, w, family, hashes, wait_margin=30.0):
        self.calls += 1
        self.pps_seen.append(plan.total_pps)
        if self.calls <= self.fail_first:
            raise PassFailed("fake drop")
        keys, counts = plan_counts(plan)
        regs = mn.golden_registers(hashes, w, keys, counts)
        return PassResult(keys, counts, regs, int(counts.sum()), {})


def test_plan_shares_and_budget():
    sc = SCENARIOS["e70_k4"]
    p = plan_traffic(sc, total_pps=3000, n_total=30_000, seed=1, max_pps=8000)
    assert p.duration == 10 and len(p.elephants) == 4
    assert sum(c for _, c in p.mice) == 9000                      # 30% 給 Mice
    assert sum(e["pps"] * p.duration for e in p.elephants) == pytest.approx(21_000, abs=40)
    assert [e["ip"] for e in p.elephants][0] == ELEPHANT_BASE + "1"
    assert len({e["port"] for e in p.elephants}) == 4
    assert p.elephants[0]["bps"] == p.elephants[0]["pps"] * 1000 * 8
    assert not {e["ip"] for e in p.elephants} & {ip for ip, _ in p.mice}
    with pytest.raises(ValueError):
        plan_traffic(sc, 9000, 30_000, 1, max_pps=8000)
    with pytest.raises(ValueError):
        plan_traffic(Scenario("bad", 0.5, 0, 0.0), 3000, 30_000, 1)


def test_plan_keeps_n_when_slowed_down():
    sc = SCENARIOS["e50_k2"]
    a = plan_traffic(sc, 3000, 30_000, 1)
    b = plan_traffic(sc, 1500, 30_000, 1)
    assert b.duration == 2 * a.duration and b.mice == a.mice      # 速率減半 → 時間加倍，N 與 Mice 分配不變


def test_plan_deterministic_and_mice_only():
    a = plan_traffic(SCENARIOS["flat"], 3000, 30_000, 7)
    assert a.elephants == [] and a.mice == plan_traffic(SCENARIOS["flat"], 3000, 30_000, 7).mice
    assert sum(c for _, c in a.mice) == 30_000


def test_truth_from_captures(tmp_path):
    f1, f2 = tmp_path / "a.pcap", tmp_path / "b.pcap"
    wrpcap(str(f1), [Ether() / IP(src="10.0.0.5", dst="10.0.0.9") / UDP()] * 3)
    wrpcap(str(f2), [Ether() / IP(src="10.0.0.5", dst="10.0.0.9") / UDP(), Ether() / IP(src="10.0.1.1", dst="10.0.0.9") / UDP()])
    keys, counts = truth_from_captures([f1, f2])
    assert dict(zip(keys.tolist(), counts.tolist())) == {ip_to_int("10.0.0.5"): 4, ip_to_int("10.0.1.1"): 1}
    assert len(truth_from_captures([])[0]) == 0


def test_pass_errors_matches_direct_computation():
    from sketches import FAMILIES
    rng = np.random.default_rng(0)
    keys = np.arange(1, 201, dtype=np.uint64)
    counts = rng.integers(1, 50, 200).astype(np.int64)
    w = 40
    hashes = [FAMILIES["pairwise"].sample(w, rng) for _ in range(8)]
    absent = np.arange(1000, 1020, dtype=np.uint64)
    regs = mn.golden_registers(hashes, w, keys, counts)
    q, n, E = mn.pass_errors(hashes, w, 4, regs, keys, counts, absent)
    assert n == 200 and E.shape == (2, 220) and (E >= 0).all()
    est0 = np.stack([regs[j][hashes[j](keys).astype(int)] for j in range(4)]).min(axis=0)
    assert np.array_equal(E[0, :200], est0 - counts)


def make_args(tmp_path, **kw):
    argv = ["--out", str(tmp_path), "--passes", "3", "--n-total", "6000", "--pps", "3000", "--scenarios", "flat", "e50_k2",
            "--eps", "0.05"]
    for k, v in kw.items():
        argv += [f"--{k}", str(v)]
    return argv


def test_end_to_end_with_fake_bench_and_resume(tmp_path):
    rows = mn.main(make_args(tmp_path), bench=FakeBench())
    assert [r["source"] for r in rows] == ["mn_flat", "mn_e50_k2"]
    for r in rows:
        assert r["c1_violations"] == 0 and r["R"] == 3 * 2 and r["w"] == math.ceil(math.e / 0.05)
        assert 0 < r["slack_q99"] < 1.5 and r["hh_rec_0.01"] in (1.0, math.nan) or math.isnan(r["hh_rec_0.01"])
    assert rows[1]["alpha"] != rows[0]["alpha"]
    assert (tmp_path / "exp1_mininet.csv").exists() and len(list((tmp_path / "raw").glob("*/pass*.npz"))) == 6

    again = FakeBench()
    rows2 = mn.main(make_args(tmp_path), bench=again)               # 續跑：全部重播，不會再送包
    assert again.calls == 0
    for a, b in zip(rows, rows2):
        assert a["slack_q99"] == b["slack_q99"] and a["err_mean"] == b["err_mean"]


def test_retry_and_slowdown(tmp_path):
    bench = FakeBench(fail_first=2)
    mn.main(make_args(tmp_path, scenarios="flat", passes=1, **{"max-retries": 3}), bench=bench)
    assert bench.calls == 3 and bench.pps_seen[0] == 3000 and bench.pps_seen[-1] <= 2400   # 連續失敗 2 次 → 降 20%；實際速率不超過要求


def test_gives_up_after_max_retries(tmp_path):
    with pytest.raises(RuntimeError):
        mn.main(make_args(tmp_path, scenarios="flat", passes=1, **{"max-retries": 1}), bench=FakeBench(fail_first=99))


def test_params_mismatch_refuses_to_resume(tmp_path):
    mn.main(make_args(tmp_path, scenarios="flat", passes=1), bench=FakeBench())
    with pytest.raises(RuntimeError):
        mn.main(make_args(tmp_path, scenarios="flat", passes=1, **{"n-total": 7000}), bench=FakeBench())


def test_dry_run_needs_no_bench(tmp_path, capsys):
    assert mn.main(["--dry-run"]) == []
    out = capsys.readouterr().out
    assert "flat" in out and "e90_k4" in out and "小時" in out


def test_compare_replays_ground_truth(tmp_path):
    mn.main(make_args(tmp_path), bench=FakeBench())
    sim_csv = tmp_path / "sim.csv"
    sim_csv.write_text("source,window,eps,alpha\nzipf1.0,0,0.05,1.0\n")
    rows = cmp_.main(["--sim-csv", str(sim_csv), "--mn-dir", str(tmp_path), "--out", str(tmp_path / "cmp"), "-R", "20"])
    assert len(rows) == 2 and all(r["c1_switch"] == 0 and r["c1_sim"] == 0 for r in rows)
    assert all(r["passes"] == 3 for r in rows)
    # FakeBench 的 register 就是 golden model，所以兩邊是同一個分佈，比值應該接近 1
    assert all(0.5 <= r["slack_ratio"] <= 2 for r in rows) and all(r["agree"] for r in rows)
    merged = list(csv.DictReader(open(tmp_path / "cmp" / "exp1_all.csv")))
    assert [r["source"] for r in merged] == ["zipf1.0", "mn_flat", "mn_e50_k2"]
    assert "slack（交換器）" in cmp_.markdown(rows)


def test_actual_rate_never_exceeds_requested():
    for pps in (3000, 2500, 2400, 1999, 777):
        p = plan_traffic(SCENARIOS["e50_k2"], pps, 30_000, 1)
        assert p.total_pps <= pps * 1.02, (pps, p.total_pps)    # 2% 為 Elephant 速率取整的誤差
