"""Convert the public, *measured* Abilene traffic matrices (Zhang et al., 2004;
5-minute OD matrices, 24 weeks) into a GreenMANA trace for the Abilene topology.

Data: https://www.cs.utexas.edu/~yzhang/research/AbileneTM/   (files X01.gz ... X24.gz)
Each line of X??.gz = one 5-min matrix = 144 OD pairs x 5 numbers
(realOD, simpleGravity, simpleTomogravity, generalGravity, generalTomogravity);
unit = 100 bytes per 5 minutes. Only the *realOD* column is used.

X01 (2004-03-01) and X02 (2004-03-08) are consecutive weeks -> 14 days, enough for
7 training + 3..6 test days.

Usage (PowerShell, project root, venv active):
  python tools\\abilene_tm_to_trace.py --files data\\abilene\\X01.gz data\\abilene\\X02.gz --out data\\abilene_real_trace.csv

Assumptions you must state in the paper:
  * node order of the 144 OD pairs = alphabetical PoP order (override with --order),
  * volumes are rescaled so that shortest-path routing of the peak gives --target-mlu
    (2004 volumes are far below today's 10G bundles),
  * the measured matrices carry no service class: each OD demand is split into
    critical / interactive / best-effort with fixed shares (--class-share).
"""
import argparse
import gzip
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from greenmana.topology import abilene  # noqa: E402

DEFAULT_ORDER = ["ATLAM5", "ATLAng", "CHINng", "DNVRng", "HSTNng", "IPLSng",
                 "KSCYng", "LOSAng", "NYCMng", "SNVAng", "STTLng", "WASHng"]


def read_x(path):
    op = gzip.open if str(path).endswith(".gz") else open
    rows = []
    with op(path, "rt") as fh:
        for line in fh:
            v = line.split()
            if len(v) < 720:
                continue
            rows.append(np.array(v[:720], dtype=float)[0::5])  # realOD
    return np.vstack(rows)  # (T, 144)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--files", nargs="+", required=True, help="X??.gz files in time order")
    ap.add_argument("--out", required=True)
    ap.add_argument("--order", default=",".join(DEFAULT_ORDER))
    ap.add_argument("--target-mlu", type=float, default=0.5)
    ap.add_argument("--class-share", default="0.15,0.35,0.50")
    a = ap.parse_args()

    order = a.order.split(",")
    X = np.vstack([read_x(f) for f in a.files])            # (T, 144), 100-byte units / 5 min
    gbps = X * 100 * 8 / 300 / 1e9
    T = X.shape[0]
    print(f"read {T} matrices ({T / 288:.1f} days); zero/missing entries: {(X <= 0).mean():.1%}")

    topo = abilene()
    nid = {n: i for i, n in enumerate(topo.node_names)}
    # OD demand array in topology order
    D = np.zeros((T, len(topo.ods)))
    for k in range(144):
        s, d = order[k // 12], order[k % 12]
        if s == d:
            continue
        D[:, topo.od_index[(nid[s], nid[d])]] = gbps[:, k]

    # rescale so that the peak, routed on shortest paths, gives the target MLU
    arc = np.zeros((T, topo.A))
    for o, od in enumerate(topo.ods):
        for aa in topo.paths[od][0].arcs:
            arc[:, aa] += D[:, o]
    peak = np.quantile(arc.max(axis=1), 0.99)  # robust to measurement spikes
    scale = a.target_mlu * topo.link_capacity_full / max(peak, 1e-12)
    D *= scale
    print(f"scale factor applied to measured volumes: {scale:.1f}  (report this in the paper)")

    share = [float(x) for x in a.class_share.split(",")]
    steps, src, dst, cls, val = [], [], [], [], []
    for o, (s, d) in enumerate(topo.ods):
        for c in range(3):
            steps.append(np.arange(T))
            src.append(np.full(T, topo.node_names[s]))
            dst.append(np.full(T, topo.node_names[d]))
            cls.append(np.full(T, c))
            val.append(D[:, o] * share[c])
    out = pd.DataFrame({"step": np.concatenate(steps), "src": np.concatenate(src),
                        "dst": np.concatenate(dst), "cls": np.concatenate(cls),
                        "gbps": np.concatenate(val)})
    out = out[out.gbps > 0]
    out.to_csv(a.out, index=False)
    print(f"wrote {a.out}: {len(out):,} rows")


if __name__ == "__main__":
    main()
