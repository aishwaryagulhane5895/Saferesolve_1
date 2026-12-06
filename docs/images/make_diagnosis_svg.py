"""Standalone SVG of the Diagnosis agent (saferesolve/agent/diagnosis_agent.py, tools.py) for the architecture doc.

    python docs/images/make_diagnosis_svg.py   -> docs/images/diagnosis_agent.svg
"""
from pathlib import Path
from xml.sax.saxutils import escape

OUT = Path(__file__).resolve().parent / "diagnosis_agent.svg"
W, H = 680, 400
C = {"gray": ("#F1EFE8", "#5F5E5A", "#2C2C2A", "#5F5E5A"),
     "purple": ("#EEEDFE", "#534AB7", "#3C3489", "#534AB7"),
     "coral": ("#FAECE7", "#993C1D", "#712B13", "#993C1D"),
     "teal": ("#E1F5EE", "#0F6E56", "#085041", "#0F6E56")}
out = []


def box(x, y, w, h, title, lines, color):
    f, s, t1, t2 = C[color]
    cx = x + w / 2
    out.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="8" fill="{f}" stroke="{s}" stroke-width="0.8"/>')
    out.append(f'<text x="{cx}" y="{y + 22}" text-anchor="middle" font-size="14" font-weight="600" fill="{t1}">{escape(title)}</text>')
    for k, ln in enumerate(lines):
        out.append(f'<text x="{cx}" y="{y + 40 + 18 * k}" text-anchor="middle" font-size="12" fill="{t2}">{escape(ln)}</text>')


def path(d, both=False):
    s = ' marker-start="url(#a)"' if both else ""
    out.append(f'<path d="{d}" fill="none" stroke="#5F5E5A" stroke-width="1.3"{s} marker-end="url(#a)"/>')


def note(x, y, text, anchor="middle"):
    out.append(f'<text x="{x}" y="{y}" text-anchor="{anchor}" font-size="12" fill="#5F5E5A">{escape(text)}</text>')


box(40, 40, 140, 56, "Context", ["from the builder"], "teal")
box(210, 40, 140, 56, "Prompt", ["rules + task"], "purple")
box(380, 40, 150, 56, "Qwen3 8B", ["Ollama, local"], "coral")
path("M180 68 L208 68")
path("M350 68 L378 68")

box(210, 140, 140, 104, "Tools (read-only)",
    ["list / read_evidence", "known_pattern", "search_incidents", "search_docs"], "gray")
path("M380 88 L365 88 L365 190 L352 190", both=True)
note(280, 262, "at most 6 calls")

box(380, 290, 150, 56, "Final answer", ["class, root, cause, cites"], "purple")
path("M500 96 L500 288")

box(210, 290, 140, 56, "Code check", ["facts, citations"], "purple")
path("M380 318 L352 318")
note(280, 366, "inconsistent → sent back once")

box(40, 290, 140, 56, "Diagnosis", ["→ validator (3.7)"], "teal")
path("M210 318 L182 318")

note(40, 392, "Missing required context or a model error → the incident escalates.", "start")

svg = (f'<svg xmlns="http://www.w3.org/2000/svg" width="{W * 1.0:.0f}" height="{H * 1.0:.0f}" viewBox="0 0 {W} {H}" '
       'font-family="Segoe UI, Helvetica, Arial, sans-serif">\n<title>SafeResolve Diagnosis agent</title>\n'
       '<defs><marker id="a" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" '
       'orient="auto-start-reverse"><path d="M2 1L8 5L2 9" fill="none" stroke="#5F5E5A" stroke-width="1.5" '
       'stroke-linecap="round" stroke-linejoin="round"/></marker></defs>\n'
       f'<rect width="{W}" height="{H}" fill="#FFFFFF"/>\n' + "\n".join(out) + "\n</svg>\n")
OUT.write_text(svg, encoding="utf-8")
import xml.dom.minidom
xml.dom.minidom.parseString(svg)
print("wrote", OUT)
