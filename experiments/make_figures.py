"""Build every figure of the paper from results/*.csv into figures/ (PDF + PNG)."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
RES, FIG = ROOT / "results", ROOT / "paper" / "figures"
FIG.mkdir(parents=True, exist_ok=True)

# validated categorical slots (fixed order), neutral gray for reference lines
C = {"pmas": "#257de0", "reactive_mas": "#f47230", "central_pred": "#00b894",
     "oracle": "#6a4ce2", "static": "#8a8a8a", "pmas_noeq": "#f2a600", "pmas_et": "#ee7fac",
     "pmas_sync": "#ec4647"}
LABEL = {"pmas": "P-MAS (proposed)", "reactive_mas": "Reactive MAS", "central_pred": "Central (predictive)",
         "oracle": "Central oracle", "static": "Static (all on)", "pmas_noeq": "P-MAS w/o equity",
         "pmas_et": "P-MAS event-triggered", "pmas_sync": "P-MAS synchronous"}
MARK = {"pmas": "o", "reactive_mas": "s", "central_pred": "^", "oracle": "D", "pmas_et": "v"}

plt.rcParams.update({
    "font.size": 9, "axes.titlesize": 9, "axes.labelsize": 9, "legend.fontsize": 8,
    "axes.spines.top": False, "axes.spines.right": False, "axes.grid": True,
    "grid.color": "#e6e6e6", "grid.linewidth": 0.6, "axes.edgecolor": "#666666",
    "lines.linewidth": 2.0, "lines.markersize": 5, "savefig.dpi": 200, "font.family": "DejaVu Sans",
})


def save(fig, name):
    fig.tight_layout()
    fig.savefig(FIG / f"{name}.pdf")
    fig.savefig(FIG / f"{name}.png")
    plt.close(fig)
    print("wrote", name)


def agg(df, by, cols):
    g = df.groupby(by)[cols]
    return g.mean(), g.std().fillna(0)


# ---------------------------------------------------------------- time series
def fig_timeseries():
    steps = RES / "steps"
    sc = "nominal"
    try:
        dfs = {p: pd.read_csv(steps / f"main_{sc}_{p}_s0.csv.gz")
               for p in ["static", "reactive_mas", "pmas", "oracle"]}
    except FileNotFoundError:
        return
    ev = json.load(open(steps / f"events_{sc}_s0.json"))
    t0 = dfs["pmas"].t.min()
    win = (dfs["pmas"].t - t0) < 2 * 288
    hrs = (dfs["pmas"].t[win] - t0) * 5 / 60
    fig, ax = plt.subplots(2, 1, figsize=(7.0, 4.2), sharex=True,
                           gridspec_kw={"height_ratios": [1, 1.4]})
    ax[0].plot(hrs, dfs["static"].demand[win], color="#191919", lw=1.5)
    ax[0].set_ylabel("Offered load\n(Gb/s)")
    for e in ev:
        s = (e["start"] - t0) * 5 / 60
        if 0 <= s < 48:
            for a in ax:
                a.axvspan(s, s + e["dur"] * 5 / 60, color="#f2a600", alpha=0.18, lw=0)
    ax[0].text(0.995, 0.92, "shaded: emergency surges", transform=ax[0].transAxes,
               ha="right", va="top", fontsize=7.5, color="#666666")
    for p in ["static", "reactive_mas", "pmas", "oracle"]:
        ax[1].plot(hrs, dfs[p].power_w[win] / 1000, color=C[p], label=LABEL[p],
                   lw=1.6 if p != "static" else 1.2)
    ax[1].set_ylabel("Line-card power (kW)")
    ax[1].set_xlabel("Time since start of test week (h)")
    ax[1].set_xticks(range(0, 49, 6))
    ax[1].legend(ncol=2, loc="lower left", frameon=False)
    ax[1].set_ylim(bottom=0)
    save(fig, "fig_timeseries")


# ---------------------------------------------------------------- equity
def fig_equity():
    m = pd.read_csv(RES / "main.csv")
    pols = ["pmas", "pmas_noeq"]
    m = m[m.policy.isin(pols)]
    metrics = [("sla_c_viol_pct", "Critical SLA\nviolations (%)"), ("stretch", "Mean path\nstretch"),
               ("single_homed_well", "Single-homed\nnodes (avg)"), ("saving_pct", "Energy\nsaving (%)")]
    fig, axs = plt.subplots(1, 4, figsize=(7.0, 2.6))
    for ax, (col, lab) in zip(axs, metrics):
        mu, sd = agg(m, ["scenario", "policy"], [col])
        x = np.arange(2)
        w = 0.36
        for i, p in enumerate(pols):
            vals = [mu.loc[(s, p), col] for s in ["nominal", "stress"]]
            errs = [sd.loc[(s, p), col] for s in ["nominal", "stress"]]
            ax.bar(x + (i - 0.5) * (w + 0.02), vals, w, yerr=errs, color=C[p], label=LABEL[p],
                   edgecolor="white", linewidth=1, capsize=2, error_kw={"lw": 0.8})
        ax.set_xticks(x, ["nominal", "stress"])
        ax.set_title(lab)
        if col == "stretch_under":
            ax.set_ylim(0.9, None)
        ax.grid(axis="x", visible=False)
    h, l = axs[0].get_legend_handles_labels()
    fig.legend(h, l, loc="upper center", ncol=2, frameon=False)
    fig.tight_layout(rect=(0, 0, 1, 0.88))
    fig.savefig(FIG / "fig_equity.pdf")
    fig.savefig(FIG / "fig_equity.png")
    plt.close(fig)
    print("wrote fig_equity")


# ---------------------------------------------------------------- sensitivity
def fig_wake():
    s = pd.read_csv(RES / "sensitivity.csv")
    w = s[s.tag == "wake"]
    fig, axs = plt.subplots(1, 2, figsize=(7.0, 2.6))
    for p in ["reactive_mas", "pmas", "oracle"]:
        d = w[w.policy == p].groupby("p_wake_steps")
        mu, sd = d.mean(numeric_only=True), d.std(numeric_only=True).fillna(0)
        x = mu.index * 5
        axs[0].plot(x, mu.ev_loss_c_pct, color=C[p], marker=MARK[p], label=LABEL[p])
        axs[1].plot(x, mu.saving_pct, color=C[p], marker=MARK[p], label=LABEL[p])
    axs[0].set_ylabel("Critical loss during\nsurges (%)")
    axs[1].set_ylabel("Energy saving (%)")
    for a in axs:
        a.set_xlabel("Line-card wake-up latency (min)")
        a.set_xticks([0, 5, 10, 15])
    axs[0].legend(frameon=False, fontsize=7)
    save(fig, "fig_wake")


def fig_margin():
    s = pd.read_csv(RES / "sensitivity.csv")
    cols = ["saving_pct", "loss_c_pct", "sla_c_viol_pct"]
    z = s[s.tag == "z"].groupby("p_z")[cols].agg(["mean", "std"])
    fig, axs = plt.subplots(1, 2, figsize=(7.0, 2.6))
    for ax, col, lab in [(axs[0], "loss_c_pct", "Critical-class loss (%)"),
                         (axs[1], "sla_c_viol_pct", "Critical SLA violations (%)")]:
        ax.plot(z[("saving_pct", "mean")], z[(col, "mean")], color=C["pmas"], marker="o")
        for zz, row in z.iterrows():
            ax.annotate(f"z={zz:g}", (row[("saving_pct", "mean")], row[(col, "mean")]),
                        textcoords="offset points", xytext=(5, 4), fontsize=7.5, color="#444444")
        ax.set_xlabel("Energy saving (%)")
        ax.set_ylabel(lab)
    save(fig, "fig_margin")


# ---------------------------------------------------------------- resilience
def fig_resilience():
    """Paired view: change w.r.t. the same seed at 100% availability."""
    r = pd.read_csv(RES / "resilience.csv")
    fig, axs = plt.subplots(1, 2, figsize=(7.0, 2.6))
    for p in ["pmas", "central_pred"]:
        d = r[r.policy == p].pivot_table(index="seed", columns="availability",
                                         values=["saving_pct", "loss_c_pct"])
        for ax, col in [(axs[0], "saving_pct"), (axs[1], "loss_c_pct")]:
            delta = d[col].sub(d[col][1.0], axis=0)
            x = 100 * delta.columns.to_numpy()
            ax.errorbar(x, delta.mean(), yerr=delta.std(), color=C[p], marker=MARK[p],
                        label=LABEL[p], capsize=2)
    axs[0].set_ylabel("Change in energy\nsaving (pp)")
    axs[1].set_ylabel("Change in critical\nloss (pp)")
    for a in axs:
        a.set_xlabel("Control-component availability (%)")
        a.invert_xaxis()
        a.axhline(0, color="#8a8a8a", lw=0.8)
    axs[0].legend(frameon=False, fontsize=7, loc="lower left")
    save(fig, "fig_resilience")


# ---------------------------------------------------------------- scalability
def fig_scal():
    s = pd.read_csv(RES / "scalability.csv")
    fig, axs = plt.subplots(1, 2, figsize=(7.0, 2.6))
    for p in ["pmas", "pmas_et", "central_pred"]:
        d = s[s.policy == p].sort_values("N")
        axs[0].plot(d.N, d.kb_per_step, color=C[p], marker=MARK[p], label=LABEL[p])
        axs[1].plot(d.N, d.latency_ms, color=C[p], marker=MARK[p], label=LABEL[p])
    axs[0].set_yscale("log")
    axs[0].set_ylabel("Control traffic per\n5-min step (KB)")
    axs[1].set_ylabel("Decision latency (ms)")
    for a in axs:
        a.set_xlabel("Number of nodes N")
        a.set_xticks(sorted(s.N.unique()))
    axs[0].legend(frameon=False, fontsize=7)
    save(fig, "fig_scalability")


if __name__ == "__main__":
    for fn in [fig_timeseries, fig_equity, fig_wake, fig_margin, fig_resilience, fig_scal]:
        try:
            fn()
        except FileNotFoundError as e:
            print("skip", fn.__name__, "-", e, file=sys.stderr)
