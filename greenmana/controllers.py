"""Control policies.

* StaticController      - OSPF-like shortest paths, every cable always on.
* MASController         - decentralized agents (Node agents: Predictor + Routing +
                          Equity roles; Link agents: QoS + Energy roles) that
                          coordinate with FIPA-ACL messages: event-triggered
                          INFORMs, best-response placement rounds, and a
                          token-serialized Contract-Net for link sleeping.
* CentralController     - one SDN-style controller with a global view running the
                          same primitives (with perfect or predicted demand).
"""
from __future__ import annotations

import time

import networkx as nx
import numpy as np

from .acl import ACLMessage, MessageBus
from .forecast import NodePredictor


# ----------------------------------------------------------------------
class Estimator:
    """Produces the planning demand d_plan[f] for step t.

    kind = 'oracle'  : max of the true demand over [t, t+w]   (upper bound)
           'persist' : last measured demand D[t-1]              (reactive)
           'ridge'/'mlp': per-node forecasters, upper bound mean + z*sigma,
                         max over horizons 0..w                 (predictive)
    """

    def __init__(self, kind, ctx, D, train_end, H, z, seed=0):
        self.kind, self.ctx, self.D, self.H = kind, ctx, D, H
        self.preds = {}
        self.last_mean = {}
        self.compute_ms = np.zeros(ctx.topo.N)
        self.scale = D[:train_end].mean(axis=0) + 1e-6
        if kind in ("ridge", "mlp"):
            for n in range(ctx.topo.N):
                fl = ctx.flows_of_src[n]
                self.preds[n] = NodePredictor(fl, ctx.f_cls, kind=kind, H=H, z=z,
                                              seed=seed).fit(D, train_end, self.scale)

    def refit(self, t_end):
        for n, p in self.preds.items():
            p.fit(self.D, t_end, self.scale)

    def plan(self, t, alive=None):
        F = self.ctx.F
        d = np.zeros(F)
        if self.kind == "oracle":
            return self.D[t:t + self.H + 1].max(axis=0)
        if self.kind == "persist":
            return self.D[t - 1].copy()
        for n, p in self.preds.items():
            if alive is not None and not alive[n]:
                continue
            t0 = time.perf_counter()
            mean, ub = p.predict(self.D, t)
            self.last_mean[n] = mean
            d[p.flows] = ub.max(axis=0)
            self.compute_ms[n] = (time.perf_counter() - t0) * 1e3
        return d

    def update(self, t, alive=None):
        for n, p in self.preds.items():
            if (alive is None or alive[n]) and n in self.last_mean:
                p.update(self.D, t, self.last_mean[n])


