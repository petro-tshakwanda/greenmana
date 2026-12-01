# GreenMANA — Step-by-step guide on Windows 11

This guide takes you from an empty Windows 11 PC to (1) the full set of experiments,
(2) the figures and tables, and (3) the compiled MDPI *Network* manuscript. Every
command says **where** to run it.

> **Conventions**
> * "**PowerShell**" = Windows Terminal → PowerShell (press `Win + X` → *Terminal*).
> * The project folder is assumed to be `C:\Research\greenmana`. Change it if you like,
>   but avoid paths with spaces or OneDrive-synced folders (sync locks files during runs).
> * Code blocks contain **only the command** — copy the whole line as it is.
>   Never paste error messages back into PowerShell; PowerShell tries to run them as commands.
> * After step 2, your prompt starts with `(.venv)`; that prefix is shown by PowerShell,
>   you never type it.

---

## 0. What is in the package

```
greenmana\
├─ greenmana\              ← the simulator (Python package)
│   ├─ topology.py         Abilene, Waxman and CSV topologies, bundled links, k-shortest paths
│   ├─ traffic.py          class-aware diurnal traffic + emergency surges; CSV trace loader
│   ├─ forecast.py         per-node Predictor agents (ridge, MLP, persistence, seasonal)
│   ├─ acl.py              FIPA-ACL messages + bus (counts messages, bytes, latency)
│   ├─ netmodel.py         parameters, path selection, data-plane & power model
│   ├─ controllers.py      Static, decentralized MAS (P-MAS), centralized controller
│   └─ sim.py              simulation loop, policy registry, metric summaries
├─ experiments\
│   ├─ run_all.py          ALL experiments of the paper → results\*.csv
│   ├─ make_figures.py     results → paper\figures\*.pdf|png
│   ├─ make_tables.py      results → paper\tables\*.tex
│   └─ run_trace.py        run the policies on YOUR measured trace
├─ tools\                 abilene_tm_to_trace.py (public measured Abilene matrices),
│                          pcap_to_trace.py + capture_campus.ps1 (campus captures)
├─ data\                   Abilene node/link CSV templates
├─ tests\test_smoke.py     1-minute sanity test
├─ paper\                  MDPI LaTeX manuscript (manuscript.tex, Definitions\, figures\, tables\)
├─ results\                CSV outputs of the reference run (shipped, so you can compare)
└─ requirements.txt
```

---

## 1. Install the prerequisites (one time, ~15 min)

### 1.1 Python 3.12
**PowerShell:**
```powershell
winget install -e --id Python.Python.3.12
```
(Or download the installer from python.org and **tick "Add python.exe to PATH"**.)
Close and reopen the Terminal, then check:
```powershell
py -3.12 --version
```
Expected: `Python 3.12.x`. Any version 3.10–3.13 works.

### 1.2 Git (to publish the code — needed for the paper's Data Availability statement)
```powershell
winget install -e --id Git.Git
```

### 1.3 LaTeX (choose one)
* **Option A – local (MiKTeX):**
  ```powershell
  winget install -e --id MiKTeX.MiKTeX
  winget install -e --id StrawberryPerl.StrawberryPerl   # needed by latexmk
  ```
  Open *MiKTeX Console* once → *Updates* → *Check for updates* → *Update now*.
  In *Settings*, set "Install missing packages on-the-fly" to **Yes**.
