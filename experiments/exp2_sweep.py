"""實驗 2c：Adaptive Sketch Sizing 的敏感度掃描（一次只改一個因素，其餘用預設；純 Python）。

掃描因素（對 ``adaptive``，即 lag 1 + 取樣 α̂ 的版本；``static`` 作為每組 epoch 長度的對照）：
  safety        w = w_static × slack × safety：節省率 vs 違反率 vs HH precision 的 Pareto
  rate          controller 的封包取樣率：α̂ 誤差與控制面開銷（sampled_frac）
  hold          縮小前要連續幾個 epoch 同意：反應速度 vs 抖動
  alpha_margin  查 slack 表時涵蓋的 α̂ 誤差範圍
  n             epoch 長度（每個 epoch 的封包數）：zipf 與 mixed 序列各自縮放 0.5×、1×、2×
ε 由 --eps 給定（兩個以上就是 ε 的敏感度）。反應延遲看 summary 的 viol_boundary（階段交界後前 2 個 epoch）vs viol_steady。

    python3 experiments/exp2_sweep.py --sequence zipf mixed --eps 0.01 0.005 -R 30
    python3 experiments/exp2_sweep.py --factors safety rate

輸出 <out>/sweep.csv：每列一個 (factor, value, sequence, strategy, ε)，欄位同 2a 的 summary.csv 加上 factor、value。
"""

from __future__ import annotations

import argparse
import sys
from dataclasses import replace
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(REPO / "src"), str(REPO / "experiments")]

import exp2_offline as e2  # noqa: E402
from seeds import with_seed, write_run_info  # noqa: E402

DEFAULT_SWEEP = {
    "safety": [1.0, 1.25, 1.5, 2.0, 3.0, 4.0],
    "rate": [1.0, 0.1, 0.01, 0.001],
    "hold": [1, 2, 4],
    "alpha_margin": [0.0, 0.1, 0.25, 0.5],
    "n": [0.5, 1.0, 2.0],   # 相對於 --n-total / --n-mixed 的倍數
}


def main(argv=None) -> list[dict]:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    e2.add_common_args(ap)
    ap.add_argument("--factors", nargs="+", default=list(DEFAULT_SWEEP), choices=list(DEFAULT_SWEEP))
    ap.add_argument("--out", type=Path, default=REPO / "results" / "csv_exp2")
    ap.set_defaults(R=30)
    args = ap.parse_args(argv)

    table, base = e2.load_table(args), e2.config_from(args)
    seq_cache: dict[float, dict] = {}

    def seqs_for(scale: float):
        if scale not in seq_cache:
            a = argparse.Namespace(**vars(args))
            a.n_total, a.n_mixed = int(args.n_total * scale), int(args.n_mixed * scale)
            a.window_packets = int(args.window_packets * scale)
            seq_cache[scale] = e2.build_sequences(a)
        return seq_cache[scale]

    out: list[dict] = []
    for factor in args.factors:
        for value in DEFAULT_SWEEP[factor]:
            cfg, scale = base, 1.0
            if factor == "n":
                scale = value
            else:
                cfg = replace(base, **{factor: value})
            strategies = ["adaptive"] + (["static"] if factor == "n" or value == DEFAULT_SWEEP[factor][0] else [])
            _, summ = e2.run_all(seqs_for(scale), args.eps, cfg, table, args.jobs, strategies=strategies,
                                 oracles=False, verbose=False)
            for s in summ:
                out.append({"factor": factor, "value": value} | s)
            a = [s for s in summ if s["strategy"] == "adaptive"]
            print(f"{factor}={value:<6g} " + "  ".join(
                f"{s['sequence']}/ε={s['eps']:g}: save {s['saving']:.2f} viol {s['viol_rate']:.2f} prec {s['hh_prec_0.01']:.2f}"
                for s in a), flush=True)
    args.out.mkdir(parents=True, exist_ok=True)
    out = with_seed(out, args.seed)
    e2.write_csv(args.out / "sweep.csv", out)
    write_run_info(args.out, "exp2-sweep", args)
    print(f"wrote {args.out / 'sweep.csv'} ({len(out)} rows)")
    return out


if __name__ == "__main__":
    main()
