"""Build the offline CV manual. Development dependency: pip install markdown."""

from pathlib import Path
import sys

import markdown

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT))
from utils.cv_mark_utils import CVMarkUtils

HERE = Path(__file__).resolve().parent


def marker_svg(x, y, marker_id):
    matrix = CVMarkUtils.marker_matrix(marker_id, "aruco4x4_50")
    rects = [f'<rect x="{x+c*12}" y="{y+r*12}" width="12" height="12"/>'
             for r, row in enumerate(matrix) for c, dark in enumerate(row) if dark]
    return '<g fill="#17212b">' + ''.join(rects) + '</g>'


svg = '''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 760 380" role="img" aria-label="NanoMark CV mark: upper-right column code and lower-left row code">
<rect width="760" height="380" rx="14" fill="#f3f6fa"/>
<g stroke="#99a9bd" stroke-dasharray="5 5"><path d="M60 190H430 M240 32V350"/></g>
<path d="M120 184H360V196H120Z M234 70H246V310H234Z" fill="#df9144"/>
<circle cx="240" cy="190" r="4" fill="#17212b"/>
<g font-family="Arial,Microsoft YaHei,sans-serif" font-size="18" fill="#17212b">
<text x="170" y="130">i + base</text><text x="294" y="260">j + base</text>
<text x="258" y="180">P</text><text x="405" y="180">+X</text><text x="250" y="40">+Y</text>
<text x="464" y="88">Column ArUco: ID = i</text><text x="464" y="122">centre P + (Q+S/2, Q+S/2)</text>
<text x="464" y="248">Row ArUco: ID = j</text><text x="464" y="282">centre P − (Q+S/2, Q+S/2)</text>
<text x="60" y="365">GDS axes · dark modules = geometry · schematic</text>
</g><g stroke="#63758a" fill="none"><path d="M375 110H450 M150 270H110V320H450"/></g>
''' + marker_svg(285, 73, 1) + marker_svg(123, 235, 2) + '</svg>'
(HERE / "cv_mark_structure.svg").write_text(svg, encoding="utf-8")
body = markdown.markdown((HERE / "cv_mark_recognition.md").read_text(encoding="utf-8"), extensions=["tables", "fenced_code"])
html = '''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>NanoMark CV Mark 识别手册</title>
<style>body{font:16px/1.8 system-ui,"Microsoft YaHei",sans-serif;color:#243347;background:#f0f4f8;margin:0}main{max-width:1060px;margin:32px auto;padding:40px;background:white;border-radius:14px}h1{font-size:30px}h2{margin-top:2.2em;border-top:1px solid #dae2ec;padding-top:1em}h3{margin-top:1.5em}a{color:#2169a4}img{width:100%;max-width:960px}table{width:100%;border-collapse:collapse;font-size:14px}th,td{border:1px solid #d7e0ea;text-align:left;padding:10px}th{background:#edf3fa}pre{overflow:auto;background:#152234;color:#e5eef8;padding:18px;border-radius:9px;line-height:1.6}code{font-family:Consolas,monospace;font-size:.9em}p code,li code,td code{background:#edf2f8;padding:2px 4px}li{margin:.4em 0}@media(max-width:700px){main{margin:0;padding:18px}table{display:block;overflow:auto}}@media print{body{background:white}main{margin:0;padding:0}pre{white-space:pre-wrap}h2{break-after:avoid}}</style><main>''' + body + '</main></html>'
(HERE / "cv_mark_recognition.html").write_text(html, encoding="utf-8")
print("Built offline CV recognition manual and SVG diagram")