* **Option B – Overleaf (no install):** zip the `paper\` folder and upload it as a new
  project (*New Project → Upload Project*). Set the compiler to **pdfLaTeX**.

### 1.4 Wireshark (optional — only if you want to use your own captures, Section 7)
```powershell
winget install -e --id WiresharkFoundation.Wireshark
```

### 1.5 An editor (optional)
```powershell
winget install -e --id Microsoft.VisualStudioCode
```
Then install the *Python* and *LaTeX Workshop* extensions.

---

## 2. Unpack the project and create a virtual environment

1. Unzip `greenmana.zip` into `C:\Research\` so that `C:\Research\greenmana\README.md` exists.
2. **PowerShell:**
```powershell
cd C:\Research\greenmana
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
```
If you see *"running scripts is disabled on this system"*, run once:
```powershell
Set-ExecutionPolicy -Scope CurrentUser RemoteSigned
```
and repeat `.\.venv\Scripts\Activate.ps1`. Your prompt now starts with `(.venv)`.
**Every later command assumes the venv is active** (re-run `Activate.ps1` in each new terminal).

3. Install the dependencies:
```powershell
python -m pip install --upgrade pip
pip install -r requirements.txt
```

---

## 3. Check that everything works (~1 min)

**PowerShell, in `C:\Research\greenmana`:**
```powershell
python -m pytest -q
```
Expected: `4 passed`. Then a fast end-to-end run of every experiment (5–15 min):
```powershell
python experiments\run_all.py --exp all --quick
```
This overwrites `results\*.csv` with small-sample numbers, so **don't use the quick
results in the paper**. (A copy of the reference results is in `results_reference\`.)

---

## 4. Run the full experiments (the numbers in the paper)

**PowerShell, in `C:\Research\greenmana`:**
```powershell
python experiments\run_all.py --exp all --workers 6
```
* `--workers` = parallel processes. Use *number of CPU cores − 1*
  (see *Task Manager → Performance → CPU → Cores*). The reference run took about
  **1 h 40 min with 2 workers**; with 6 workers expect roughly 40–60 min.
* Defaults reproduce the paper exactly: forecast + main comparison with 7 test days
  (`--test-days 7`, 5 seeds), sensitivity/resilience with 3 test days
  (`--test-days-aux 3`, 3 seeds), scalability on N = 12, 25, 50, 100.
* Keep the laptop plugged in and disable sleep during the run
  (*Settings → System → Power & battery → Screen and sleep → Never*).
* You can run experiments separately, e.g.
  ```powershell
  python experiments\run_all.py --exp forecast
  python experiments\run_all.py --exp main --seeds 5
  python experiments\run_all.py --exp sensitivity,resilience
  python experiments\run_all.py --exp scalability
  ```

What each experiment produces (`results\`):

| File | Experiment | Paper |
|---|---|---|
| `forecast.csv` | per-node forecaster accuracy (persistence, seasonal, ridge, MLP) | Table 5 |
| `main.csv` | 9 policies × 2 scenarios (nominal, stress) × 5 seeds, 7 test days | Tables 6–7, Fig. 3 |
| `steps\*.csv.gz` | per-5-min metrics for seed 0 (time-series figure) | Fig. 2 |
| `sensitivity.csv` | wake-up latency 0–15 min, forecast margin z | Figs. 4–5 |
| `resilience.csv` | agent/controller availability 100 %→90 % | Fig. 6 |
| `scalability.csv` | Abilene + Waxman topologies N = 12…100 | Table 8, Fig. 7 |
| `trace_abilene.csv`, `trace_abilene_surges.csv` | measured Abilene traffic (Section 7A), via `run_trace.py` | Table 9 |

Results are deterministic for a given seed, so your numbers should match
`results_reference\` up to floating-point noise; wall-clock times and latencies that
include measured compute time will differ with your CPU.

---

## 5. Build figures and tables

**PowerShell, in `C:\Research\greenmana`:**
```powershell
python experiments\make_figures.py
python experiments\make_tables.py
```
This writes `paper\figures\fig_*.pdf` (+ `.png` previews) and `paper\tables\*.tex`,
which `paper\manuscript.tex` includes directly — so after a new run the manuscript
updates itself. **Read the new numbers and update the text** (abstract, results
paragraphs, conclusions) wherever a value changed.

---

## 6. Compile the manuscript

**Option A (MiKTeX), PowerShell:**
```powershell
cd paper
latexmk -pdf manuscript.tex
start manuscript.pdf
cd ..
```
Without Perl/latexmk: `pdflatex manuscript.tex` **twice** (references are internal,
so BibTeX is not needed).

References live in `paper\references_src.tex`. After adding or removing `\cite{...}`
commands, re-order the bibliography (MDPI numbers references by first citation):
```powershell
cd paper
python build_bib.py
```

**Option B (Overleaf):** zip the `paper` folder (right-click → *Compress to ZIP file*),
upload, compile with pdfLaTeX.

---

## 7. (Recommended) Validate on real, measured traffic

Reviewers will ask whether the results hold on real traffic. There are two routes:

| Route | Data | Effort | What it shows |
|---|---|---|---|
| **A. Public measured Abilene matrices** | Real 5-min OD matrices of the same Abilene backbone (2004, 24 weeks) | ~30 min, no permissions | Same topology as the paper, real demand dynamics → direct "trace-driven validation" |
| **B. Your own campus captures** | Packet headers or flow records from UNM | Days of capture + IT/IRB approval | A second, real network (campus + branch campuses) and real DSCP/port classes |

Do A first (it is enough for a convincing validation subsection); add B if you can get the data.

### 7A. Measured Abilene traffic matrices (no capture needed)

1. In your browser open `https://www.cs.utexas.edu/~yzhang/research/AbileneTM/` and download
   **X01.gz** and **X02.gz** (two consecutive weeks, 1 and 8 March 2004 = 14 days), plus the
   readme and topology files. Save them in `C:\Research\greenmana\data\abilene\`.
2. Open the readme/topology file there and **check the PoP order** of the 12 nodes. The converter
   assumes alphabetical order `ATLAM5, ATLAng, CHINng, DNVRng, HSTNng, IPLSng, KSCYng, LOSAng,
   NYCMng, SNVAng, STTLng, WASHng`; if the file says otherwise, pass it with `--order A,B,C,...`.
3. Convert (PowerShell, in `C:\Research\greenmana`, venv active):
   ```powershell
   python tools\abilene_tm_to_trace.py --files data\abilene\X01.gz data\abilene\X02.gz --out data\abilene_real_trace.csv
   ```
   Note the printed **scale factor** (2004 volumes are rescaled so the peak shortest-path
   utilisation is 0.5, as in the paper) and the share of zero/missing entries.
4. Run the validation (about 30–60 min):
   ```powershell
   python experiments\run_trace.py --trace data\abilene_real_trace.csv --train-days 7 --test-days 6 --out results\trace_abilene.csv
   python experiments\run_trace.py --trace data\abilene_real_trace.csv --train-days 7 --test-days 6 --surges --seeds 3 --out results\trace_abilene_surges.csv
   ```
   The first run uses only measured traffic; the second overlays the paper's emergency surges
   on it (to test the Equity agent on real background traffic).

What to state in the paper: data source and weeks, the rescaling factor, and that the measured
matrices carry no service class, so each OD demand is split 15/35/50 % into
critical/interactive/best-effort (`--class-share`). Cite the dataset as Zhang et al.'s Abilene
traffic matrices (see the readme for the requested citation).

### 7B. Your own campus traffic

**Before capturing anything:** capturing campus traffic is monitoring of people. Get written
approval from UNM IT / the network owner and ask the IRB whether a review or exemption is
needed. Capture headers only (no payload), keep raw files on an encrypted disk, and delete them
after aggregation — the scripts below only ever output per-5-minute totals between named
network zones, never IP addresses.

**Step 1 – check what you already have.** Your CCWC 2023 captures are probably too short.
The forecasters need at least 5 consecutive days (3 training + 1 test + 1), ideally 11–14:
```powershell
& "C:\Program Files\Wireshark\capinfos.exe" D:\captures\campus.pcapng
```
Look at "Capture duration". If it is shorter than 5 days, use step 2.

**Step 2 – get multi-day data (pick one).**
* **Best: flow records from IT.** Ask UNM IT for NetFlow/IPFIX/sFlow exports (or per-VLAN
  5-minute byte counters) for 14 days, with internal subnets per building/zone and DSCP if
  available. Ask them to aggregate to `step,src_zone,dst_zone,cls,bytes` themselves if they
  prefer not to share flows; then convert bytes → Gb/s (`bytes*8/300/1e9`) and you have a trace.
* **Or: capture headers yourself** on a PC attached to a SPAN/mirror port or TAP that IT
  provides (Administrator PowerShell):
  ```powershell
  & "C:\Program Files\Wireshark\dumpcap.exe" -D
  powershell -ExecutionPolicy Bypass -File tools\capture_campus.ps1 -Interface 3 -OutDir D:\captures
  ```
  (use the interface number from `-D`). It stores 96-byte headers in hourly files; leave it
  running 11–14 days, then press Ctrl+C. Budget roughly 5–50 GB per day depending on traffic.

**Step 3 – describe the campus as a small topology.** Edit copies of the examples:
* `data\campus_nodes_example.csv` → `data\campus_nodes.csv`: one row per zone/router
  (`name,lat,lon,mass,underserved`). `mass` ≈ number of users; set `underserved=1` for branch
  campuses or other low-redundancy sites.
* `data\campus_links_example.csv` → `data\campus_links.csv`: physical links between zones
  (`u,v,km`). Ask IT how many parallel cables (LAG members) each uplink has; use that as `--bundle`.
* `data\prefix_map_example.csv` → `data\prefix_map.csv`: which subnet belongs to which zone.
  The last line `0.0.0.0/0,Border` maps everything off campus to the border router.

**Step 4 – aggregate packets into a trace** (venv active, project root):
```powershell
python tools\pcap_to_trace.py --pcap-dir D:\captures --map data\prefix_map.csv --out data\campus_trace.csv --class-from-port
```
(or `--packets data\packets.csv` if you exported a CSV with tshark). It prints the number of
days, the start date (aligned to local midnight; `--utc-offset -6` during daylight time) and
the share of each class. `--class-from-port` uses ports (e.g. Zoom/STUN media → critical) when
DSCP is not set, which is typical on campus networks; mention this rule in the paper.

**Step 5 – run the validation:**
```powershell
python experiments\run_trace.py --trace data\campus_trace.csv --nodes data\campus_nodes.csv --links data\campus_links.csv --bundle 2 --cable-gbps 10 --target-mlu 0.5 --train-days 7 --test-days 3 --out results\trace_campus.csv
```
With only 5–6 days use `--train-days 3 --test-days 1`. `--target-mlu` rescales the measured
volumes to a given peak utilisation; drop it to use the real volumes against the real link
capacities (then set `--bundle/--cable-gbps` to the real values).

### 7C. Put it in the paper

Send me `results\trace_abilene*.csv` (and `trace_campus.csv`) and I'll write the subsection,
or add a subsection "Trace-Driven Validation" at the end of Section 6 yourself: data source and
period, preprocessing (rescaling factor, class assignment rule, surge overlay), a table with the
same columns as Table 6 for Reactive MAS, P-MAS, P-MAS w/o Equity, Central and Oracle, and two or
three sentences on whether the synthetic-traffic conclusions (≈50 % saving, equity at no energy
cost, staggered rounds) hold on real traffic. On a campus star topology the survivability
floor may cost energy (in a test with synthetic packets, removing it raised the saving from
39 % to 55 % but single-homed several zones), so report what you find honestly.

---

## 8. Publish code and data (required by MDPI's Data Availability statement)

Follow **`GITHUB_SETUP.md`** (in the project folder): it creates
https://github.com/petro-tshakwanda/greenmana, runs the tests automatically on GitHub, and
obtains the Zenodo DOI to put into the manuscript.

---

## 9. Before you submit to MDPI *Network* — checklist

1. **Authors & affiliations:** check names, ORCIDs (`\orcidauthorA`…), emails,
   corresponding author in `manuscript.tex`.
2. **Extended conference paper:** the `\conference{}` note cites the CCWC 2023 paper.
   MDPI expects substantial new content; state in the cover letter what is new
   (closed-loop energy/equity control, new agents & protocol, forecasting study,
   resilience, scalability, open simulator — the original contributed architecture +
   classifier/predictor accuracy only) and do not reuse sentences from the
   IEEE version (the submission is checked with iThenticate; IEEE holds that copyright).
3. **Generative-AI disclosure (mandatory at MDPI):** this draft was produced with an
   AI assistant. Keep and adapt the GenAI statements in *Materials and Methods* and
   *Acknowledgments*, then **rewrite, verify and own every sentence**.
4. **Verify every reference** (DOI, pages, year) — open each one; fix anything off.
5. **Re-run** the full experiments yourself (Section 4) and confirm the numbers.
6. Funding: the NSF EPSCoR grant from your CCWC paper is pre-filled — confirm it still applies.
7. Prepare a cover letter, suggested reviewers, and upload via
   https://susy.mdpi.com (journal: *Network*, type: *Article*).

---

## 10. Troubleshooting

| Symptom | Fix |
|---|---|
| `The term '(.venv)' / 'PS>' / '+' is not recognized` or `Missing expression after unary operator '+'` | You pasted the prompt or an error message. Copy only the command line itself |
| `py` not found | Reinstall Python with "Add to PATH", or use the full path `C:\Users\<you>\AppData\Local\Programs\Python\Python312\python.exe` |
| `Activate.ps1 cannot be loaded` | `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` |
| `ModuleNotFoundError: greenmana` | Run commands from the project root `C:\Research\greenmana` |
| Run is very slow | Lower `--workers` if RAM < 8 GB; use `--seeds 3`; close other apps |
| `BrokenProcessPool` | Usually out of memory: use `--workers 2` |
| MiKTeX asks to install packages | Accept (or enable on-the-fly installation) |
| `latexmk` not found / Perl error | Install Strawberry Perl, or run `pdflatex manuscript.tex` twice |
| Figures missing in PDF | Run `python experiments\make_figures.py` before compiling |
| `logo-mdpi-eps-converted-to.pdf not found` | The MDPI logo is EPS. MiKTeX converts it automatically (Ghostscript is bundled); if not, run `pdflatex -shell-escape manuscript.tex` once, or compile on Overleaf |
| `missing bib entries` from `build_bib.py` | You cited a key that is not in `references_src.tex`: add a `\bibitem` for it |
