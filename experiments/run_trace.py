"""Trace-driven validation: run the policies on a *measured* trace.

Inputs: a trace CSV (step,src,dst,cls,gbps) produced by
  tools/abilene_tm_to_trace.py   (public measured Abilene matrices, Abilene topology), or
  tools/pcap_to_trace.py         (your campus captures, campus topology from CSV).

Examples (PowerShell, project root, venv active):
  python experiments\\run_trace.py --trace data\\abilene_real_trace.csv --test-days 6 --seeds 3 --surges
  python experiments\\run_trace.py --trace data\\campus_trace.csv --nodes data\\campus_nodes.csv `
         --links data\\campus_links.csv --bundle 2 --cable-gbps 10 --target-mlu 0.5 --train-days 7 --test-days 3

The trace must cover at least train_days + test_days + 1 days (train_days >= 3).
--surges overlays the paper's synthetic emergency surges on the measured trace (to test the
Equity agent); without it, only the measured traffic is used. --seeds varies the surge draw.
Output: results\\trace_results.csv (one row per policy and seed) and a printed summary.
"""
import argparse
import copy
import sys
from dataclasses import replace
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from greenmana.netmodel import Params  # noqa: E402
from greenmana.sim import run, summarize  # noqa: E402
from greenmana.topology import abilene, from_csv  # noqa: E402
from greenmana.traffic import STEPS_PER_DAY, inject_surges, load_csv  # noqa: E402


def rescale(topo, tr, target):
    arc = np.zeros((tr.demand.shape[0], topo.A))
    for f in range(tr.demand.shape[1]):
        for a in topo.paths[topo.ods[tr.f_od[f]]][0].arcs:
            arc[:, a] += tr.demand[:, f]
    peak = np.quantile(arc.max(axis=1), 0.99)
    k = target * topo.link_capacity_full / max(peak, 1e-12)
    tr.demand *= k
    tr.base = tr.demand.copy()
    return k


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--trace", required=True)
    ap.add_argument("--nodes")
    ap.add_argument("--links")
    ap.add_argument("--bundle", type=int, default=4)
    ap.add_argument("--cable-gbps", type=float, default=10.0)
    ap.add_argument("--target-mlu", type=float, default=None,
                    help="rescale the trace so that shortest-path peak MLU equals this value")
    ap.add_argument("--train-days", type=int, default=7)
    ap.add_argument("--test-days", type=int, default=3)
    ap.add_argument("--surges", action="store_true")
    ap.add_argument("--seeds", type=int, default=1)
    ap.add_argument("--policies", default="reactive_mas,pmas,pmas_noeq,central_pred,oracle")
    ap.add_argument("--out", default=str(ROOT / "results" / "trace_results.csv"))
    a = ap.parse_args()

    if a.train_days < 3:
        sys.exit("--train-days must be >= 3 (the forecasters use 2-day seasonal lags)")
    topo = from_csv(a.nodes, a.links, bundle=a.bundle, cable_gbps=a.cable_gbps) if a.nodes \
        else abilene(bundle=a.bundle, cable_gbps=a.cable_gbps)
    tr0 = load_csv(topo, a.trace)
    T = tr0.demand.shape[0]
    need = (a.train_days + a.test_days) * STEPS_PER_DAY + 2
    print(f"trace: {T / STEPS_PER_DAY:.1f} days, {topo.N} nodes, {topo.L} links")
    if T < need:
        sys.exit(f"trace has {T} steps ({T / 288:.1f} days); need >= {need} "
                 f"for --train-days {a.train_days} --test-days {a.test_days}")
    if a.target_mlu:
        print(f"rescaled demand by x{rescale(topo, tr0, a.target_mlu):.2f} (report this)")

    rows = []
    for seed in range(a.seeds):
        tr = copy.deepcopy(tr0)
        if a.surges:
            inject_surges(tr, topo, seed=seed, start_step=a.train_days * STEPS_PER_DAY)
        st = run("static", topo, tr, Params(), a.train_days, a.test_days, seed=seed)
        for p in a.policies.split(","):
            df = run(p, topo, tr, Params(), a.train_days, a.test_days, seed=seed, progress=True)
            s = summarize(df, st)
            ev = set()
            for e in tr.events:
                ev.update(range(e["start"], e["start"] + e["dur"]))
            m = df.t.isin(ev)
            if m.any() and df.demand_c[m].sum() > 0:
                s["ev_loss_c_pct"] = 100 * df.lost_c[m].sum() / df.demand_c[m].sum()
            s.update(trace=Path(a.trace).name, surges=a.surges)
            rows.append(s)
            print(f"seed {seed} {p:14s} saving {s['saving_pct']:5.1f}%  loss {s['loss_pct']:.4f}%  "
                  f"crit loss {s['loss_c_pct']:.4f}%  crit SLA {s['sla_c_viol_pct']:.3f}%")
    res = pd.DataFrame(rows)
    Path(a.out).parent.mkdir(exist_ok=True)
    res.to_csv(a.out, index=False)
    cols = ["saving_pct", "loss_pct", "loss_c_pct", "sla_c_viol_pct", "stretch",
            "single_homed_under", "single_homed_well", "msgs_per_step"]
    print(res.groupby("policy")[cols].mean().round(4).to_string())
    print("wrote", a.out)


if __name__ == "__main__":
    main()