# ----------------------------------------------------------------------
class BaseController:
    def __init__(self, ctx, B):
        self.ctx = ctx
        self.B = B
        L = ctx.topo.L
        self.cur = np.zeros(ctx.F, dtype=int)
        self.cables = np.full(L, B, dtype=int)
        self.pending = {}                 # link -> (ready_step, n)
        self.last_change = np.full(L, -10 ** 6)
        self.on_since = np.full(L, -10 ** 6)
        self.transitions = 0
        sp = dict(nx.all_pairs_dijkstra_path_length(ctx.topo.G, weight="w"))
        self.sp = sp
        self.alert_until = np.full(L, -1)
        self.boost = {}                  # flow -> (until_step, growth factor) from surge alerts
        self.alert_queue = []            # (src node, link) alerts raised at the last observe
        self.alerts_raised = 0

    def surge_check(self, t, D_t, alive):
        """Equity role: detect critical-class surges against the expectation used
        for planning (forecast mean, or last measurement for reactive agents)."""
        ctx, p = self.ctx, self.ctx.p
        if not (p.equity and p.surge_alert) or getattr(self, "est", None) is None \
                or self.est.kind == "oracle":
            return
        for n in range(ctx.topo.N):
            if not alive[n]:
                continue
            fl = ctx.flows_of_src[n]
            exp_ = self.est.D[t - 1, fl]
            if n in self.est.last_mean:  # robust expectation: never below last measurement
                exp_ = np.maximum(self.est.last_mean[n][0], exp_)
            c = ctx.crit[fl]
            hit = c & (D_t[fl] > p.surge_ratio * np.maximum(exp_, 1e-9)) & (D_t[fl] > 1e-3)
            links = set()
            for f in fl[hit]:  # protect the links of the surging flows' current paths
                links.update(ctx.paths[f][self.cur[f]].links)
                g = float(min(4.0, D_t[f] / max(exp_[np.searchsorted(fl, f)], 1e-9)))
                self.boost[f] = (t + 1 + p.surge_hold, g)
            for l in links:
                self.alert_queue.append((n, l))
            self.alerts_raised += int(hit.sum())

    def apply_alerts(self, t, bus=None, sender_fmt="n{}", recv_fmt="l{}"):
        p = self.ctx.p
        seen = set()
        for n, l in self.alert_queue:
            if bus is not None and (n, l) not in seen:
                bus.send(ACLMessage("inform", sender_fmt.format(n), recv_fmt.format(l), "surge-alert",
                                    {"link": int(l), "hold": p.surge_hold}))
            seen.add((n, l))
            self.alert_until[l] = t + p.surge_hold
        self.alert_queue = []

    def boosted(self, t, d):
        """Surge-aware planning demand: alerted critical flows are planned at
        growth-factor x last measurement until the alert expires."""
        for f, (until, g) in list(self.boost.items()):
            if until < t:
                del self.boost[f]
            else:
                d[f] = max(d[f], g * self.est.D[t - 1, f])
        return d

    def start_step(self, t):
        for l, (ready, n) in list(self.pending.items()):
            if ready <= t:
                if self.cables[l] == 0:
                    self.on_since[l] = t
                if n > self.cables[l]:
                    self.transitions += n - self.cables[l]
                    self.cables[l] = n
                    self.last_change[l] = t
                del self.pending[l]

    def request_cables(self, l, n, t, w):
        n = int(min(max(n, 0), self.B))
        if n < self.cables[l]:
            if n == 0 or t - self.last_change[l] >= self.ctx.p.min_cable_hold:
                self.transitions += self.cables[l] - n
                self.cables[l] = n
                self.last_change[l] = t
                self.pending.pop(l, None)
        elif n > self.cables[l]:
            if w <= 0:
                if self.cables[l] == 0:
                    self.on_since[l] = t
                self.transitions += n - self.cables[l]
                self.cables[l] = n
                self.last_change[l] = t
            else:
                old = self.pending.get(l, (t + w, 0))
                self.pending[l] = (old[0], max(old[1], n))

    def wake(self, l, t, w):
        if self.cables[l] == 0 and l not in self.pending:
            self.request_cables(l, 1, t, w)

    def enabled_for_topology(self):
        en = self.cables > 0
        return en


class StaticController(BaseController):
    name = "static"

    def step(self, t, alive=None):
        return dict(msgs=0, bytes=0, latency_ms=0.0, compute_ms=0.0)


