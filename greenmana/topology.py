"""Network topologies, bundled links and candidate paths.

A logical link l = (u, v) is a *bundle* of B parallel cables (line-card pairs),
each of capacity c Gb/s, that can be switched on/off independently
(Fisher et al., 2010). Every link has two directed arcs: a = 2*l (u->v) and
a = 2*l+1 (v->u).
"""
from __future__ import annotations

import itertools
import math
from dataclasses import dataclass, field

import networkx as nx
import numpy as np

# Abilene (Internet2) backbone as distributed in SNDlib (Orlowski et al., 2010).
# Coordinates are approximate city centres; weights are approximate metro
# populations (millions) used only as gravity-model masses.
ABILENE_NODES = [
    # name,    lat,    lon,     gravity mass
    ("ATLAM5", 33.75, -84.39, 0.5),
    ("ATLAng", 33.75, -84.39, 6.2),
    ("CHINng", 41.88, -87.63, 9.4),
    ("DNVRng", 39.74, -104.99, 3.0),
    ("HSTNng", 29.76, -95.37, 7.3),
    ("IPLSng", 39.77, -86.16, 2.1),
    ("KSCYng", 39.10, -94.58, 2.2),
    ("LOSAng", 34.05, -118.24, 13.0),
    ("NYCMng", 40.71, -74.01, 19.5),
    ("SNVAng", 37.37, -122.04, 7.7),
    ("STTLng", 47.61, -122.33, 4.0),
    ("WASHng", 38.91, -77.04, 6.3),
]
ABILENE_LINKS = [
    ("ATLAM5", "ATLAng"), ("ATLAng", "HSTNng"), ("ATLAng", "IPLSng"),
    ("ATLAng", "WASHng"), ("CHINng", "IPLSng"), ("CHINng", "NYCMng"),
    ("DNVRng", "KSCYng"), ("DNVRng", "SNVAng"), ("DNVRng", "STTLng"),
    ("HSTNng", "KSCYng"), ("HSTNng", "LOSAng"), ("IPLSng", "KSCYng"),
    ("LOSAng", "SNVAng"), ("NYCMng", "WASHng"), ("SNVAng", "STTLng"),
]


def haversine_km(lat1, lon1, lat2, lon2):
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(h))


@dataclass
class Path:
    arcs: tuple
    links: tuple
    delay_ms: float


