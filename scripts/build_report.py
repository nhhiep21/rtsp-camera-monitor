#!/usr/bin/env python3
"""Build docs/REPORT.pdf (A4) from docs/REPORT.md: Markdown -> HTML -> PDF in headless Chrome.

Needs `pip install markdown` and Google Chrome or Chromium.

    python3 scripts/build_report.py
"""

import os
import shutil
import subprocess
import tempfile
from pathlib import Path

import markdown

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "docs"

CSS = """
@page { size: A4; margin: 11mm 13mm; }
body { font-family: "Noto Sans", "DejaVu Sans", sans-serif; font-size: 8.6pt; line-height: 1.32;
       color: #0b0b0b; margin: 0; }
h1 { font-size: 14pt; margin: 0 0 1pt; }
h2 { font-size: 10pt; margin: 7pt 0 3pt; padding-bottom: 1pt; border-bottom: 0.6pt solid #c3c2b7; }
p { margin: 0 0 3pt; }
ul { margin: 0 0 3pt; padding-left: 13pt; }
li { margin: 0 0 1pt; }
a { color: #0b0b0b; }
.byline { color: #52514e; margin-bottom: 5pt; }
.appendix { color: #52514e; margin-top: 5pt; font-size: 8pt; }
img { display: block; width: 100%; margin: 3pt 0 4pt; }
table { border-collapse: collapse; width: 100%; font-size: 7.5pt; margin: 2pt 0 4pt; }
th, td { padding: 1.4pt 3.5pt; border-bottom: 0.5pt solid #e1e0d9; text-align: left;
         vertical-align: top; }
th { color: #52514e; font-weight: 600; border-bottom-color: #c3c2b7; }
code { font-family: "DejaVu Sans Mono", monospace; font-size: 7.6pt; }
"""


def main() -> None:
    body = markdown.markdown((DOCS / "REPORT.md").read_text(), extensions=["tables"])
    html = (
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        f'<base href="{DOCS.as_uri()}/"><title>RTSP Camera Monitor: B1 report</title>'
        f"<style>{CSS}</style></head><body>{body}</body></html>"
    )
    browsers = ["google-chrome", "chromium", "chromium-browser"]
    chrome = next(filter(None, map(shutil.which, browsers)), None)
    if chrome is None:
        raise SystemExit("Google Chrome or Chromium is needed to print the PDF")
    output = DOCS / "REPORT.pdf"
    # Chrome creates a UNIX socket in $TMPDIR; a long TMPDIR makes its path too long (SIGABRT).
    env = {name: value for name, value in os.environ.items() if name != "TMPDIR"}
    with tempfile.TemporaryDirectory() as tmp:
        page = Path(tmp) / "report.html"
        page.write_text(html)
        subprocess.run(
            [chrome, "--headless=new", "--disable-gpu", "--no-first-run", "--no-pdf-header-footer",
             f"--user-data-dir={tmp}/profile", f"--print-to-pdf={output}", page.as_uri()],
            check=True, capture_output=True, env=env,
        )
    print(f"wrote {output}")


if __name__ == "__main__":
    main()
