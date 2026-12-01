"""Fast sanity checks (~1 min). Run:  python -m pytest -q   or   python tests/test_smoke.py"""
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from greenmana.acl import ACLMessage  # noqa: E402
from greenmana.netmodel import Params  # noqa: E402
from greenmana.sim import run, summarize  # noqa: E402
from greenmana.topology import abilene  # noqa: E402
from greenmana.traffic import generate  # noqa: E402


def test_topology():
    t = abilene()
    assert (t.N, t.L) == (12, 15)
    assert all(len(t.paths[od]) >= 1 for od in t.ods)


def test_traffic_shape_and_positive():
    t = abilene()
    tr = generate(t, days=10, seed=1)
    assert tr.demand.shape == (10 * 288, len(t.ods) * 3)
    assert np.all(tr.demand >= 0)


def test_acl_size():
    m = ACLMessage("inform", "n0", "l3", "contrib", {"load": [1.0, 2.0]})
    assert m.size_bytes() > 20


def test_policies_run_and_save_energy():
    t = abilene()
    tr = generate(t, days=10, seed=2)
    st = run("static", t, tr, Params(), train_days=7, steps=48)
    pm = run("pmas", t, tr, Params(), train_days=7, steps=48)
    s = summarize(pm, st)
    assert s["saving_pct"] > 10
    assert s["loss_pct"] < 5
    assert s["msgs_per_step"] > 0


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
