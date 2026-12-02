"""Calibration of the planning bound d_hat + z*sigma_hat of the ridge forecaster (Section 5).

Runs the Predictor role online exactly as in the closed loop (daily refit, EWMA update of
the error variance at every step) on Abilene, nominal scenario, and reports the share of
flow-steps whose realised demand does not exceed the bound, per horizon, z and class.
Usage:  python experiments/run_coverage.py --seeds 3
Writes results/coverage.csv
"""
import argparse, sys
from pathlib import Path
import numpy as np, pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(ROOT / "experiments"))
from run_all import _trace, DAYS_TRAIN
from greenmana.forecast import NodePredictor
from greenmana.netmodel import Ctx, Params
from greenmana.traffic import STEPS_PER_DAY as DAY

TEST_DAYS = 7


def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--seeds", type=int, default=3)
    a = ap.parse_args()
    rows = []
    for seed in range(a.seeds):
        topo, tr = _trace(seed, DAYS_TRAIN + TEST_DAYS + 1)
        D = tr.demand
        ctx = Ctx(topo, tr.f_od, tr.f_cls, tr.f_src, tr.f_dst, Params())
        te = DAYS_TRAIN * DAY
        scale = D[:te].mean(0) + 1e-6
        P = {n: NodePredictor(ctx.flows_of_src[n], tr.f_cls, "ridge", H=1, z=1.0, seed=seed).fit(D, te, scale)
             for n in range(topo.N)}
        M, S, Y, C = [], [], [], []
        for t in range(te, te + TEST_DAYS * DAY - 1):
            if t > te and t % DAY == 0:                      # daily refit, as in the closed loop
                for p in P.values():
                    p.fit(D, t, scale)
            for p in P.values():
                mean, ub = p.predict(D, t)
                M.append(mean); S.append(ub - mean); Y.append(D[t:t + 2][:, p.flows]); C.append(tr.f_cls[p.flows])
                p.update(D, t, mean)
        M, S, Y, C = map(np.array, (M, S, Y, C))
        for h in (0, 1):
            for z in (0, 0.5, 1, 2):
                cov = Y[:, h] <= M[:, h] + z * S[:, h]
                r = dict(seed=seed, horizon_min=5 * (h + 1), z=z, all=cov.mean(),
                         rel_margin=(z * S[:, h]).sum() / M[:, h].sum())
                for c, nm in enumerate(["critical", "interactive", "best_effort"]):
                    r[nm] = cov[C == c].mean()
                rows.append(r)
        print(f"seed {seed} done", flush=True)
    df = pd.DataFrame(rows)
    df.to_csv(ROOT / "results" / "coverage.csv", index=False)
    print(df.groupby(["horizon_min", "z"]).mean(numeric_only=True).drop(columns="seed").round(4))


if __name__ == "__main__":
    main()
