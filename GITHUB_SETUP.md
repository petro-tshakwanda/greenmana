# Publishing GreenMANA on GitHub and Zenodo (Windows 11)

Result: a public repository **https://github.com/petro-tshakwanda/greenmana** with the code,
scripts, configuration and all raw results, an automatic test run on Windows and Linux, and a
permanent **Zenodo DOI** to quote in the Data Availability Statement.

All commands are typed in **PowerShell** (Windows Terminal). Copy only the command lines.
Time needed: about 30 minutes.

---

## 0. What the package already contains for GitHub

| File | Purpose |
|---|---|
| `README.md` | the repository's front page (badges, layout, how to reproduce, citation) |
| `LICENSE` | MIT license for the code (you may change it; MIT is common for research code) |
| `CITATION.cff` | makes GitHub show a "Cite this repository" button |
| `.zenodo.json` | title, authors and description Zenodo uses for the DOI record |
| `.github/workflows/tests.yml` | runs the smoke tests on Windows and Ubuntu at every push |
| `.gitignore` | keeps out the virtual env, LaTeX build files, raw captures, the third-party Abilene files, **and the manuscript sources** (`manuscript.tex/.pdf`, `references_src.tex`) until the article is accepted |
| `.gitattributes` | consistent line endings |

> **Why keep the manuscript private?** Publishing it on GitHub makes it a public preprint.
> MDPI allows preprints, but it is your choice; after acceptance delete the last three lines
> of `.gitignore` and push again. The figures and generated tables in `paper/` are published.

---

## 1. Put the latest files into your project folder

Download the latest `greenmana.zip` from the chat, then:

```powershell
Expand-Archive -Path "$env:USERPROFILE\Downloads\greenmana.zip" -DestinationPath C:\Research\update -Force
robocopy C:\Research\update\greenmana C:\Research\greenmana /E /XD .venv data results results_reference
robocopy C:\Research\update\greenmana\data C:\Research\greenmana\data /E /XC /XN /XO
cd C:\Research\greenmana
dir -Force
```

`dir -Force` must list `.gitignore`, `.gitattributes`, `.zenodo.json`, `.github`, `LICENSE`,
`CITATION.cff`. (Your `results` folder is not overwritten; it already holds your run.)

## 2. Install Git and the GitHub CLI (once)

```powershell
winget install -e --id Git.Git
winget install -e --id GitHub.cli
```

**Close and reopen** the Terminal, then check:

```powershell
git --version
gh --version
```

## 3. Tell Git who you are (once)

```powershell
git config --global user.name "Petro M. Tshakwanda"
git config --global user.email "pmushidi@unm.edu"
git config --global init.defaultBranch main
```

(To keep your email private, use the "noreply" address shown at
https://github.com/settings/emails instead.)

## 4. Log in to GitHub from the terminal (once)

```powershell
gh auth login
```

Answer: **GitHub.com** → **HTTPS** → **Yes** (authenticate Git) → **Login with a web browser**.
Copy the 8-character code, press Enter, paste it in the browser, and approve as
`petro-tshakwanda`. Check:

```powershell
gh auth status
```

## 5. Create the local repository and check what will be published

```powershell
cd C:\Research\greenmana
git init
git add .
git status
```

Check the list carefully: there must be **no** `.venv`, `data\abilene\`, `abilene_real_trace.csv`,
`.pcap/.pcapng`, `paper\manuscript.tex` or `paper\manuscript.pdf`. Show the largest files
(GitHub rejects files over 100 MB; everything here should be a few MB at most):

```powershell
git ls-files | ForEach-Object { Get-Item $_ } | Sort-Object Length -Descending | Select-Object -First 10 Name, Length
```

Then commit:

```powershell
git commit -m "GreenMANA v1.0.0: simulator, experiment scripts and results for the MDPI Network article"
```

## 6. Create the GitHub repository and push

```powershell
gh repo create petro-tshakwanda/greenmana --public --source . --remote origin --push --description "GreenMANA: predictive, energy- and equity-aware multi-agent network management (simulator, scripts and results)"
```

Open it:

```powershell
gh repo view --web
```

You should see the README with the badges. (Alternative without the CLI: create an empty
repository named `greenmana` at https://github.com/new, **without** README/license, then run
`git remote add origin https://github.com/petro-tshakwanda/greenmana.git` and
`git push -u origin main`.)