# ----------------------------------------------------------------------
class MASController(BaseController):
    """Decentralized multi-agent controller."""

    def __init__(self, ctx, B, estimator: Estimator, name="pmas"):
        super().__init__(ctx, B)
        self.name = name
        self.est = estimator
        topo = ctx.topo
        N, A = topo.N, topo.A
        self.K = np.zeros((N, A))      # last informed contribution per source (link-agent side)
        self.Kc = np.zeros((N, A))
        self.view = np.zeros((N, A))   # node-side view of arc totals (from broadcasts)
        self.viewc = np.zeros((N, A))
        self.last_b = np.zeros(A)
        self.last_bc = np.zeros(A)
        self.meas = np.zeros((N, A))   # measured per-source contribution at t-1
        self.host = np.array([min(u, v) for (u, v) in topo.links])
        self.bus = MessageBus(delay_fn=self._delay)
        # subscriptions: node n follows link l iff l lies on a candidate path of n's flows
        self.subs = [set() for _ in range(topo.L)]
        for n in range(N):
            for (s, t2) in topo.ods:
                if s == n:
                    for path in topo.paths[(s, t2)]:
                        for l in path.links:
                            self.subs[l].add(n)
        if not ctx.p.pubsub:
            self.subs = [set(range(N)) for _ in range(topo.L)]
        self.subs = [sorted(x) for x in self.subs]

    def _host_of(self, name):
        kind, i = name[0], int(name[1:])
        return i if kind == "n" else int(self.host[i])

    def _delay(self, s, r):
        hs, hr = self._host_of(s), self._host_of(r)
        return 0.05 if hs == hr else self.sp[hs][hr] + 0.2

    # -- helpers --------------------------------------------------------
    def _link_arcs(self, l):
        return (2 * l, 2 * l + 1)

    def _totals(self, alive):
        T = np.zeros(self.ctx.topo.A)
        Tc = np.zeros(self.ctx.topo.A)
        for s in range(self.ctx.topo.N):
            if alive[s]:
                T += self.K[s]
                Tc += self.Kc[s]
            else:
                T += 1.3 * self.meas[s]
        return T, Tc

    def _inform_changes(self, n, own, ownc, cap, delta):
        topo = self.ctx.topo
        for l in range(topo.L):
            a0, a1 = 2 * l, 2 * l + 1
            diff = max(abs(own[a0] - self.K[n, a0]), abs(own[a1] - self.K[n, a1]))
            if diff > max(delta * cap, 1e-9):
                self.bus.send(ACLMessage("inform", f"n{n}", f"l{l}", "contrib",
                                         {"src": n, "load": [own[a0], own[a1]],
                                          "crit": [ownc[a0], ownc[a1]]}))
                self.K[n, a0], self.K[n, a1] = own[a0], own[a1]
                self.Kc[n, a0], self.Kc[n, a1] = ownc[a0], ownc[a1]

    def _broadcast(self, T, Tc, alive, cap, delta):
        topo = self.ctx.topo
        for l in range(topo.L):
            if not alive[self.host[l]]:
                continue
            a0, a1 = 2 * l, 2 * l + 1
            diff = max(abs(T[a0] - self.last_b[a0]), abs(T[a1] - self.last_b[a1]))
            if diff > max(delta * cap, 1e-9):
                content = {"link": l, "load": [T[a0], T[a1]], "crit": [Tc[a0], Tc[a1]],
                           "cables": int(self.cables[l])}
                for n in self.subs[l]:
                    if alive[n]:
                        self.bus.send(ACLMessage("inform", f"l{l}", f"n{n}", "linkstate", content))
                        self.view[n, a0], self.view[n, a1] = T[a0], T[a1]
                        self.viewc[n, a0], self.viewc[n, a1] = Tc[a0], Tc[a1]
                self.last_b[a0], self.last_b[a1] = T[a0], T[a1]

    # -- main step ------------------------------------------------------
    def step(self, t, alive):
        ctx, p, topo = self.ctx, self.ctx.p, self.ctx.topo
        cap, w, delta = ctx.cap, p.wake_steps, p.delta
        bus = self.bus
        bus.reset_step()
        round_compute = []
        if self.alert_queue:
            self.apply_alerts(t, bus)
            bus.end_round()

        d = self.boosted(t, self.est.plan(t, alive))
        usable = self.cables > 0

        # R0: inform contributions of current paths under the new forecast
        own = {}
        mx = 0.0
        for n in range(topo.N):
            if not alive[n]:
                continue
            t0 = time.perf_counter()
            fl = ctx.flows_of_src[n]
            own[n] = ctx.arc_loads(fl, d, self.cur)
            self._inform_changes(n, own[n][0], own[n][1], cap, delta)
            mx = max(mx, (time.perf_counter() - t0) * 1e3 + self.est.compute_ms[n])
        T, Tc = self._totals(alive)
        self._broadcast(T, Tc, alive, cap, delta)
        bus.end_round()
        round_compute.append(mx)

        # Wake: congested link agents ask sleeping link agents on alternative paths
        t0 = time.perf_counter()
        hot = [l for l in range(topo.L)
               if alive[self.host[l]] and max(T[2 * l], T[2 * l + 1]) > p.theta_route * cap]
        woken = set()
        lfm = ctx.link_flow_map(self.cur) if hot else None
        for l in hot:
            ods = {ctx.f_od[f] for f in lfm[l]}
            for o in ods:
                for path in topo.paths[topo.ods[o]]:
                    for l2 in path.links:
                        if self.cables[l2] == 0 and l2 not in self.pending and l2 not in woken:
                            if alive[self.host[l2]]:
                                bus.send(ACLMessage("request", f"l{l}", f"l{l2}", "wake", {"from": l}))
                                woken.add(l2)
        for l2 in woken:
            self.wake(l2, t, w)
        # fail-safe: links whose host agent is down go to all cables on
        for l in range(topo.L):
            if not alive[self.host[l]] and self.cables[l] < self.B:
                self.request_cables(l, self.B, t, w)
        bus.end_round()
        round_compute.append((time.perf_counter() - t0) * 1e3)
        usable = self.cables > 0

        # R1..R: best-response placement by node agents
        for r in range(p.rounds):
            mx = 0.0
            for n in range(topo.N):
                if not alive[n] or (p.staggered and n % p.rounds != r):
                    continue
                t0 = time.perf_counter()
                fl = ctx.flows_of_src[n]
                loads = self.view[n] - self.K[n]
                crit = self.viewc[n] - self.Kc[n]
                loads = np.maximum(loads, 0.0)
                crit = np.maximum(crit, 0.0)
                ctx.place(fl, d, loads, crit, usable, self.cur)
                own[n] = ctx.arc_loads(fl, d, self.cur)
                self._inform_changes(n, own[n][0], own[n][1], cap, delta)
                mx = max(mx, (time.perf_counter() - t0) * 1e3)
            T, Tc = self._totals(alive)
            self._broadcast(T, Tc, alive, cap, delta)
            bus.end_round()
            round_compute.append(mx)

        # Energy: token-serialized Contract-Net among sleep-candidate link agents
        tok = np.zeros(topo.A)
        tokc = np.zeros(topo.A)
        enabled = self.cables > 0
        load_link = np.maximum(T[0::2], T[1::2])
        cands = [l for l in np.argsort(load_link)
                 if alive[self.host[l]] and enabled[l] and l not in self.pending
                 and self.alert_until[l] < t
                 and t - self.on_since[l] >= p.min_on_steps
                 and load_link[l] <= p.theta_off * cap][:p.max_sleep_attempts]
        prev = None
        lfm = ctx.link_flow_map(self.cur) if cands else None
        for l in cands:
            l = int(l)
            if prev is not None:
                bus.send(ACLMessage("inform", f"l{prev}", f"l{l}", "token",
                                    {"delta": {int(a): float(v) for a, v in enumerate(tok) if v != 0.0},
                                     "off": [int(x) for x in np.where(~enabled)[0]]}))
            prev = l
            t0 = time.perf_counter()
            if not topo.connected_without(enabled, l):
                continue
            if p.equity and not ctx.survivable_after(enabled, l):
                continue
            aff = list(lfm[l])
            srcs = sorted({int(ctx.f_src[f]) for f in aff})
            if any(not alive[s] for s in srcs):
                continue  # silent source: CFP would time out
            host_n = int(self.host[l])
            proposals = {}
            refused = False
            usable2 = enabled.copy()
            usable2[l] = False
            for s in srcs:
                bus.send(ACLMessage("cfp", f"l{l}", f"n{s}", f"sleep-{l}", {"link": l}))
            bus.end_round()
            c_link = (time.perf_counter() - t0) * 1e3
            mx = 0.0
            for s in srcs:
                t1 = time.perf_counter()
                fl_s = [f for f in aff if ctx.f_src[f] == s]
                loads = np.maximum(self.view[s] + tok, 0.0)
                crit = np.maximum(self.viewc[s] + tokc, 0.0)
                old_l, old_c = ctx.arc_loads(fl_s, d, self.cur)
                loads -= old_l
                crit -= old_c
                trial = self.cur.copy()
                bad = ctx.place(fl_s, d, loads, crit, usable2, trial)
                if bad or any(not ctx.path_ok(f, trial[f], usable2) for f in fl_s):
                    refused = True
                    bus.send(ACLMessage("refuse", f"n{s}", f"l{l}", f"sleep-{l}", {}))
                else:
                    new_l, new_c = ctx.arc_loads(fl_s, d, trial)
                    dl, dc = new_l - old_l, new_c - old_c
                    proposals[s] = ({f: int(trial[f]) for f in fl_s}, dl, dc)
                    bus.send(ACLMessage("propose", f"n{s}", f"l{l}", f"sleep-{l}",
                                        {"moves": {int(f): int(k) for f, k in proposals[s][0].items()},
                                         "delta": {int(a): float(v) for a, v in enumerate(dl) if v != 0}}))
                mx = max(mx, (time.perf_counter() - t1) * 1e3)
            bus.end_round()
            t2 = time.perf_counter()
            accept = not refused
            if accept:
                tot = self.view[host_n] + tok + sum(v[1] for v in proposals.values())
                if tot.max() > p.theta_route * cap + 1e-9:
                    accept = False
            perf = "accept-proposal" if accept else "reject-proposal"
            for s in proposals:
                bus.send(ACLMessage(perf, f"l{l}", f"n{s}", f"sleep-{l}", {}))
            if accept:
                for s, (moves, dl, dc) in proposals.items():
                    for f, k in moves.items():
                        if k != self.cur[f]:
                            for l3 in ctx.paths[f][self.cur[f]].links:
                                lfm[l3].remove(f)
                            for l3 in ctx.paths[f][k].links:
                                lfm[l3].append(f)
                        self.cur[f] = k
                    tok += dl
                    tokc += dc
                enabled[l] = False
                self.request_cables(l, 0, t, w)
            bus.end_round()
            round_compute.append(c_link + mx + (time.perf_counter() - t2) * 1e3)

        # Post-commit informs and local cable sizing by link agents
        t0 = time.perf_counter()
        for n in range(topo.N):
            if alive[n]:
                fl = ctx.flows_of_src[n]
                own[n] = ctx.arc_loads(fl, d, self.cur)
                self._inform_changes(n, own[n][0], own[n][1], cap, delta)
        T, Tc = self._totals(alive)
        need = ctx.cables_needed(T)
        for l in range(topo.L):
            if not alive[self.host[l]]:
                continue
            if self.cables[l] > 0 or l in self.pending:
                self.request_cables(l, need[l], t, w)
        bus.end_round()
        round_compute.append((time.perf_counter() - t0) * 1e3 / max(1, topo.L))

        lat = float(sum(bus.round_lat) + sum(round_compute))
        return dict(msgs=bus.msgs, bytes=bus.bytes, latency_ms=lat,
                    compute_ms=float(sum(round_compute)),
                    cnp=len(cands), inform=bus.by_perf.get("inform", 0))

    def observe(self, t, D_t, alive):
        """Monitor role: measured per-source arc contributions (sFlow-like)."""
        ctx = self.ctx
        for n in range(ctx.topo.N):
            self.meas[n] = ctx.arc_loads(ctx.flows_of_src[n], D_t, self.cur)[0]
        self.surge_check(t, D_t, alive)
        self.est.update(t, alive)


