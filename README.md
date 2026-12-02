# GreenMANA

[![tests](https://github.com/petro-tshakwanda/greenmana/actions/workflows/tests.yml/badge.svg)](https://github.com/petro-tshakwanda/greenmana/actions/workflows/tests.yml)
[![DOI](https://zenodo.org/badge/DOI/10.5281/zenodo.24761006.svg)](https://doi.org/10.5281/zenodo.24761006)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

**Predictive, energy- and equity-aware multi-agent management for sustainable and inclusive
backbone networks.** Simulator, experiment scripts, configuration and all raw results
supporting the article:

> P. M. Tshakwanda, H. B. Tsegaye, A. Karukutla, R. Almaayn, A. M. Ali, J. Zhang, Y. S. Chen,
> Z. Li, H. Kumar and M. Devetsikiotis, "GreenMANA: Predictive, Energy- and Equity-Aware Multi-Agent Management
> for Sustainable and Inclusive Backbone Networks," submitted to *Network* (MDPI), 2026.

GreenMANA (Green **M**ulti-**A**gent-based autonomic **N**etwork management **A**rchitecture)
extends our CCWC 2023 multi-agent simulation framework into a closed-loop system: Node agents
forecast demand, route flows and enforce an explicit Equity role; Link agents size the active
cables of bundled links and negotiate sleeping through a Contract-Net.

## Repository layout

| Path | Content |
|---|---|
| `greenmana/` | simulator package (topologies, traffic, forecasters, FIPA-ACL agents, controllers) |
| `experiments/` | `run_all.py` (all paper experiments), `run_trace.py` (measured traffic), `run_tuning.py` (hyperparameter tuning study), `run_coverage.py` (calibration of the forecast margin), `make_figures.py`, `make_tables.py` |
| `tools/` | converters for the measured Abilene matrices and for campus packet captures |
| `data/` | Abilene topology and campus templates (third-party traffic data are not redistributed) |
| `results/` | raw CSV results behind every table and figure of the article (`steps/`: per-5-min traces, seed 0) |
| `results_reference/` | an independent earlier run, for comparison |
| `paper/` | LaTeX manuscript (MDPI template), figures and generated tables |
| `GUIDE.md` | step-by-step instructions for Windows 11 |

## Quick start (Python â‰¥ 3.10)

```bash
python -m venv .venv
# Windows: .venv\Scripts\Activate.ps1     Linux/macOS: source .venv/bin/activate
pip install -r requirements.txt
python -m pytest -q                                   # 4 smoke tests
python experiments/run_all.py --exp all --workers 4   # all experiments -> results/
python experiments/make_figures.py                    # -> paper/figures/
python experiments/make_tables.py                     # -> paper/tables/
python experiments/run_tuning.py --seeds 3 --workers 2   # forecaster tuning study -> results/tuning_*.csv (~20-40 min)
python experiments/run_coverage.py --seeds 3             # calibration of d_hat + z*sigma -> results/coverage.csv (~5 min)
```

Results are deterministic for a given seed; only wall-clock times and measured latencies
depend on the computer.

## Measured traffic

The trace-driven validation uses the public Abilene traffic matrices of Y. Zhang
(<https://www.cs.utexas.edu/~yzhang/research/AbileneTM/>), which are not redistributed here.
Download `X01.gz` and `X02.gz` into `data/abilene/` and run

```bash
python tools/abilene_tm_to_trace.py --files data/abilene/X01.gz data/abilene/X02.gz --out data/abilene_real_trace.csv
python experiments/run_trace.py --trace data/abilene_real_trace.csv --train-days 7 --test-days 6 --out results/trace_abilene.csv
python experiments/run_trace.py --trace data/abilene_real_trace.csv --train-days 7 --test-days 6 --surges --seeds 3 --out results/trace_abilene_surges.csv
```

## Policies (`greenmana/sim.py`)

| name | description |
|---|---|
| `static` | shortest paths, all cables on (reference) |
| `reactive_mas` | agents planning on the last measurement |
| `pmas` | **proposed**: ridge forecasts + margin, Equity role, staggered rounds |
| `pmas_sync`, `pmas_noeq`, `pmas_noalert`, `pmas_z0`, `pmas_et`, `pmas_bcast` | ablations |
| `central_pred`, `oracle` | centralized controller with forecasts / perfect knowledge |

## Citation and license

Please cite the article above (see also `CITATION.cff`). Code: MIT license. No personal data
are included.

Funding: partially funded by the Research Center for Distributed Resilient and
Emergent-Intelligence-Based Additive Manufacturing (DREAM) under NSF E-RISE RII Award OIA-2417062.
