import math
import zlib

import numpy as np
import pytest

from sketches import FAMILIES, CountMinSketch, Crc32SaltedFamily, PairwiseFamily, dims_from_eps_delta
from sketches.hashes import PRIME_P, crc32_salted
from traffic.synthetic import expand_stream, random_keys, zipf_counts


def is_prime(n: int) -> bool:
    if n < 2:
        return False
    d, s = n - 1, 0
    while d % 2 == 0:
        d, s = d // 2, s + 1
    for a in (2, 3, 5, 7, 11, 13, 17, 19, 23, 29, 31, 37):
        x = pow(a, d, n)
        if x in (1, n - 1):
            continue
        for _ in range(s - 1):
            x = pow(x, 2, n)
            if x == n - 1:
                break
        else:
            return False
    return True


def test_prime_exceeds_ipv4_universe():
    assert is_prime(PRIME_P) and PRIME_P > 2**32


def test_dims_from_eps_delta():
    assert dims_from_eps_delta(0.01, 0.01) == (272, 5)
    w, d = dims_from_eps_delta(0.1, 0.05)
    assert w == math.ceil(math.e / 0.1) and d == math.ceil(math.log(20))


def test_pairwise_matches_python_bigint():
    rng = np.random.default_rng(0)
    h = FAMILIES["pairwise"].sample(1000, rng)
    a, b = h.params["a"], h.params["b"]
    keys = np.concatenate([rng.integers(0, 2**32, 2000, dtype=np.uint64),
                           np.array([0, 2**32 - 1], dtype=np.uint64)])
    expect = [((a * int(x) + b) % PRIME_P) % 1000 for x in keys]
    assert h(keys).tolist() == expect


def test_pairwise_extreme_params_no_overflow():
    keys = np.array([0, 1, 2**32 - 1, 2**31], dtype=np.uint64)
    h = PairwiseFamily().fixed(997, PRIME_P - 1, PRIME_P - 1)
    assert h(keys).tolist() == [(((PRIME_P - 1) * int(x) + PRIME_P - 1) % PRIME_P) % 997 for x in keys]


def test_crc32_salted_matches_zlib():
    rng = np.random.default_rng(1)
    keys = rng.integers(0, 2**32, 3000, dtype=np.uint64)
    for seed in (0, 1, 0xDEADBEEF, 2**32 - 1):
        expect = [zlib.crc32(seed.to_bytes(4, "big") + int(k).to_bytes(4, "big")) for k in keys]
        assert crc32_salted(keys, seed).tolist() == expect


def test_collision_rate_close_to_1_over_w():
    family = "pairwise"
    """隨機 hash 下，兩個固定 key 碰撞機率應約為 1/w（pairwise 的定義性質）。"""
    w, trials = 50, 20000
    rng = np.random.default_rng(2)
    x = np.array([167772161, 167772162], dtype=np.uint64)  # 10.0.0.1, 10.0.0.2
    hits = 0
    for _ in range(trials):
        b = FAMILIES[family].sample(w, rng)(x)
        hits += int(b[0] == b[1])
    rate = hits / trials
    assert abs(rate - 1 / w) < 4 * math.sqrt((1 / w) / trials)


def test_salted_crc32_is_not_pairwise_independent():
    """salted CRC32 是 GF(2) 上的仿射函數：crc(s‖x) ⊕ crc(s‖y) 與 seed 無關。
    w 為 2 的次方時，任一對 key 若在某一列碰撞，就會在所有列碰撞（d 列退化成 1 列）。"""
    rng = np.random.default_rng(5)
    x = np.array([167772161, 167772162], dtype=np.uint64)
    diffs = {int(np.bitwise_xor(*crc32_salted(x, int(s)))) for s in rng.integers(0, 2**32, 200)}
    assert len(diffs) == 1

    w, seeds = 64, rng.integers(0, 2**32, 5)
    pairs = rng.integers(0, 2**32, (2000, 2), dtype=np.uint64)
    coll = np.array([[len(set((crc32_salted(k, int(s)) % w).tolist())) == 1 for s in seeds] for k in pairs])
    hit = coll.any(axis=1)
    assert hit.sum() > 0 and coll[hit].all(axis=1).all()


@pytest.mark.parametrize("family", list(FAMILIES))
def test_never_underestimates(family):
    """Theorem 1 的確定性部分：a_i ≤ â_i，對任何 hash（包含反例）都成立。"""
    rng = np.random.default_rng(3)
    keys = random_keys(2000, rng)
    counts = zipf_counts(2000, 50_000, 1.1, rng)
    for _ in range(20):
        cms = CountMinSketch.from_eps_delta(FAMILIES[family], 0.01, 0.05, rng)
        cms.update(keys, counts)
        assert np.all(cms.query(keys) >= counts)


def test_streaming_equals_aggregated_update():
    rng = np.random.default_rng(4)
    keys = random_keys(300, rng)
    counts = zipf_counts(300, 5000, 1.0, rng)
    hashes = [PairwiseFamily().fixed(64, a, b) for a, b in ((3, 5), (7, 11), (13, 17))]
    s1, s2 = CountMinSketch(64, hashes), CountMinSketch(64, hashes)
    s1.update(keys, counts)
    s2.update(expand_stream(keys, counts, rng))
    assert np.array_equal(s1.count, s2.count)
    assert np.all(s1.count.sum(axis=1) == counts.sum())


def test_rejects_negative_updates():
    cms = CountMinSketch(8, [Crc32SaltedFamily().fixed(8, 0)])
    with pytest.raises(ValueError):
        cms.update([1], [-1])