@dataclass
class Topology:
    name: str
    node_names: list
    mass: np.ndarray                 # gravity masses
    links: list                      # list of (u, v) int tuples
    prop_ms: np.ndarray              # one-way propagation delay per link
    bundle: int = 4                  # cables per link
    cable_gbps: float = 10.0
    k_paths: int = 4
    underserved: np.ndarray = None   # bool mask of low-demand (e.g. rural) nodes
    G: nx.Graph = field(init=False)
    paths: dict = field(init=False)  # (s,t) -> list[Path]

    def __post_init__(self):
        self.N = len(self.node_names)
        self.L = len(self.links)
        self.A = 2 * self.L
        self.G = nx.Graph()
        self.G.add_nodes_from(range(self.N))
        self.arc_of = {}
        for l, (u, v) in enumerate(self.links):
            self.G.add_edge(u, v, l=l, w=float(self.prop_ms[l]) + 1e-3)
            self.arc_of[(u, v)] = 2 * l
            self.arc_of[(v, u)] = 2 * l + 1
        self.degree = np.array([self.G.degree(n) for n in range(self.N)])
        if self.underserved is None:
            q = np.quantile(self.mass, 1 / 3)
            self.underserved = self.mass <= q
        self.arc_link = np.repeat(np.arange(self.L), 2)
        self._compute_paths()

    # ------------------------------------------------------------------
    def _compute_paths(self):
        self.paths = {}
        self.ods = [(s, t) for s in range(self.N) for t in range(self.N) if s != t]
        self.od_index = {od: i for i, od in enumerate(self.ods)}
        for (s, t) in self.ods:
            plist = []
            for nodes in itertools.islice(
                    nx.shortest_simple_paths(self.G, s, t, weight="w"), self.k_paths):
                arcs = tuple(self.arc_of[(a, b)] for a, b in zip(nodes[:-1], nodes[1:]))
                links = tuple(a // 2 for a in arcs)
                d = float(sum(self.prop_ms[l] for l in links))
                plist.append(Path(arcs, links, d))
            self.paths[(s, t)] = plist
        # incidence: which (od, k) use each link
        self.link_users = [[] for _ in range(self.L)]
        for i, od in enumerate(self.ods):
            for k, p in enumerate(self.paths[od]):
                for l in p.links:
                    self.link_users[l].append((i, k))

    @property
    def link_capacity_full(self):
        return self.bundle * self.cable_gbps

    def connected_without(self, enabled: np.ndarray, drop: int) -> bool:
        """Is the graph of enabled links still connected if `drop` is removed?"""
        H = nx.Graph()
        H.add_nodes_from(range(self.N))
        for l, (u, v) in enumerate(self.links):
            if enabled[l] and l != drop:
                H.add_edge(u, v)
        return nx.is_connected(H)

    def active_degree(self, enabled: np.ndarray) -> np.ndarray:
        deg = np.zeros(self.N, dtype=int)
        for l, (u, v) in enumerate(self.links):
            if enabled[l]:
                deg[u] += 1
                deg[v] += 1
        return deg


def abilene(bundle=4, cable_gbps=10.0, k_paths=4) -> Topology:
    names = [n[0] for n in ABILENE_NODES]
    idx = {n: i for i, n in enumerate(names)}
    links = [(idx[a], idx[b]) for a, b in ABILENE_LINKS]
    prop = []
    for a, b in ABILENE_LINKS:
        na, nb = ABILENE_NODES[idx[a]], ABILENE_NODES[idx[b]]
        km = haversine_km(na[1], na[2], nb[1], nb[2])
        # fibre route ~1.25x great-circle, light in fibre ~ 2e5 km/s
        prop.append(max(0.05, 1.25 * km / 200.0))
    mass = np.array([n[3] for n in ABILENE_NODES], dtype=float)
    return Topology("Abilene", names, mass, links, np.array(prop), bundle,
                    cable_gbps, k_paths)


def waxman(n, seed=0, alpha=0.45, beta=0.25, bundle=4, cable_gbps=10.0,
           k_paths=4, extent_km=3000.0) -> Topology:
    """Random Waxman (1988) topology, made 2-edge-connected by a ring overlay."""
    rng = np.random.default_rng(seed)
    xy = rng.uniform(0, 1, size=(n, 2))
    dmax = math.sqrt(2)
    links = set()
    for i in range(n):
        for j in range(i + 1, n):
            d = np.linalg.norm(xy[i] - xy[j])
            if rng.uniform() < alpha * math.exp(-d / (beta * dmax)):
                links.add((i, j))
    # ring through nodes sorted by angle around the centroid => 2-edge-connected
    ang = np.arctan2(xy[:, 1] - 0.5, xy[:, 0] - 0.5)
    order = list(np.argsort(ang))
    for a, b in zip(order, order[1:] + order[:1]):
        links.add((min(a, b), max(a, b)))
    links = sorted(links)
    prop = np.array([max(0.05, 1.25 * extent_km * np.linalg.norm(xy[u] - xy[v]) / 200.0)
                     for u, v in links])
    mass = rng.lognormal(mean=1.0, sigma=0.8, size=n)
    return Topology(f"Waxman-{n}", [f"n{i}" for i in range(n)], mass,
                    [(int(u), int(v)) for u, v in links], prop, bundle, cable_gbps, k_paths)


def from_csv(nodes_csv, links_csv, bundle=4, cable_gbps=10.0, k_paths=4, name="custom"):
    """Custom topology.

    nodes_csv columns: name,lat,lon,mass[,underserved]   (mass = gravity weight / population)
    links_csv columns: u,v[,km]                          (km optional -> haversine from lat/lon)
    """
    import pandas as pd
    nd = pd.read_csv(nodes_csv)
    lk = pd.read_csv(links_csv)
    names = list(nd["name"])
    idx = {n: i for i, n in enumerate(names)}
    links, prop = [], []
    for r in lk.itertuples(index=False):
        a, b = idx[r.u], idx[r.v]
        km = getattr(r, "km", None)
        if km is None or (isinstance(km, float) and math.isnan(km)):
            km = 1.25 * haversine_km(nd.lat[a], nd.lon[a], nd.lat[b], nd.lon[b])
        links.append((a, b))
        prop.append(max(0.05, float(km) / 200.0))
    under = nd["underserved"].astype(bool).to_numpy() if "underserved" in nd else None
    return Topology(name, names, nd["mass"].to_numpy(float), links, np.array(prop), bundle,
                    cable_gbps, k_paths, underserved=under)
