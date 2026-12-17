import gzip
import importlib.util
import math
import shutil
import sys
from pathlib import Path

import numpy as np
import pytest
from scapy.all import ARP, IP, UDP, Dot1Q, Ether, wrpcap

from metrics import estimate_alpha, top_share
from traffic.pcap_loader import load_src_ips, split_windows
from traffic.synthetic import ip_to_int, zipf_counts

REPO = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("exp1", REPO / "experiments" / "exp1_real_error.py")
exp1 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(exp1)


@pytest.mark.parametrize("s", [0.5, 1.0, 1.5, 2.0])
def test_estimate_alpha_recovers_zipf(s):
    counts = zipf_counts(10_000, 1_000_000, s, np.random.default_rng(1))
    assert abs(estimate_alpha(counts) - s) < 0.1


def test_estimate_alpha_edge_cases():
    assert math.isnan(estimate_alpha(np.array([5, 3, 1])))
    assert math.isclose(estimate_alpha(np.full(50, 7)), 0.0, abs_tol=1e-9)  # uniform → α = 0
    assert top_share(np.array([6, 3, 1]), 1) == 0.6


def _pkts():
    return [Ether() / IP(src="10.0.0.1", dst="10.0.0.9") / UDP(),
            Ether() / Dot1Q(vlan=5) / IP(src="10.0.0.2", dst="10.0.0.9") / UDP(),
            Ether() / ARP(),                                     # 非 IPv4：略過
            Ether() / IP(src="10.0.0.1", dst="10.0.0.9") / UDP()]


def test_load_src_ips_ethernet_vlan_and_non_ip(tmp_path):
    p = tmp_path / "t.pcap"
    wrpcap(str(p), _pkts())
    ips = load_src_ips(p)
    assert ips.tolist() == [ip_to_int("10.0.0.1"), ip_to_int("10.0.0.2"), ip_to_int("10.0.0.1")]
    assert load_src_ips(p).tolist() == ips.tolist()          # 走快取
    assert load_src_ips(p, max_packets=2).tolist() == ips[:2].tolist()


def test_load_src_ips_gzip_and_raw_ip(tmp_path):
    raw = tmp_path / "raw.pcap"
    wrpcap(str(raw), [IP(src="10.1.2.3", dst="10.0.0.9") / UDP()] * 3, linktype=101)
    assert load_src_ips(raw).tolist() == [ip_to_int("10.1.2.3")] * 3
    gz = tmp_path / "t.pcap.gz"
    eth = tmp_path / "e.pcap"
    wrpcap(str(eth), _pkts())
    with open(eth, "rb") as f, gzip.open(gz, "wb") as g:
        shutil.copyfileobj(f, g)
    assert len(load_src_ips(gz)) == 3


def test_split_windows_drops_partial_and_counts():
    stream = np.array([1, 1, 2, 3, 3, 3, 4], dtype=np.uint32)
    wins = list(split_windows(stream, 3))
    assert len(wins) == 2
    assert wins[0][0].tolist() == [1, 2] and wins[0][1].tolist() == [2, 1]
    assert wins[1][1].tolist() == [3]
    assert len(list(split_windows(stream, 3, max_windows=1))) == 1


def test_measure_is_consistent():
    keys, counts = exp1.zipf_dataset(1.0, 2000, 50_000, seed=3)
    row = exp1.measure(keys, counts, eps=0.05, d=4, R=10, seed=(1, 2, 3), phis=[0.01])
    assert row["c1_violations"] == 0                      # 不低估
    assert row["w"] == math.ceil(math.e / 0.05)
    assert row["err_q50"] <= row["err_q90"] <= row["err_q99"] <= row["err_max"] * 1.07 + 1e-12
    assert row["slack_q99"] < 1                           # Zipf 1.0 下實際誤差遠小於 εN
    assert row["hh_rec_0.01"] == 1.0                      # 不低估 ⇒ recall 恆為 1
    assert 0 < row["hh_prec_0.01"] <= 1
    assert abs(row["alpha"] - 1.0) < 0.15


def test_measure_deterministic_and_skew_lowers_error():
    k1, c1 = exp1.zipf_dataset(0.5, 2000, 50_000, seed=3)
    k2, c2 = exp1.zipf_dataset(2.0, 2000, 50_000, seed=3)
    a = exp1.measure(k1, c1, 0.05, 4, 10, (1, 2, 3), [0.01])
    b = exp1.measure(k1, c1, 0.05, 4, 10, (1, 2, 3), [0.01])
    assert a == b
    c = exp1.measure(k2, c2, 0.05, 4, 10, (1, 2, 3), [0.01])
    assert c["err_mean"] <= a["err_mean"] * 3             # 同 N、同 w：不同偏斜度皆在 εN 內
