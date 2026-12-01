"""Shared primitives: path selection, data-plane evaluation and power model."""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np


@dataclass
class Params:
    theta_route: float = 0.80   # max planned utilization of a link bundle
    theta_crit: float = 0.60    # max planned utilization on critical paths (equity)
    theta_cable: float = 0.80   # max planned utilization of each active cable
    theta_off: float = 0.30     # a link is a sleep candidate below this utilization
    stretch_crit: float = 1.5   # max delay stretch for critical flows (equity)
    min_on_steps: int = 6       # hysteresis: min time on before sleeping again
    min_cable_hold: int = 3     # hysteresis for cable decreases
    wake_steps: int = 1         # wake-up latency of a cable/line card (steps)
    equity: bool = True
    surge_alert: bool = True    # equity role: critical-surge alerts power affected paths
    surge_ratio: float = 2.0    # alert if critical demand > ratio x expectation
    surge_hold: int = 12        # alert hold time (steps)
    z: float = 1.0              # forecast safety margin (std devs)
    delta: float = 0.0          # event-triggered INFORM threshold (fraction of capacity)
    rounds: int = 3             # best-response placement rounds (MAS)
    max_sleep_attempts: int = 8 # Contract-Net sleep negotiations per step (token length)
    pubsub: bool = True         # link state only to subscribed nodes (candidate paths)
    staggered: bool = True      # Gauss-Seidel: in round r only nodes n % rounds == r re-route
    p_cable_w: float = 200.0    # power of one active cable incl. both line-card ports [W]
    alpha_idle: float = 0.90    # load-independent share of cable power
    p_sleep_frac: float = 0.10  # sleeping cable power as fraction of p_cable_w
    pkt_bytes: int = 1000
    carbon_kg_per_kwh: float = 0.367  # US 2023 average (EIA)


class Ctx:
    """Static per-run context: flows, candidate paths, delays."""

    def __init__(self, topo, f_od, f_cls, f_src, f_dst, params: Params):
        self.topo, self.p = topo, params
        self.f_od, self.f_cls, self.f_src, self.f_dst = f_od, f_cls, f_src, f_dst
        self.F = len(f_od)
        self.cap = topo.link_capacity_full
        self.paths = [topo.paths[topo.ods[o]] for o in f_od]
        self.dmin = np.array([ps[0].delay_ms for ps in self.paths])
        self.flows_of_src = [np.where(f_src == n)[0] for n in range(topo.N)]
        self.crit = f_cls == 0
        self.under_flow = topo.underserved[f_src] | topo.underserved[f_dst]
        # flow ids per OD (all classes)
        self.flows_of_od = {}
        for f, o in enumerate(f_od):
            self.flows_of_od.setdefault(int(o), []).append(f)

    # ------------------------------------------------------------------
    def order(self, flows, d, rng=None):
        flows = np.asarray(flows)
        if self.p.equity:
            key = np.lexsort((-d[flows], self.f_cls[flows]))  # class first, then size
        else:
            key = np.argsort(-d[flows], kind="stable")
        return flows[key]

    def path_ok(self, f, k, usable):
        return all(usable[l] for l in self.paths[f][k].links)

    def choose(self, f, df, loads, crit_loads, usable, cur_k=None):
        """First-fit by delay: shortest candidate path that respects thresholds.
        Returns (k, feasible)."""
        p, cap = self.p, self.cap
        is_c = self.crit[f] and p.equity
        best_k, best_cost = None, np.inf
        for k, path in enumerate(self.paths[f]):
            if not all(usable[l] for l in path.links):
                continue
            cost = max(loads[a] + df for a in path.arcs) / cap
            ok = cost <= p.theta_route
            if is_c:
                ccost = max(loads[a] + df for a in path.arcs) / cap
                ok = ok and ccost <= p.theta_crit and path.delay_ms <= p.stretch_crit * self.dmin[f] + 1.0
            if ok:
                return k, True
            if cost < best_cost:
                best_k, best_cost = k, cost
        return best_k, False

    def place(self, flows, d, loads, crit_loads, usable, cur):
        """Greedy placement of `flows` (removed from loads beforehand by caller).
        Mutates loads/crit_loads and cur. Returns #infeasible flows."""
        bad = 0
        for f in self.order(flows, d):
            k, ok = self.choose(f, d[f], loads, crit_loads, usable, cur[f])
            if k is None:  # no usable path at all -> keep current
                k = cur[f]
                bad += 1
            elif not ok:
                bad += 1
            cur[f] = k
            for a in self.paths[f][k].arcs:
                loads[a] += d[f]
                if self.crit[f]:
                    crit_loads[a] += d[f]
        return bad

    def arc_loads(self, flows, d, cur):
        loads = np.zeros(self.topo.A)
        crit = np.zeros(self.topo.A)
        for f in flows:
            for a in self.paths[f][cur[f]].arcs:
                loads[a] += d[f]
                if self.crit[f]:
                    crit[a] += d[f]
        return loads, crit

    def flows_on_link(self, l, cur, flows=None):
        flows = range(self.F) if flows is None else flows
        return [f for f in flows if l in self.paths[f][cur[f]].links]

    def link_flow_map(self, cur):
        """List (per link) of the flows currently routed over it."""
        m = [[] for _ in range(self.topo.L)]
        for f in range(self.F):
            for l in self.paths[f][cur[f]].links:
                m[l].append(f)
        return m

    def survivable_after(self, enabled, l):
        """Equity survivability floor: every node keeps min(2, degree) active links."""
        u, v = self.topo.links[l]
        deg = self.topo.active_degree(enabled)
        need = np.minimum(2, self.topo.degree)
        return deg[u] - 1 >= need[u] and deg[v] - 1 >= need[v]

    def cables_needed(self, loads):
        """Cables per link for planned arc loads (max over directions)."""
        L = self.topo.L
        mx = np.maximum(loads[0::2], loads[1::2])
        n = np.ceil(mx / (self.p.theta_cable * self.topo.cable_gbps) - 1e-9).astype(int)
        return np.clip(n, 1, self.topo.bundle)[:L]


