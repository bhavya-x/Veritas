"""Build docs/research.pdf from its Markdown source using Pandoc and local Chromium."""

from html import escape
from pathlib import Path
import subprocess

from playwright.sync_api import sync_playwright


ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "docs" / "research.md"
OUTPUT = SOURCE.with_suffix(".pdf")
STYLE = """
@page {
  size: A4; margin: 18mm 19mm 17mm;
  @top-left { content: 'VERITAS  /  ENGINEERING RESEARCH'; }
  @bottom-right { content: counter(page) '  /  ' counter(pages); }
  font: 8pt sans-serif; color: #425352;
}
body { margin: 0; font: 10.75pt/1.32 Georgia, 'Times New Roman', serif; color: #1c2726; }
h1, h2, th { font-family: 'Helvetica Neue', Arial, sans-serif; }
h1 { margin: 0 0 8pt; font-size: 25pt; line-height: 1.08; }
h2 { margin: 15pt 0 5pt; font-size: 15pt; line-height: 1.16; break-after: avoid; }
h2[id*='study-a-'], h2[id*='study-b-'], h2[id*='interpretation-and-limitations'] {
  break-before: page; margin-top: 0;
}
p { margin: 0 0 7pt; widows: 3; orphans: 3; }
a { color: #234f54; text-decoration-thickness: .5pt; text-underline-offset: 1.5pt; }
table { width: 100%; margin: 9pt 0; border-collapse: collapse; break-inside: avoid; }
td, th { padding: 4pt 5pt; border-bottom: .5pt solid #bcc6c3; font-size: 10pt; }
th { text-align: left; border-top: 1pt solid #374a48; }
code { font: 9pt ui-monospace, Menlo, Consolas, monospace; }
pre { padding: 8pt; border-left: 2pt solid #647e78; background: #f1f4f2; white-space: pre-wrap; }
"""


def main() -> None:
    markdown = SOURCE.read_text(encoding="utf-8")
    title = escape(markdown.splitlines()[0].removeprefix("# "))
    body = subprocess.run(
        ["pandoc", "--from=gfm-raw_html", "--to=html5", "--wrap=none"],
        input=markdown, capture_output=True, text=True, encoding="utf-8", check=True,
    ).stdout
    html = (f'<!doctype html><html lang="en"><meta charset="utf-8"><title>{title}</title>'
            f'<style>{STYLE}</style><body>{body}</body></html>')
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page(offline=True, java_script_enabled=False)
        page.set_content(html)
        page.pdf(path=OUTPUT, prefer_css_page_size=True, print_background=True,
                 tagged=True, outline=True)
        browser.close()
    print(OUTPUT)


if __name__ == "__main__":
    main()
