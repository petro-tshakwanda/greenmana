"""Lightweight traffic forecasters used by Predictor agents.

Each Predictor agent forecasts only the flows its node originates (local
learning, no raw data leaves the node). Forecasts are direct multi-horizon:
a separate model per horizon h in {0..H}, where h=0 means "the step about to
be executed" (information available up to t-1).
"""
from __future__ import annotations

import numpy as np
from sklearn.linear_model import Ridge
from sklearn.neural_network import MLPRegressor

from .traffic import STEPS_PER_DAY

DAY = STEPS_PER_DAY


def features(Dn, ts, h, flows):
    """Feature matrix for predicting Dn[t+h, f] using data up to t-1.

    Dn: normalized demand (T, F); ts: target base times (array); flows: indices.
    Returns X with rows ordered (t major, flow minor).
    """
    ts = np.asarray(ts)
    tgt = ts + h
    cols = [
        Dn[ts - 1][:, flows], Dn[ts - 2][:, flows], Dn[ts - 3][:, flows],
        Dn[tgt - DAY][:, flows], Dn[tgt - DAY - 1][:, flows], Dn[tgt - DAY + 1][:, flows],
        Dn[tgt - 2 * DAY][:, flows],
        np.mean([Dn[ts - k][:, flows] for k in range(1, 7)], axis=0),
    ]
    hours = (tgt % DAY) * 2 * np.pi / DAY
    n = len(flows)
    tod = [np.repeat(np.sin(hours)[:, None], n, 1), np.repeat(np.cos(hours)[:, None], n, 1),
           np.repeat(np.sin(2 * hours)[:, None], n, 1), np.repeat(np.cos(2 * hours)[:, None], n, 1)]
    X = np.stack(cols + tod, axis=-1)  # (len(ts), n, feat)
    return X.reshape(-1, X.shape[-1])


class NodePredictor:
    """Per-node forecaster: one model per (class, horizon)."""

    def __init__(self, flows, f_cls, kind="ridge", H=1, z=1.0, ewma=0.05, seed=0):
        self.flows = np.asarray(flows)
        self.cls = np.asarray(f_cls)[self.flows]
        self.kind, self.H, self.z, self.ewma, self.seed = kind, H, z, ewma, seed
        self.models = {}
        self.sig2 = None  # (H+1, nflows) normalized residual variance

    def _new_model(self):
        if self.kind == "ridge":
            return Ridge(alpha=1.0)
        if self.kind == "mlp":
            return MLPRegressor(hidden_layer_sizes=(32, 16), max_iter=300, early_stopping=True,
                                random_state=self.seed)
        return None

    def fit(self, D, t_end, scale):
        """Fit on data before t_end (exclusive). `scale` is per-flow normalizer."""
        self.scale = scale[self.flows]
        Dn = D / scale[None, :]
        ts = np.arange(2 * DAY + 3, t_end - self.H)
        self.sig2 = np.zeros((self.H + 1, len(self.flows)))
        for h in range(self.H + 1):
            y_all = Dn[ts + h][:, self.flows]
            if self.kind in ("ridge", "mlp"):
                X = features(Dn, ts, h, self.flows)
                for c in range(3):
                    m = np.tile(self.cls == c, len(ts))
                    if not m.any():
                        continue
                    mdl = self._new_model()
                    Xc, yc = X[m], y_all.reshape(-1)[m]
                    if self.kind == "mlp" and len(yc) > 40000:
                        idx = np.random.default_rng(self.seed).choice(len(yc), 40000, replace=False)
                        Xc, yc = Xc[idx], yc[idx]
                    mdl.fit(Xc, yc)
                    self.models[(c, h)] = mdl
            pred = self._predict_norm(Dn, ts, h)
            self.sig2[h] = np.mean((pred - y_all) ** 2, axis=0) + 1e-6
        return self

    def _predict_norm(self, Dn, ts, h):
        ts = np.atleast_1d(ts)
        if self.kind == "persist":
            return Dn[ts - 1][:, self.flows]
        if self.kind == "seasonal":
            return Dn[ts + h - DAY][:, self.flows]
        X = features(Dn, ts, h, self.flows)
        out = np.empty(len(ts) * len(self.flows))
        cl = np.tile(self.cls, len(ts))
        for c in range(3):
            m = cl == c
            if m.any():
                mdl = self.models[(c, h)]
                if self.kind == "ridge":  # fast path: plain dot product
                    out[m] = X[m] @ mdl.coef_ + mdl.intercept_
                else:
                    out[m] = mdl.predict(X[m])
        return np.maximum(out.reshape(len(ts), len(self.flows)), 0.0)

    def predict(self, D, t):
        """Return mean and upper bound (H+1, nflows) in Gb/s, using data < t."""
        Dn_view = _NormView(D, self.scale, self.flows)
        mean = np.empty((self.H + 1, len(self.flows)))
        for h in range(self.H + 1):
            mean[h] = self._predict_norm(Dn_view, np.array([t]), h)[0]
        sig = np.sqrt(self.sig2)
        ub = mean + self.z * sig
        return mean * self.scale, ub * self.scale

    def update(self, D, t, last_pred_mean):
        """After observing D[t], update the residual variance (h=0 only is exact;
        other horizons updated with the h=0 error inflated by sqrt(h+1))."""
        err = (D[t, self.flows] - last_pred_mean[0]) / self.scale
        a = self.ewma
        for h in range(self.H + 1):
            self.sig2[h] = (1 - a) * self.sig2[h] + a * (err ** 2) * (h + 1)


class _NormView:
    """Lazy normalized view on D restricted to some flows (avoids copying D)."""

    def __init__(self, D, scale_local, flows):
        self.D, self.s, self.flows = D, scale_local, flows

    def __getitem__(self, idx):
        rows = self.D[idx]
        if rows.ndim == 1:
            rows = rows[None, :]
        out = np.zeros_like(rows)
        out[:, self.flows] = rows[:, self.flows] / self.s[None, :]
        return out
