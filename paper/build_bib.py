"""Insert references_src.tex into manuscript.tex ordered by first citation (MDPI rule)."""
import re
from pathlib import Path

here = Path(__file__).parent
tex = (here / "manuscript.tex").read_text(encoding="utf-8")
src = (here / "references_src.tex").read_text(encoding="utf-8")
items = {m.group(1): m.group(0).strip() for m in
         re.finditer(r"\\bibitem\{([^}]+)\}.*?(?=\n\s*\n|\Z)", src, re.S)}
body = tex.split("\\begin{thebibliography}")[0] if "\\begin{thebibliography}" in tex else tex
order = []
for m in re.finditer(r"\\cite[pt]?\{([^}]+)\}", body):
    for k in m.group(1).split(","):
        k = k.strip()
        if k not in order:
            order.append(k)
missing = [k for k in order if k not in items]
if missing:
    raise SystemExit(f"missing bib entries: {missing}")
unused = [k for k in items if k not in order]
bib = "\\begin{thebibliography}{999}\n\n" + "\n\n".join(items[k] for k in order) + "\n\n\\end{thebibliography}"
if "%BIBLIOGRAPHY%" in tex:
    tex = tex.replace("%BIBLIOGRAPHY%", bib)
else:
    tex = re.sub(r"\\begin\{thebibliography\}.*?\\end\{thebibliography\}", lambda _: bib, tex, flags=re.S)
(here / "manuscript.tex").write_text(tex, encoding="utf-8")
print(f"{len(order)} references inserted; unused entries: {unused}")
