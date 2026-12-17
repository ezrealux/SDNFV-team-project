"""實驗 2 的逐 epoch 評估：給定一個 epoch 的 ground truth 與寬度 w，量測誤差與 Heavy Hitter。

與 1a 的差別只在 w 由呼叫端決定（1a 固定 w = ⌈e/ε⌉）；統計仍用 ``ErrorHHAccumulator``，所以數字可與實驗 1 直接比較。
``exceed_frac`` 另外計算：資料流內的 key 中，誤差超過 εN 的比例（Theorem 1 對它的保證是每個 key 至多 δ = e^-d）。
"""

from __future__ import annotations

import numpy as np

from sketches import FAMILIES

from .exp1 import ErrorHHAccumulator
from .theorem1 import row_errors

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


def eval_epoch(keys: np.ndarray, counts: np.ndarray, w: int, eps: float, d: int, R: int, seed: tuple[int, ...],
               phis: list[float], family: str = "pairwise", chunk: int = 20) -> dict:
    """在一個 epoch 的 ground truth（只含資料流內的 key）上，以寬度 w 模擬 R 個 trial。"""
    rng = np.random.default_rng(np.random.SeedSequence(seed))
    q_keys = np.concatenate([keys, absent_keys(keys, N_ABSENT, rng)])
    q_counts = np.concatenate([counts, np.zeros(N_ABSENT, dtype=np.int64)]).astype(np.int64)
    n_present = len(keys)
    acc = ErrorHHAccumulator(eps, phis)
    acc.begin_dataset(q_counts, n_present)
    thr = eps * int(q_counts.sum())
    exceed = total = 0
    fam = FAMILIES[family]
    done = 0
    while done < R:
        T = min(chunk, R - done)
        X = row_errors([fam.sample(w, rng) for _ in range(T * d)], w, q_keys, q_counts).reshape(T, d, -1)
        E = X.min(axis=1)
        acc.add_trials(E)
        exceed += int((E[:, :n_present] > thr).sum())
        total += E[:, :n_present].size
        done += T
    s = acc.summary()
    s["exceed_frac"] = exceed / total
    return s
