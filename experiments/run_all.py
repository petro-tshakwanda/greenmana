"""Run every experiment of the paper and write CSVs into results/.

Usage (from the project root):
    python experiments/run_all.py --exp all            # full paper run
    python experiments/run_all.py --exp all --quick    # ~5-10 min smoke run
    python experiments/run_all.py --exp main --seeds 5 --workers 4

Experiments: forecast, main, sensitivity, resilience, scalability
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from dataclasses import replace
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from greenmana.netmodel import Params  # noqa: E402
from greenmana.sim import run, summarize  # noqa: E402
from greenmana.topology import abilene, waxman  # noqa: E402
from greenmana.traffic import STEPS_PER_DAY, generate  # noqa: E402

RES = ROOT / "results"
DAYS_TRAIN = 7


SCENARIOS = {
    # nominal: backbone peak MLU 0.5 under shortest paths, ~1 emergency surge/day
    "nominal": dict(target_peak_mlu=0.5, event_mag=(3.0, 8.0)),
    # stress: busier network and larger emergency surges
    "stress": dict(target_peak_mlu=0.65, event_mag=(5.0, 12.0)),
}


def _trace(seed, days, topo=None, scenario="nominal"):
    topo = topo or abilene()
    return topo, generate(topo, days=days, seed=seed, **SCENARIOS[scenario])


# ---------------------------------------------------------------- jobs
def job_policy(policy, seed, test_days, params_over=None, availability=1.0, tag="main",
               save_steps=False, scenario="nominal"):
    topo, tr = _trace(seed, DAYS_TRAIN + test_days + 1, scenario=scenario)
    params = replace(Params(), **(params_over or {}))
    t0 = time.time()
    df = run(policy, topo, tr, params, train_days=DAYS_TRAIN, test_days=test_days, seed=seed,
             availability=availability)
    st = run("static", topo, tr, params, train_days=DAYS_TRAIN, test_days=test_days, seed=seed)
    s = summarize(df, st, params)
    s.update(tag=tag, scenario=scenario, availability=availability, wall_s=time.time() - t0,
             **{f"p_{k}": v for k, v in (params_over or {}).items()})
    # event-window metrics (emergency surges)
    ev_steps = set()
    for e in tr.events:
        ev_steps.update(range(e["start"], e["start"] + e["dur"]))
    m = df.t.isin(ev_steps)
    if m.any():
        s["ev_loss_c_pct"] = 100 * df.lost_c[m].sum() / df.demand_c[m].sum()
        s["ev_loss_pct"] = 100 * df.lost[m].sum() / df.demand[m].sum()
        s["ev_sla_c_viol_pct"] = 100 * df.sla_c_viol[m].sum() / max(df.n_c[m].sum(), 1)
    if save_steps:
        (RES / "steps").mkdir(parents=True, exist_ok=True)
        df.to_csv(RES / "steps" / f"{tag}_{scenario}_{policy}_s{seed}.csv.gz", index=False)
        if policy == "pmas":
            st.to_csv(RES / "steps" / f"{tag}_{scenario}_static_s{seed}.csv.gz", index=False)
            json.dump(tr.events, open(RES / "steps" / f"events_{scenario}_s{seed}.json", "w"))
    return s


def job_forecast(seed, test_days):
    from greenmana.forecast import NodePredictor
    from greenmana.netmodel import Ctx
    topo, tr = _trace(seed, DAYS_TRAIN + test_days + 1)
    D = tr.demand
    ctx = Ctx(topo, tr.f_od, tr.f_cls, tr.f_src, tr.f_dst, Params())
    train_end = DAYS_TRAIN * STEPS_PER_DAY
    scale = D[:train_end].mean(axis=0) + 1e-6
    ts = np.arange(train_end, train_end + test_days * STEPS_PER_DAY)
    rows = []
    for kind in ["persist", "seasonal", "ridge", "mlp"]:
        err = {0: [], 1: []}
        ys = {0: [], 1: []}
        fit_s, inf_ms = 0.0, []
        for n in range(topo.N):
            fl = ctx.flows_of_src[n]
            t0 = time.time()
            pr = NodePredictor(fl, tr.f_cls, kind=kind, H=1, seed=seed).fit(D, train_end, scale)
            fit_s += time.time() - t0
            Dn = D / scale[None, :]
            for h in (0, 1):
                tt = ts[ts + h < D.shape[0]]
                t1 = time.perf_counter()
                pred = pr._predict_norm(Dn, tt, h) * scale[fl][None, :]
                inf_ms.append((time.perf_counter() - t1) * 1e3 / len(tt))
                y = D[tt + h][:, fl]
                err[h].append(np.abs(pred - y))
                ys[h].append(np.abs(y))
        for h in (0, 1):
            e = np.concatenate([x.reshape(-1) for x in err[h]])
            y = np.concatenate([x.reshape(-1) for x in ys[h]])
            cls = np.concatenate([np.tile(tr.f_cls[ctx.flows_of_src[n]], (err[h][n].shape[0], 1)).reshape(-1)
                                  for n in range(topo.N)])
            row = dict(seed=seed, model=kind, horizon_min=5 * (h + 1), nmae=e.sum() / y.sum(),
                       mae_mbps=1000 * e.mean(), fit_s_per_node=fit_s / topo.N,
                       infer_ms_per_step_node=float(np.mean(inf_ms)))
            for c, name in enumerate(["critical", "interactive", "best_effort"]):
                row[f"nmae_{name}"] = e[cls == c].sum() / y[cls == c].sum()
            rows.append(row)
    return rows


def job_scal(n, seed, steps):
    topo = abilene() if n == 12 else waxman(n, seed=seed)
    tr = generate(topo, days=4, seed=seed)
    out = []
    # test window = first `steps` 5-min steps after 3 training days (night, many sleep candidates)
    for pol in ["pmas", "pmas_et", "central_pred"]:
        t0 = time.time()
        df = run(pol, topo, tr, Params(), train_days=3, test_days=1, seed=seed,
                 refit_daily=False, steps=steps)
        st = run("static", topo, tr, Params(), train_days=3, test_days=1, seed=seed, steps=steps)
        s = summarize(df, st)
        s.update(N=topo.N, L=topo.L, F=len(tr.f_od), wall_s=time.time() - t0,
                 compute_per_agent_ms=df.compute_ms.mean() / (1 if pol != "pmas" else 1))
        out.append(s)
    return out


# ---------------------------------------------------------------- driver
def pool_map(jobs, workers):
    res = []
    if workers <= 1:
        for fn, args in jobs:
            r = fn(*args)
            res.extend(r if isinstance(r, list) else [r])
            print(f"  done {fn.__name__}{args[:2]}", flush=True)
        return res
    with ProcessPoolExecutor(max_workers=workers) as ex:
        futs = {ex.submit(fn, *args): (fn.__name__, args[:2]) for fn, args in jobs}
        for i, fu in enumerate(as_completed(futs), 1):
            r = fu.result()
            res.extend(r if isinstance(r, list) else [r])
            print(f"  [{i}/{len(jobs)}] done {futs[fu]}", flush=True)
    return res


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--exp", default="all",
                    help="all | forecast | main | sensitivity | resilience | scalability")
    ap.add_argument("--seeds", type=int, default=5)
    ap.add_argument("--test-days", type=int, default=7, help="test days for forecast/main")
    ap.add_argument("--test-days-aux", type=int, default=3,
                    help="test days for sensitivity/resilience sweeps")
    ap.add_argument("--workers", type=int, default=max(1, (os.cpu_count() or 2) - 1))
    ap.add_argument("--quick", action="store_true", help="1 seed, 2 test days, small sweeps")
    a = ap.parse_args()
    if a.quick:
        a.seeds, a.test_days, a.test_days_aux = 1, 2, 2
    RES.mkdir(exist_ok=True)
    exps = ["forecast", "main", "sensitivity", "resilience", "scalability"] if a.exp == "all" \
        else a.exp.split(",")
    seeds = list(range(a.seeds))
    T0 = time.time()

    if "forecast" in exps:
        print("== forecast accuracy")
        rows = pool_map([(job_forecast, (s, a.test_days)) for s in seeds[:3]], a.workers)
        pd.DataFrame(rows).to_csv(RES / "forecast.csv", index=False)

    if "main" in exps:
        print("== main comparison")
        pols = ["reactive_mas", "pmas", "pmas_sync", "pmas_noeq", "pmas_noalert", "pmas_z0",
                "pmas_et", "central_pred", "oracle"]
        jobs = [(job_policy, (p, s, a.test_days, None, 1.0, "main", s == 0, sc))
                for sc in ["nominal", "stress"] for p in pols for s in seeds]
        pd.DataFrame(pool_map(jobs, a.workers)).to_csv(RES / "main.csv", index=False)

    if "sensitivity" in exps:
        print("== sensitivity (wake latency, margin z)")
        ss = seeds[:3]
        ws = [0, 1, 2, 3] if not a.quick else [0, 2]
        zs = [0.0, 0.5, 1.0, 2.0] if not a.quick else [0.0, 2.0]
        jobs = [(job_policy, (p, s, a.test_days_aux, {"wake_steps": w}, 1.0, "wake", False, "stress"))
                for p in ["reactive_mas", "pmas", "oracle"] for w in ws for s in ss]
        jobs += [(job_policy, (p, s, a.test_days_aux, {"z": z}, 1.0, "z", False, "stress"))
                 for p in ["pmas"] for z in zs for s in ss]
        pd.DataFrame(pool_map(jobs, a.workers)).to_csv(RES / "sensitivity.csv", index=False)

    if "resilience" in exps:
        print("== resilience (agent / controller availability)")
        ss = seeds[:3]
        av = [1.0, 0.99, 0.97, 0.95, 0.90] if not a.quick else [1.0, 0.9]
        jobs = [(job_policy, (p, s, a.test_days_aux, None, A, "resil", False, "stress"))
                for p in ["pmas", "central_pred"] for A in av for s in ss]
        pd.DataFrame(pool_map(jobs, a.workers)).to_csv(RES / "resilience.csv", index=False)

    if "scalability" in exps:
        print("== scalability")
        ns = [12, 25, 50, 100] if not a.quick else [12, 25]
        steps = 24 if not a.quick else 6
        jobs = [(job_scal, (n, 0, steps)) for n in ns]
        pd.DataFrame(pool_map(jobs, a.workers)).to_csv(RES / "scalability.csv", index=False)

    print(f"all done in {(time.time() - T0) / 60:.1f} min")


if __name__ == "__main__":
    main()
