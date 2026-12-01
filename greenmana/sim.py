"""Simulation driver: builds a policy, runs it over the test period, returns metrics."""
from __future__ import annotations

import time
from dataclasses import replace

import numpy as np
import pandas as pd

from .controllers import CentralController, Estimator, MASController, StaticController
from .netmodel import Ctx, Params, evaluate
from .traffic import STEPS_PER_DAY

POLICIES = {
    # name: (controller, estimator kind, param overrides)
    "static": ("static", None, {}),
    "reactive_mas": ("mas", "persist", {}),
    "pmas": ("mas", "ridge", {}),
    "pmas_noeq": ("mas", "ridge", {"equity": False}),
    "pmas_noalert": ("mas", "ridge", {"surge_alert": False}),
    "pmas_z0": ("mas", "ridge", {"z": 0.0}),
    "pmas_et": ("mas", "ridge", {"delta": 0.02}),
    "pmas_sync": ("mas", "ridge", {"staggered": False, "rounds": 2}),
    "pmas_bcast": ("mas", "ridge", {"pubsub": False}),
    "central_pred": ("central", "ridge", {}),
    "oracle": ("central", "oracle", {}),
}


def availability_trace(n_comp, T, availability, mttr_steps, rng):
    """Alternating up/down renewal process per component (exponential times)."""
    up = np.ones((T, n_comp), dtype=bool)
    if availability >= 1.0:
        return up
    mtbf = mttr_steps * availability / (1 - availability)
    for c in range(n_comp):
        t = int(rng.exponential(mtbf))
        while t < T:
            dur = max(1, int(round(rng.exponential(mttr_steps))))
            up[t:t + dur, c] = False
            t += dur + max(1, int(rng.exponential(mtbf)))
    return up


def build(policy, topo, trace, params: Params, train_days, seed=0):
    ctrl_kind, est_kind, over = POLICIES[policy]
    p = replace(params, **over)
    ctx = Ctx(topo, trace.f_od, trace.f_cls, trace.f_src, trace.f_dst, p)
    train_end = train_days * STEPS_PER_DAY
    if ctrl_kind == "static":
        return ctx, StaticController(ctx, topo.bundle)
    est = Estimator(est_kind, ctx, trace.demand, train_end, H=p.wake_steps, z=p.z, seed=seed)
    if ctrl_kind == "mas":
        return ctx, MASController(ctx, topo.bundle, est, name=policy)
    return ctx, CentralController(ctx, topo.bundle, est, name=policy)


def run(policy, topo, trace, params: Params = None, train_days=7, test_days=7, seed=0,
        availability=1.0, mttr_steps=12, refit_daily=True, steps=None, progress=False):
    params = params or Params()
    ctx, ctrl = build(policy, topo, trace, params, train_days, seed)
    D = trace.demand
    t0 = train_days * STEPS_PER_DAY
    t_end = min(D.shape[0] - ctrl.ctx.p.wake_steps - 1, t0 + test_days * STEPS_PER_DAY)
    if steps is not None:
        t_end = min(t_end, t0 + steps)
    rng = np.random.default_rng(10_000 + seed)
    n_comp = topo.N + 1  # node agents (+ controller)
    up = availability_trace(n_comp, D.shape[0], availability, mttr_steps, rng)
    rows = []
    wall = time.perf_counter()
    for t in range(t0, t_end):
        alive = up[t]
        ctrl.start_step(t)
        st = ctrl.step(t, alive)
        m = evaluate(ctx, D[t], ctrl.cur, ctrl.cables)
        m.update(st)
        m["t"] = t
        m["transitions"] = ctrl.transitions
        m["agents_down"] = int((~alive[:topo.N]).sum())
        m["ctrl_down"] = int(not alive[topo.N])
        rows.append(m)
        if hasattr(ctrl, "observe"):
            ctrl.observe(t, D[t], alive)
        if refit_daily and hasattr(ctrl, "est") and (t + 1) % STEPS_PER_DAY == 0 \
                and ctrl.est.kind in ("ridge", "mlp"):
            ctrl.est.refit(t + 1)
        if progress and (t - t0) % 288 == 0:
            print(f"  [{policy}] step {t - t0}/{t_end - t0}  {time.perf_counter() - wall:.1f}s",
                  flush=True)
    df = pd.DataFrame(rows)
    df["policy"] = policy
    df["seed"] = seed
    return df


def summarize(df, static_df=None, params: Params = None):
    """Aggregate per-step metrics into one row."""
    p = params or Params()
    hours = len(df) * 5 / 60
    e_kwh = df.power_w.sum() * (5 / 60) / 1000
    out = dict(
        policy=df.policy.iloc[0], seed=int(df.seed.iloc[0]),
        energy_kwh=e_kwh,
        avg_power_w=df.power_w.mean(),
        loss_pct=100 * df.lost.sum() / df.demand.sum(),
        loss_c_pct=100 * df.lost_c.sum() / df.demand_c.sum(),
        loss_under_pct=100 * df.lost_under.sum() / df.demand_under.sum(),
        loss_well_pct=100 * df.lost_well.sum() / df.demand_well.sum(),
        sla_c_viol_pct=100 * df.sla_c_viol.sum() / max(df.n_c.sum(), 1),
        stretch=df.stretch_w.mean(),
        stretch_under=df.stretch_under.mean(), stretch_well=df.stretch_well.mean(),
        delay_c_ms=df.delay_c_ms.mean(),
        mlu_p99=df.mlu.quantile(0.99),
        overload_steps_pct=100 * (df.overloaded_arcs > 0).mean(),
        single_homed_under=df.single_homed_under.mean(),
        single_homed_well=df.single_homed_well.mean(),
        transitions_per_day=df.transitions.iloc[-1] / (hours / 24),
        msgs_per_step=df.msgs.mean(), kb_per_step=df.bytes.mean() / 1024,
        latency_ms=df.latency_ms.mean(), latency_p95_ms=df.latency_ms.quantile(0.95),
        compute_ms=df.compute_ms.mean(),
        cables_on=df.cables_on.mean(), links_on=df.links_on.mean(),
    )
    if static_df is not None:
        e0 = static_df.power_w.sum() * (5 / 60) / 1000
        out["saving_pct"] = 100 * (1 - e_kwh / e0)
        out["saved_kwh_per_year"] = (e0 - e_kwh) * (8760 / hours)
        out["co2_t_per_year"] = out["saved_kwh_per_year"] * p.carbon_kg_per_kwh / 1000
    return out
