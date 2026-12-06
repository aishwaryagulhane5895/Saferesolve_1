"""Standalone SVG of the card, reviewer steps and runbook (card.py, agent/reviewer.py, services_sr1.build_card).

    python docs/images/make_card_svg.py   -> docs/images/card_runbook.svg
"""
from pathlib import Path
from xml.sax.saxutils import escape

OUT = Path(__file__).resolve().parent / "card_runbook.svg"
W, H = 680, 330
C = {"gray": ("#F1EFE8", "#5F5E5A", "#2C2C2A", "#5F5E5A"),
     "purple": ("#EEEDFE", "#534AB7", "#3C3489", "#534AB7"),
     "coral": ("#FAECE7", "#993C1D", "#712B13", "#993C1D"),
     "amber": ("#FAEEDA", "#854F0B", "#633806", "#854F0B"),
     "teal": ("#E1F5EE", "#0F6E56", "#085041", "#0F6E56")}
out = []


def box(x, y, w, h, title, lines, color):
    f, s, t1, t2 = C[color]
    cx = x + w / 2
    out.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="8" fill="{f}" stroke="{s}" stroke-width="0.8"/>')
    out.append(f'<text x="{cx}" y="{y + 22}" text-anchor="middle" font-size="14" font-weight="600" fill="{t1}">{escape(title)}</text>')
    for k, ln in enumerate(lines):
        out.append(f'<text x="{cx}" y="{y + 40 + 18 * k}" text-anchor="middle" font-size="12" fill="{t2}">{escape(ln)}</text>')


def path(d, head=True):
    m = ' marker-end="url(#a)"' if head else ""
    out.append(f'<path d="{d}" fill="none" stroke="#5F5E5A" stroke-width="1.3"{m}/>')


def note(x, y, text, anchor="middle"):
    out.append(f'<text x="{x}" y="{y}" text-anchor="{anchor}" font-size="12" fill="#5F5E5A">{escape(text)}</text>')


box(30, 40, 140, 56, "Run state", ["diagnosis, plan, gate"], "teal")
box(30, 110, 140, 56, "Exact facts", ["error, line diff, cmds"], "purple")
box(30, 180, 140, 56, "Past decisions", ["similar cards"], "teal")
for y in (68, 138, 208):
    path(f"M170 {y} L182 {y}", head=False)
path("M182 68 L182 208", head=False)
path("M182 138 L193 138")

box(195, 110, 140, 56, "Qwen2.5-Coder", ["2–8 steps, JSON"], "coral")
note(265, 186, "fails → fixed template")
path("M335 138 L358 138")

box(360, 92, 160, 92, "Code cleans",
    ["safe commands only", "no data-changing SQL", "leak guard, fill gaps"], "purple")
path("M520 138 L543 138")

box(545, 92, 120, 92, "Outputs", ["card.json / .md", "runbook.md", "reviewer_steps"], "teal")
box(545, 230, 120, 56, "Person", ["approve / reject"], "amber")
path("M605 184 L605 228")

note(30, 316, "Nothing here runs anything · the card itself is built by code (card.py) from the run state", "start")

svg = (f'<svg xmlns="http://www.w3.org/2000/svg" width="{W * 1.0:.0f}" height="{H * 1.0:.0f}" viewBox="0 0 {W} {H}" '
       'font-family="Segoe UI, Helvetica, Arial, sans-serif">\n<title>SafeResolve card and runbook</title>\n'
       '<defs><marker id="a" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" '
       'orient="auto-start-reverse"><path d="M2 1L8 5L2 9" fill="none" stroke="#5F5E5A" stroke-width="1.5" '
       'stroke-linecap="round" stroke-linejoin="round"/></marker></defs>\n'
       f'<rect width="{W}" height="{H}" fill="#FFFFFF"/>\n' + "\n".join(out) + "\n</svg>\n")
OUT.write_text(svg, encoding="utf-8")
import xml.dom.minidom
xml.dom.minidom.parseString(svg)
print("wrote", OUT)