## 7. Check the automatic tests

On the repository page click **Actions**. The `tests` workflow runs on Windows and Ubuntu and
should turn green within ~3 minutes. From PowerShell:

```powershell
gh run list --limit 3
```

Optional repository polish (web page → ⚙ next to **About**): add the topics
`multi-agent-systems`, `green-networking`, `traffic-engineering`, `network-simulation`.

## 8. Connect Zenodo (once)

1. Go to https://zenodo.org → **Log in** → **Log in with GitHub** → authorise.
2. Top-right menu (your name) → **GitHub**.
3. Click **Sync now**, find `petro-tshakwanda/greenmana` and switch it **On**.

Zenodo now archives every GitHub *release* of this repository and gives it a DOI.

## 9. Make the release (this creates the DOI)

```powershell
cd C:\Research\greenmana
gh release create v1.0.0 --title "GreenMANA v1.0.0 (MDPI Network submission)" --notes "Code, experiment scripts, configuration and raw results supporting the article submitted to MDPI Network. Reproduce with: python experiments/run_all.py --exp all"
```

Wait 2–5 minutes, then in Zenodo open the GitHub page again (or https://zenodo.org/me/uploads):
the release appears with a DOI such as `10.5281/zenodo.1234567`. Zenodo shows two DOIs:
* the **version DOI** (this exact v1.0.0 snapshot) — use this one in the article, because it
  pins the results behind the paper;
* the **concept DOI** ("Cite all versions") — always resolves to the newest version.

## 10. Put the DOI into the README and the manuscript

Replace `XXXXXXX` with your number (e.g. `1234567`) in both files. In PowerShell:

```powershell
$doi = "1234567"
(Get-Content README.md) -replace "XXXXXXX", $doi | Set-Content README.md -Encoding utf8
(Get-Content paper\manuscript.tex) -replace "zenodo.XXXXXXX", "zenodo.$doi" -replace " \[AUTHORS: replace XXXXXXX with the Zenodo DOI\]", "" | Set-Content paper\manuscript.tex -Encoding utf8
git add README.md
git commit -m "Add Zenodo DOI badge"
git push
```

(`manuscript.tex` is updated locally only, because it is not published.) Recompile the paper:

```powershell
cd paper
latexmk -pdf manuscript.tex
cd ..
```

The Data Availability Statement then reads:

> The simulator, experiment scripts, configuration and all raw results supporting this article
> are openly available on GitHub at https://github.com/petro-tshakwanda/greenmana and archived
> on Zenodo at https://doi.org/10.5281/zenodo.1234567. The measured Abilene traffic matrices
> used in Section 6.8 are publicly available from their original source [46]. No personal data
> were used.

## 11. Later changes (revisions requested by reviewers)

```powershell
git add .
git commit -m "Revision 1: <what changed>"
git push
gh release create v1.1.0 --title "GreenMANA v1.1.0 (revision 1)" --notes "<what changed>"
```

Each release gets its own Zenodo version DOI; update the DOI in the revised manuscript.
After acceptance, delete the last three lines of `.gitignore`, then `git add paper` /
`git commit` / `git push` to publish the manuscript sources too.

---

## Troubleshooting

| Symptom | Fix |
|---|---|
| `git` or `gh` not recognised | Close and reopen the Terminal after `winget install` |
| `gh repo create`: name already exists | The repository exists already: `git remote add origin https://github.com/petro-tshakwanda/greenmana.git` then `git push -u origin main` |
| `failed to push some refs` | The online repo has files you don't have (e.g. a README created on the website): `git pull --rebase origin main`, then `git push` |
| A big/private file was committed by mistake | Before pushing: `git rm --cached <file>`, add it to `.gitignore`, `git commit --amend`. After pushing, ask me — it must be removed from history |
| Actions tests fail | Click the failed run → read the red step; send me the log |
| No DOI on Zenodo after 10 min | Check the repository toggle is **On** in Zenodo → GitHub, then delete and re-create the release (`gh release delete v1.0.0 --yes`, then step 9 again) |
| `warning: LF will be replaced by CRLF` | Harmless (handled by `.gitattributes`) |
