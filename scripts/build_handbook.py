"""Build docs/Veritas-Technical-Handbook.pdf from the Markdown chapters, with diagrams and screenshots.

Needs pandoc on PATH and Playwright's Chromium. Mermaid is fetched once with npm into var/npm:
    (mkdir -p var/npm && cd var/npm && npm pack mermaid@11 && tar xzf mermaid-*.tgz)
    .venv/bin/python scripts/build_handbook.py
"""
import re
import subprocess
from datetime import date
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
DOCS = ROOT / "docs"
MERMAID = ROOT / "var/npm/package/dist/mermaid.min.js"
CHAPTERS = ["README.md"] + sorted(p.name for p in DOCS.glob("[0-9][0-9]-*.md")) + ["INSTALL.md"]

CSS = """
@page { size: A4; margin: 16mm 15mm 16mm; }
body { font: 10pt/1.45 Georgia, 'Source Serif 4', serif; color: #1c1b19; }
h1, h2, h3, th, .cover p { font-family: 'Helvetica Neue', Arial, sans-serif; }
h1 { font-size: 21pt; margin: 0 0 8pt; padding-top: 0; break-before: page; color: #1d5646; }
h1.first { break-before: avoid; }
h2 { font-size: 13.5pt; margin: 16pt 0 6pt; border-top: .5pt solid #c3bba9; padding-top: 6pt; break-after: avoid; }
h3 { font-size: 11pt; margin: 12pt 0 4pt; break-after: avoid; }
p, li { orphans: 3; widows: 3; }
a { color: #1d5646; text-decoration: none; }
code { font: 8.4pt Menlo, Consolas, monospace; background: #f1ede4; padding: 0 2pt; border-radius: 2pt; }
pre { background: #f6f3ec; border-left: 2pt solid #1d5646; padding: 6pt 8pt; white-space: pre-wrap; font-size: 8pt; break-inside: avoid; }
pre code { background: none; padding: 0; }
table { border-collapse: collapse; width: 100%; margin: 6pt 0 10pt; font-size: 8.6pt; break-inside: auto; }
th, td { border-bottom: .5pt solid #d8d2c4; padding: 3pt 4pt; vertical-align: top; text-align: left; }
th { background: #efebe1; font-weight: 600; }
tr { break-inside: avoid; }
img { max-width: 100%; max-height: 190mm; border: .5pt solid #d8d2c4; border-radius: 3pt; }
td img { max-height: 120mm; }
.mermaid { text-align: center; margin: 8pt 0 12pt; break-inside: avoid; background: none; border: 0; padding: 0; white-space: normal; }
.mermaid svg { max-width: 92%; height: auto; max-height: 150mm; }
.cover { height: 250mm; display: flex; flex-direction: column; justify-content: center; }
.cover .t { font: 600 34pt/1.05 Georgia, serif; color: #1d5646; margin: 0 0 10pt; }
.cover .s { font-size: 14pt; color: #3d3a35; margin: 0 0 30pt; }
.cover .m { font-size: 10pt; color: #635f57; }
nav.toc ol { font-size: 11pt; line-height: 1.8; }
"""


def chapter_html(name: str) -> str:
    md = (DOCS / name).read_text()
    # Links between chapters become links inside the single document
    md = re.sub(r"\]\((\d\d-[\w-]+|INSTALL|README)\.md(#[\w-]+)?\)", lambda m: f"](#ch-{m.group(1).lower()})", md)
    md = re.sub(r"\]\(\.\./STATUS\.md\)", "](https://github.com/bhavya-x/Veritas/blob/club/shared-memory/STATUS.md)", md)
    md = md.replace("](images/", f"]({DOCS.as_uri()}/images/")
    html = subprocess.run(["pandoc", "--from=gfm", "--to=html5", "--wrap=none"], input=md, capture_output=True, text=True, check=True).stdout
    html = html.replace('<pre class="mermaid">', '<pre class="mmd">')   # keep mermaid from auto-rendering on load
    anchor = "ch-" + name.removesuffix(".md").lower()
    return f'<section id="{anchor}">{html}</section>'


def main():
    body = [f"""<div class="cover"><p class="t">Veritas</p><p class="s">Technical handbook — the shared memory of a college club</p>
      <p class="m">Architecture, data model, ingestion, access control, answers, integrations, model layer, HTTP reference,
      operations, testing and extension.<br><br>Branch <code>club/shared-memory</code> · {date.today():%d %B %Y}</p></div>"""]
    for i, ch in enumerate(CHAPTERS):
        h = chapter_html(ch)
        if i == 0:
            h = h.replace("<h1", '<h1 class="first"', 1)
        body.append(h)
    page = f"""<!doctype html><html><head><meta charset="utf-8"><style>{CSS}</style>
      <script>{MERMAID.read_text()}</script><script>mermaid.initialize({{startOnLoad: false}});</script></head><body>{''.join(body)}</body></html>"""
    out = ROOT / "var/handbook.html"
    out.write_text(page)
    with sync_playwright() as p:
        b = p.chromium.launch()
        pg = b.new_page()
        pg.goto(out.as_uri())
        pg.evaluate("""async () => {
          for (const pre of document.querySelectorAll('pre.mmd')) {
            const d = document.createElement('div'); d.className = 'mermaid'; d.textContent = pre.textContent; pre.replaceWith(d);
          }
          mermaid.initialize({ startOnLoad: false, theme: 'neutral', flowchart: { htmlLabels: true }, fontFamily: 'Helvetica Neue, Arial' });
          const bad = [];
          let i = 0;
          for (const d of document.querySelectorAll('.mermaid')) {
            try { const { svg } = await mermaid.render('m' + (i++), d.textContent); d.innerHTML = svg; }
            catch (e) { bad.push(d.textContent.slice(0, 60) + ' :: ' + String(e.message || e).slice(0, 200)); }
          }
          window.__bad = bad;
        }""")
        for e in pg.evaluate("window.__bad"):
            print("DIAGRAM ERROR:", e)
        pg.wait_for_timeout(500)
        errors = len(pg.evaluate("window.__bad"))
        pg.pdf(path=str(DOCS / "Veritas-Technical-Handbook.pdf"), format="A4", print_background=True,
               display_header_footer=True, header_template="<span></span>",
               footer_template="<div style='font:8px Arial;width:100%;text-align:center;color:#777'>Veritas technical handbook · <span class='pageNumber'></span> / <span class='totalPages'></span></div>",
               margin={"top": "14mm", "bottom": "16mm", "left": "14mm", "right": "14mm"})
        n = pg.evaluate("document.querySelectorAll('.mermaid svg').length")
        b.close()
    print(f"diagrams rendered: {n}, diagram errors: {errors}")


if __name__ == "__main__":
    main()
