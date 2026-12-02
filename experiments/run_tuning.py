"""Hyperparameter tuning study for the ridge and MLP forecasters (Section 5).

Protocol (no test data used for selection):
  * training window = first DAYS_TRAIN days; the last VAL_DAYS of it are held out;
  * every configuration is fitted on the remaining training days and scored by
    validation NMAE (mean of the 5- and 10-min horizons, all classes);
  * the best configuration per model and seed is refitted on the full training
    window and evaluated on the untouched test days, next to the default one.
Usage:  python experiments/run_tuning.py --seeds 3 --workers 2
Writes results/tuning_validation.csv and results/tuning_test.csv
"""
from __future__ import annotations
import argparse, itertools, sys, time
from multiprocessing import Pool
from pathlib import Path
import numpy as np, pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(ROOT / "experiments"))
from sklearn.linear_model import Ridge
from sklearn.neural_network import MLPRegressor
from greenmana.forecast import NodePredictor
from greenmana.netmodel import Ctx, Params
from greenmana.traffic import STEPS_PER_DAY as DAY
from run_all import _trace, DAYS_TRAIN

RES = ROOT / "results"
VAL_DAYS, TEST_DAYS = 2, 7
RIDGE_GRID = [dict(alpha=a) for a in [1e-3, 1e-2, 1e-1, 1.0, 10.0, 100.0, 1000.0]]
MLP_GRID = [dict(hidden=h, lr=lr) for h, lr in itertools.product(
    [(16, 8), (32, 16), (64, 32)], [3e-4, 1e-3, 3e-3])]
DEFAULT = {"ridge": dict(alpha=1.0), "mlp": dict(hidden=(32, 16), lr=1e-3)}


class TunedPredictor(NodePredictor):
    def __init__(self, *a, hp=None, **k):
        super().__init__(*a, **k); self.hp = hp

    def _new_model(self):
        if self.kind == "ridge":
            return Ridge(alpha=self.hp["alpha"])
        return MLPRegressor(hidden_layer_sizes=self.hp["hidden"], learning_rate_init=self.hp["lr"],
                            max_iter=300, early_stopping=True, random_state=self.seed)


def score(kind, hp, D, ctx, f_cls, fit_end, ts, scale, seed):
    """NMAE (overall and per class) of all Node agents on steps ts, models fitted on data < fit_end."""
    err = {0: [], 1: []}; tot = {0: [], 1: []}; cls = {0: [], 1: []}; fit_s = 0.0
    Dn = D / scale[None, :]
    for n in range(ctx.topo.N):
        fl = ctx.flows_of_src[n]
        t0 = time.time()
        pr = TunedPredictor(fl, f_cls, kind=kind, H=1, seed=seed, hp=hp).fit(D, fit_end, scale)
        fit_s += time.time() - t0
        for h in (0, 1):
            tt = ts[ts + h < D.shape[0]]
            pred = pr._predict_norm(Dn, tt, h) * scale[fl][None, :]
            y = D[tt + h][:, fl]
            err[h].append(np.abs(pred - y).ravel()); tot[h].append(np.abs(y).ravel())
            cls[h].append(np.tile(f_cls[fl], len(tt)))
    out = dict(fit_s_per_node=fit_s / ctx.topo.N)
    for h in (0, 1):
        e, y, c = (np.concatenate(x[h]) for x in (err, tot, cls))
        out[f"nmae_{5*(h+1)}"] = e.sum() / y.sum()
        for k, nm in enumerate(["critical", "interactive", "best_effort"]):
            out[f"nmae_{5*(h+1)}_{nm}"] = e[c == k].sum() / y[c == k].sum()
    out["nmae_mean"] = (out["nmae_5"] + out["nmae_10"]) / 2
    return out


def job(args):
    seed, kind, hp, phase = args
    topo, tr = _trace(seed, DAYS_TRAIN + TEST_DAYS + 1)
    D = tr.demand
    ctx = Ctx(topo, tr.f_od, tr.f_cls, tr.f_src, tr.f_dst, Params())
    train_end = DAYS_TRAIN * DAY
    if phase == "val":
        fit_end = (DAYS_TRAIN - VAL_DAYS) * DAY
        scale = D[:fit_end].mean(axis=0) + 1e-6
        ts = np.arange(fit_end, train_end - 1)
    else:
        fit_end = train_end
        scale = D[:train_end].mean(axis=0) + 1e-6
        ts = np.arange(train_end, train_end + TEST_DAYS * DAY)
    r = score(kind, hp, D, ctx, tr.f_cls, fit_end, ts, scale, seed)
    r.update(seed=seed, model=kind, phase=phase,
             config=str(hp["alpha"]) if kind == "ridge" else f"{hp['hidden']} lr={hp['lr']}")
    print(f"  seed {seed} {kind:5s} {phase:4s} {r['config']:22s} NMAE {r['nmae_mean']:.4f}", flush=True)
    return r, hp


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seeds", type=int, default=3)
    ap.add_argument("--workers", type=int, default=2)
    a = ap.parse_args()
    seeds = list(range(a.seeds))
    tasks = [(s, "ridge", hp, "val") for s in seeds for hp in RIDGE_GRID] + \
            [(s, "mlp", hp, "val") for s in seeds for hp in MLP_GRID]
    with Pool(a.workers) as p:
        val = p.map(job, tasks, chunksize=1)
    vdf = pd.DataFrame([r for r, _ in val]); vdf.to_csv(RES / "tuning_validation.csv", index=False)
    test_tasks = []
    for s in seeds:
        for kind in ("ridge", "mlp"):
            cand = [(r, hp) for r, hp in val if r["seed"] == s and r["model"] == kind]
            best = min(cand, key=lambda x: x[0]["nmae_mean"])[1]
            test_tasks += [(s, kind, DEFAULT[kind], "test"), (s, kind, best, "test")]
    with Pool(a.workers) as p:
        tst = p.map(job, test_tasks, chunksize=1)
    rows = []
    for i, (r, hp) in enumerate(tst):
        r["setting"] = "default" if i % 2 == 0 else "tuned"; rows.append(r)
    tdf = pd.DataFrame(rows); tdf.to_csv(RES / "tuning_test.csv", index=False)
    print(tdf.groupby(["model", "setting"])[["nmae_5", "nmae_10", "nmae_5_critical", "fit_s_per_node"]].mean())


if __name__ == "__main__":
    main()
