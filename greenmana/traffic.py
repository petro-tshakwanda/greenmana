"""Synthetic, class-aware traffic matrices with diurnal cycles and emergency surges.

Flow index f = od * 3 + c with class c in {0: critical (telehealth, education,
public-safety), 1: interactive, 2: best-effort/bulk}. Demands are in Gb/s per
5-minute step. A gravity model (Roughan, 2005) gives the spatial structure.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

CLASSES = ("critical", "interactive", "best_effort")
STEPS_PER_DAY = 288  # 5-minute steps

# hourly anchors (0h..23h); periodic cubic interpolation in between
_GENERAL = [0.55, 0.42, 0.33, 0.27, 0.25, 0.27, 0.33, 0.45, 0.58, 0.68, 0.74, 0.78,
            0.80, 0.80, 0.80, 0.81, 0.83, 0.86, 0.90, 0.95, 1.00, 0.98, 0.88, 0.72]
_CRITICAL = [0.15, 0.12, 0.10, 0.10, 0.10, 0.15, 0.30, 0.60, 0.90, 1.00, 1.00, 0.98,
             0.90, 0.95, 1.00, 0.95, 0.85, 0.70, 0.55, 0.45, 0.38, 0.30, 0.24, 0.18]
_NIGHT = [0.9, 1.0, 1.0, 0.95, 0.85, 0.7, 0.5, 0.3, 0.2, 0.15, 0.1, 0.1,
          0.1, 0.1, 0.1, 0.1, 0.1, 0.1, 0.15, 0.2, 0.3, 0.45, 0.6, 0.8]


def _periodic_interp(anchors, hours):
    a = np.asarray(anchors, dtype=float)
    # Catmull-Rom spline on a periodic grid
    h = np.mod(hours, 24.0)
    i = np.floor(h).astype(int)
    t = h - i
    p0, p1, p2, p3 = a[(i - 1) % 24], a[i % 24], a[(i + 1) % 24], a[(i + 2) % 24]
    return 0.5 * ((2 * p1) + (-p0 + p2) * t + (2 * p0 - 5 * p1 + 4 * p2 - p3) * t ** 2
                  + (-p0 + 3 * p1 - 3 * p2 + p3) * t ** 3)


def class_profiles(T, start_weekday=0):
    """Return array (T, 3) of temporal profiles per class."""
    steps = np.arange(T)
    hours = (steps % STEPS_PER_DAY) * 24.0 / STEPS_PER_DAY
    day = steps // STEPS_PER_DAY
    weekend = ((day + start_weekday) % 7) >= 5
    g = _periodic_interp(_GENERAL, hours)
    c = _periodic_interp(_CRITICAL, hours)
    n = _periodic_interp(_NIGHT, hours)
    prof = np.stack([c, g, 0.75 * g + 0.25 * n], axis=1)
    # smooth weekday/weekend transition over ~6 h (no step change at midnight)
    k = 72
    wk = np.convolve(np.r_[np.repeat(weekend[:1], k // 2), weekend.astype(float),
                           np.repeat(weekend[-1:], k // 2 - 1)], np.ones(k) / k, mode="valid")
    prof[:, 0] *= 1 - 0.5 * wk
    prof[:, 1] *= 1 - 0.1 * wk
    prof[:, 2] *= 1 - 0.05 * wk
    return np.clip(prof, 0.02, None), weekend


@dataclass
class TrafficTrace:
    demand: np.ndarray        # (T, F) Gb/s
    base: np.ndarray          # (T, F) noiseless, event-free expectation
    events: list              # list of dicts {hub, start, dur, mag}
    weekend: np.ndarray
    f_od: np.ndarray
    f_cls: np.ndarray
    f_src: np.ndarray
    f_dst: np.ndarray


def flow_index(topo):
    F = len(topo.ods) * 3
    f_od = np.repeat(np.arange(len(topo.ods)), 3)
    f_cls = np.tile(np.arange(3), len(topo.ods))
    f_src = np.array([topo.ods[o][0] for o in f_od])
    f_dst = np.array([topo.ods[o][1] for o in f_od])
    return F, f_od, f_cls, f_src, f_dst


def generate(topo, days=14, seed=0, class_share=(0.15, 0.35, 0.50), target_peak_mlu=0.5,
             noise_sigma=0.15, noise_rho=0.9, events_per_day=1.0,
             event_mag=(3.0, 8.0), event_dur=(6, 18)) -> TrafficTrace:
    rng = np.random.default_rng(seed)
    T = days * STEPS_PER_DAY
    F, f_od, f_cls, f_src, f_dst = flow_index(topo)
    m = topo.mass
    grav = np.array([m[s] * m[t] for (s, t) in topo.ods])
    grav = grav / grav.sum()
    # small random OD-specific perturbation of the gravity structure
    grav = grav * rng.lognormal(0, 0.3, size=grav.shape)
    share = np.array(class_share)
    prof, weekend = class_profiles(T)
    base = (grav[f_od][None, :] * share[f_cls][None, :]) * prof[:, f_cls]

    # scale so that shortest-path routing of the weekday peak hits target MLU
    peak_t = int(np.argmax(prof[:STEPS_PER_DAY * 5, 1] + prof[:STEPS_PER_DAY * 5, 2]))
    arc_load = np.zeros(topo.A)
    for f in range(F):
        p = topo.paths[topo.ods[f_od[f]]][0]
        for a in p.arcs:
            arc_load[a] += base[peak_t, f]
    scale = target_peak_mlu * topo.link_capacity_full / arc_load.max()
    base *= scale

    # AR(1) multiplicative log-normal noise per flow
    e = np.zeros(F)
    demand = np.empty((T, F))
    k = np.sqrt(1 - noise_rho ** 2)
    for t in range(T):
        e = noise_rho * e + k * rng.normal(0, noise_sigma, size=F)
        demand[t] = base[t] * np.exp(e - noise_sigma ** 2 / 2)

    # emergency surges: critical (and some interactive) traffic to/from a hub
    events = []
    n_ev = rng.poisson(events_per_day * days)
    for _ in range(n_ev):
        hub = int(rng.integers(topo.N))
        start = int(rng.integers(STEPS_PER_DAY, T - 20))
        dur = int(rng.integers(event_dur[0], event_dur[1] + 1))
        mag = float(rng.uniform(*event_mag))
        events.append(dict(hub=hub, start=start, dur=dur, mag=mag))
        sel = (f_src == hub) | (f_dst == hub)
        for j in range(dur):
            t = start + j
            if t >= T:
                break
            ramp = 0.5 if j == 0 else 1.0
            fac_c = 1 + (mag - 1) * ramp
            fac_i = 1 + (mag / 2 - 1) * ramp
            demand[t, sel & (f_cls == 0)] *= fac_c
            demand[t, sel & (f_cls == 1)] *= fac_i
    return TrafficTrace(demand, base.astype(np.float32), events, weekend,
                        f_od, f_cls, f_src, f_dst)


def load_csv(topo, path, step_minutes=5):
    """Load a measured trace: CSV with columns step,src,dst,cls,gbps.

    `src`/`dst` are node names of `topo`; `cls` is 0/1/2 or a class name.
    Missing (step, flow) combinations are zero. Returns a TrafficTrace (no events).
    """
    import pandas as pd
    df = pd.read_csv(path)
    need = {"step", "src", "dst", "cls", "gbps"}
    if not need.issubset(df.columns):
        raise ValueError(f"{path}: columns must be {sorted(need)}, found {list(df.columns)}")
    name_to_id = {n: i for i, n in enumerate(topo.node_names)}
    unknown = (set(df["src"]) | set(df["dst"])) - set(name_to_id)
    if unknown:
        raise ValueError(f"node names not in topology: {sorted(unknown)[:10]}")
    if df["cls"].dtype == object:
        df["cls"] = df["cls"].map({c: i for i, c in enumerate(CLASSES)})
    df = df[df["src"] != df["dst"]]
    T = int(df["step"].max()) + 1
    F, f_od, f_cls, f_src, f_dst = flow_index(topo)
    s_id = df["src"].map(name_to_id).to_numpy()
    d_id = df["dst"].map(name_to_id).to_numpy()
    od = _od_vec(topo, s_id, d_id)
    f = od * 3 + df["cls"].to_numpy().astype(int)
    D = np.zeros((T, F))
    np.add.at(D, (df["step"].to_numpy().astype(int), f), df["gbps"].to_numpy(float))
    _, weekend = class_profiles(T)
    return TrafficTrace(D, D.copy(), [], weekend, f_od, f_cls, f_src, f_dst)


def _od_vec(topo, s_id, d_id):
    lut = np.full((topo.N, topo.N), -1)
    for (a, b), i in topo.od_index.items():
        lut[a, b] = i
    return lut[s_id, d_id]


def inject_surges(trace, topo, seed=0, events_per_day=1.0, event_mag=(3.0, 8.0),
                  event_dur=(6, 18), start_step=STEPS_PER_DAY):
    """Overlay synthetic emergency surges (same model as `generate`) on a measured trace."""
    rng = np.random.default_rng(seed)
    D = trace.demand
    T = D.shape[0]
    days = T / STEPS_PER_DAY
    for _ in range(rng.poisson(events_per_day * days)):
        hub = int(rng.integers(topo.N))
        start = int(rng.integers(start_step, T - 20))
        dur = int(rng.integers(event_dur[0], event_dur[1] + 1))
        mag = float(rng.uniform(*event_mag))
        trace.events.append(dict(hub=hub, start=start, dur=dur, mag=mag))
        sel = (trace.f_src == hub) | (trace.f_dst == hub)
        for j in range(dur):
            t = start + j
            if t >= T:
                break
            ramp = 0.5 if j == 0 else 1.0
            D[t, sel & (trace.f_cls == 0)] *= 1 + (mag - 1) * ramp
            D[t, sel & (trace.f_cls == 1)] *= 1 + (mag / 2 - 1) * ramp
    return trace