# ----------------------------------------------------------------------
def evaluate(ctx: Ctx, D_t, cur, cables):
    """Apply actual demand D_t with routing `cur` on effective `cables`.

    Returns dict of per-step metrics. Overload on an arc drops the excess
    proportionally across its flows (fluid model); queueing delay is M/M/1
    per cable on top of propagation delay.
    """
    topo, p = ctx.topo, ctx.p
    loads = np.zeros(topo.A)
    for f in range(ctx.F):
        for a in ctx.paths[f][cur[f]].arcs:
            loads[a] += D_t[f]
    cap_arc = np.repeat(cables, 2) * topo.cable_gbps
    with np.errstate(divide="ignore", invalid="ignore"):
        drop = np.where(loads > cap_arc, (loads - cap_arc) / np.maximum(loads, 1e-12), 0.0)
        util = np.where(cap_arc > 0, np.minimum(loads / cap_arc, 1.0), np.where(loads > 0, 1.0, 0.0))
    svc_ms = p.pkt_bytes * 8 / (topo.cable_gbps * 1e9) * 1e3
    q_ms = svc_ms * np.minimum(util, 0.99) / (1 - np.minimum(util, 0.99))

    deliv = np.ones(ctx.F)
    delay = np.zeros(ctx.F)
    for f in range(ctx.F):
        path = ctx.paths[f][cur[f]]
        s = 1.0
        q = 0.0
        for a in path.arcs:
            s *= 1 - drop[a]
            q += q_ms[a]
        deliv[f] = s
        delay[f] = path.delay_ms + q
    lost = D_t * (1 - deliv)

    # power
    u_link = 0.5 * (util[0::2] + util[1::2])
    on = cables
    power = (on * p.p_cable_w * (p.alpha_idle + (1 - p.alpha_idle) * u_link)).sum() \
        + ((topo.bundle - on) * p.p_cable_w * p.p_sleep_frac).sum()

    crit = ctx.crit
    active = D_t > 1e-9
    stretch = delay / np.maximum(ctx.dmin, 1e-6)
    sla_c = (deliv < 0.999) | (delay > ctx.p.stretch_crit * ctx.dmin + 1.0 + 0.1)
    enabled = cables > 0
    deg = topo.active_degree(enabled)
    single = deg < np.minimum(2, topo.degree)
    out = dict(
        power_w=power,
        demand=D_t.sum(),
        lost=lost.sum(),
        lost_c=lost[crit].sum(), demand_c=D_t[crit].sum(),
        lost_under=lost[ctx.under_flow].sum(), demand_under=D_t[ctx.under_flow].sum(),
        lost_well=lost[~ctx.under_flow].sum(), demand_well=D_t[~ctx.under_flow].sum(),
        sla_c_viol=int((sla_c & crit & active).sum()), n_c=int((crit & active).sum()),
        stretch_w=float((stretch * D_t).sum() / max(D_t.sum(), 1e-12)),
        stretch_under=float((stretch * D_t)[ctx.under_flow].sum() / max(D_t[ctx.under_flow].sum(), 1e-12)),
        stretch_well=float((stretch * D_t)[~ctx.under_flow].sum() / max(D_t[~ctx.under_flow].sum(), 1e-12)),
        delay_c_ms=float((delay * D_t)[crit].sum() / max(D_t[crit].sum(), 1e-12)),
        mlu=float(util.max()), overloaded_arcs=int((drop > 0).sum()),
        cables_on=int(cables.sum()), links_on=int(enabled.sum()),
        single_homed_under=int((single & topo.underserved).sum()),
        single_homed_well=int((single & ~topo.underserved).sum()),
    )
    return out