# ----------------------------------------------------------------------
class CentralController(BaseController):
    """Logically centralized SDN-style controller with a global view."""

    def __init__(self, ctx, B, estimator: Estimator, name="central"):
        super().__init__(ctx, B)
        self.name = name
        self.est = estimator
        topo = ctx.topo
        # controller placed at the node minimizing the max delay to all nodes
        ecc = {n: max(self.sp[n].values()) for n in range(topo.N)}
        self.ctrl = min(ecc, key=ecc.get)
        self.bus = MessageBus(delay_fn=self._delay)

    def _delay(self, s, r):
        h = lambda x: self.ctrl if x == "ctrl" else (int(x[1:]) if x[0] == "n" else
                                                    min(self.ctx.topo.links[int(x[1:])]))
        hs, hr = h(s), h(r)
        return 0.05 if hs == hr else self.sp[hs][hr] + 0.2

    def step(self, t, alive):
        ctx, p, topo = self.ctx, self.ctx.p, self.ctx.topo
        cap, w = ctx.cap, p.wake_steps
        bus = self.bus
        bus.reset_step()
        ctrl_up = bool(alive[topo.N]) if len(alive) > topo.N else True
        # every node reports its last measured demands
        for n in range(topo.N):
            fl = ctx.flows_of_src[n]
            bus.send(ACLMessage("inform", f"n{n}", "ctrl", "report",
                                {"demand": [float(x) for x in self.est.D[t - 1, fl]]}))
        bus.end_round()
        if not ctrl_up:
            # watchdog fail-safe: freeze routes, power everything on
            for l in range(topo.L):
                if self.cables[l] < self.B:
                    self.request_cables(l, self.B, t, w)
            return dict(msgs=bus.msgs, bytes=bus.bytes, latency_ms=float(sum(bus.round_lat)),
                        compute_ms=0.0, cnp=0, inform=bus.msgs)

        if self.alert_queue:
            self.apply_alerts(t, bus, sender_fmt="ctrl", recv_fmt="l{}")
        t0 = time.perf_counter()
        d = self.boosted(t, self.est.plan(t))
        old = self.cur.copy()
        old_cab = (self.cables.copy(), dict(self.pending))
        usable = self.cables > 0
        loads = np.zeros(topo.A)
        crit = np.zeros(topo.A)
        ctx.place(np.arange(ctx.F), d, loads, crit, usable, self.cur)
        # wake
        lfm = ctx.link_flow_map(self.cur)
        for l in range(topo.L):
            if max(loads[2 * l], loads[2 * l + 1]) > p.theta_route * cap:
                for f in lfm[l]:
                    for path in ctx.paths[f]:
                        for l2 in path.links:
                            if self.cables[l2] == 0:
                                self.wake(l2, t, w)
        usable = self.cables > 0
        # energy: try to sleep low-load links, globally re-placing affected flows
        enabled = self.cables > 0
        load_link = np.maximum(loads[0::2], loads[1::2])
        cands = [int(l) for l in np.argsort(load_link)
                 if enabled[l] and l not in self.pending and self.alert_until[l] < t
                 and t - self.on_since[l] >= p.min_on_steps
                 and load_link[l] <= p.theta_off * cap][:p.max_sleep_attempts]
        for l in cands:
            if not topo.connected_without(enabled, l):
                continue
            if p.equity and not ctx.survivable_after(enabled, l):
                continue
            aff = list(lfm[l])
            old_l, old_c = ctx.arc_loads(aff, d, self.cur)
            L2, C2 = loads - old_l, crit - old_c
            usable2 = enabled.copy()
            usable2[l] = False
            trial = self.cur.copy()
            bad = ctx.place(aff, d, L2, C2, usable2, trial)
            if bad or any(not ctx.path_ok(f, trial[f], usable2) for f in aff) \
                    or L2.max() > p.theta_route * cap + 1e-9:
                continue
            for f in aff:
                if trial[f] != self.cur[f]:
                    for l3 in ctx.paths[f][self.cur[f]].links:
                        lfm[l3].remove(f)
                    for l3 in ctx.paths[f][trial[f]].links:
                        lfm[l3].append(f)
            self.cur, loads, crit = trial, L2, C2
            enabled[l] = False
            self.request_cables(l, 0, t, w)
        need = ctx.cables_needed(loads)
        changed_links = 0
        for l in range(topo.L):
            if self.cables[l] > 0 or l in self.pending:
                before = (self.cables[l], self.pending.get(l))
                self.request_cables(l, need[l], t, w)
                changed_links += before != (self.cables[l], self.pending.get(l))
        comp = (time.perf_counter() - t0) * 1e3 + float(self.est.compute_ms.sum())
        # push configuration
        for n in range(topo.N):
            fl = ctx.flows_of_src[n]
            moved = fl[self.cur[fl] != old[fl]]
            if len(moved):
                bus.send(ACLMessage("request", "ctrl", f"n{n}", "routes",
                                    {"moves": {int(f): int(self.cur[f]) for f in moved}}))
        for l in range(topo.L):
            if old_cab[0][l] != self.cables[l] or old_cab[1].get(l) != self.pending.get(l):
                bus.send(ACLMessage("request", "ctrl", f"l{l}", "cables",
                                    {"n": int(self.pending.get(l, (0, self.cables[l]))[1])}))
        bus.end_round()
        lat = float(sum(bus.round_lat) + comp)
        return dict(msgs=bus.msgs, bytes=bus.bytes, latency_ms=lat, compute_ms=comp,
                    cnp=len(cands), inform=bus.by_perf.get("inform", 0))

    def observe(self, t, D_t, alive):
        if len(alive) <= self.ctx.topo.N or alive[self.ctx.topo.N]:
            self.surge_check(t, D_t, np.ones(self.ctx.topo.N, dtype=bool))
        self.est.update(t)
