"""Write LaTeX tables (MDPI style, booktabs) from results/*.csv into paper/tables/."""
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
RES, OUT = ROOT / "results", ROOT / "paper" / "tables"
OUT.mkdir(parents=True, exist_ok=True)

NAME = {"static": "Static (all on)", "reactive_mas": "Reactive MAS", "pmas": "\\textbf{P-MAS (proposed)}",
        "pmas_sync": "P-MAS, synchronous rounds", "pmas_noeq": "P-MAS w/o Equity agent",
        "pmas_noalert": "P-MAS w/o surge alerts", "pmas_z0": "P-MAS, no margin ($z=0$)",
        "pmas_et": "P-MAS, event-triggered", "central_pred": "Central, predictive",
        "oracle": "Central oracle (bound)"}
ORDER = ["pmas", "reactive_mas", "pmas_sync", "pmas_noeq", "pmas_noalert", "pmas_z0", "pmas_et",
         "central_pred", "oracle"]


def pm(mu, sd, nd):
    return f"{mu:.{nd}f}\\,$\\pm$\\,{sd:.{nd}f}"


def table_main(scenario):
    m = pd.read_csv(RES / "main.csv")
    m = m[m.scenario == scenario]
    g = m.groupby("policy")
    mu, sd = g.mean(numeric_only=True), g.std(numeric_only=True).fillna(0)
    cols = [("saving_pct", 1), ("loss_pct", 3), ("loss_c_pct", 3), ("ev_loss_c_pct", 2),
            ("sla_c_viol_pct", 2), ("stretch_under", 3), ("single_homed_well", 2),
            ("msgs_per_step", 0), ("latency_ms", 0)]
    lines = []
    for p in ORDER:
        if p not in mu.index:
            continue
        cells = [NAME[p]]
        for c, nd in cols:
            if c in ("msgs_per_step", "latency_ms", "stretch_under", "single_homed_well"):
                cells.append(f"{mu.loc[p, c]:.{nd}f}")
            else:
                cells.append(pm(mu.loc[p, c], sd.loc[p, c], nd))
        lines.append(" & ".join(cells) + " \\\\")
    body = "\n".join(lines)
    (OUT / f"main_{scenario}.tex").write_text(body + "\n")
    print("wrote", f"main_{scenario}.tex")


def table_forecast():
    f = pd.read_csv(RES / "forecast.csv")
    g = f.groupby(["model", "horizon_min"]).mean(numeric_only=True)
    nm = {"persist": "Persistence", "seasonal": "Seasonal naive (1 day)", "ridge": "Ridge (per node)",
          "mlp": "MLP 32--16 (per node)"}
    lines = []
    for mdl in ["persist", "seasonal", "ridge", "mlp"]:
        for h in [5, 10]:
            r = g.loc[(mdl, h)]
            lines.append(" & ".join([nm[mdl] if h == 5 else "", f"{h}",
                                     f"{r.nmae:.4f}", f"{r.nmae_critical:.4f}", f"{r.nmae_interactive:.4f}",
                                     f"{r.nmae_best_effort:.4f}", f"{r.fit_s_per_node:.2f}",
                                     f"{r.infer_ms_per_step_node:.4f}"]) + " \\\\")
        if mdl != "mlp":
            lines.append("\\midrule")
    (OUT / "forecast.tex").write_text("\n".join(lines) + "\n")
    print("wrote forecast.tex")


def table_scal():
    s = pd.read_csv(RES / "scalability.csv").sort_values(["N", "policy"])
    nm = {"pmas": "P-MAS", "pmas_et": "P-MAS (ET)", "central_pred": "Central"}
    lines = []
    for N, d in s.groupby("N"):
        first = True
        for p in ["pmas", "pmas_et", "central_pred"]:
            r = d[d.policy == p].iloc[0]
            lines.append(" & ".join([f"{int(N)} / {int(r.L)} / {int(r.F)}" if first else "", nm[p],
                                     f"{r.msgs_per_step:,.0f}".replace(",", "\\,"),
                                     f"{r.kb_per_step:,.0f}".replace(",", "\\,"),
                                     f"{r.latency_ms:.0f}", f"{r.compute_ms:.1f}",
                                     f"{r.saving_pct:.1f}"]) + " \\\\")
            first = False
        lines.append("\\midrule")
    (OUT / "scalability.tex").write_text("\n".join(lines[:-1]) + "\n")
    print("wrote scalability.tex")


def table_trace():
    """Trace-driven validation on the measured Abilene matrices (run_trace.py outputs)."""
    blocks = [("trace_abilene.csv", "Measured traffic only"),
              ("trace_abilene_surges.csv", "Measured traffic + emergency surges")]
    order = ["pmas", "reactive_mas", "pmas_noeq", "central_pred", "oracle"]
    lines = []
    for fname, title in blocks:
        f = RES / fname
        if not f.exists():
            continue
        d = pd.read_csv(f)
        n = d.seed.nunique()
        g = d.groupby("policy")
        mu, sd = g.mean(numeric_only=True), g.std(numeric_only=True).fillna(0)
        lines.append(f"\\multicolumn{{8}}{{l}}{{\\emph{{{title}}} ({n} seed{'s' if n > 1 else ''})}} \\\\")
        for p in order:
            if p not in mu.index:
                continue
            ev = mu.loc[p, "ev_loss_c_pct"] if "ev_loss_c_pct" in mu else float("nan")
            fmt = (lambda c, nd: pm(mu.loc[p, c], sd.loc[p, c], nd)) if n > 1 else \
                (lambda c, nd: f"{mu.loc[p, c]:.{nd}f}")
            cells = [NAME[p], fmt("saving_pct", 1), fmt("loss_pct", 3), fmt("loss_c_pct", 3),
                     "--" if ev != ev else fmt("ev_loss_c_pct", 2), fmt("sla_c_viol_pct", 2),
                     f"{mu.loc[p, 'stretch']:.3f}", f"{mu.loc[p, 'single_homed_well'] + mu.loc[p, 'single_homed_under']:.2f}"]
            lines.append(" & ".join(cells) + " \\\\")
        lines.append("\\midrule")
    if lines:
        (OUT / "trace.tex").write_text("\n".join(lines[:-1]) + "\n")
        print("wrote trace.tex")


if __name__ == "__main__":
    for fn, arg in [(table_forecast, None), (table_main, "nominal"), (table_main, "stress"),
                    (table_scal, None), (table_trace, None)]:
        try:
            fn(arg) if arg else fn()
        except (FileNotFoundError, KeyError) as e:
            print("skip", fn.__name__, arg, e)
