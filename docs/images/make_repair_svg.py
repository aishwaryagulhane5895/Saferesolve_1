"""Standalone SVG of the Repair agent (saferesolve/agent/repair_agent.py, tools.py) for the architecture doc.

    python docs/images/make_repair_svg.py   -> docs/images/repair_agent.svg
"""
from pathlib import Path
from xml.sax.saxutils import escape

OUT = Path(__file__).resolve().parent / "repair_agent.svg"
W, H = 680, 430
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
box(210, 40, 140, 56, "Prompt", ["fix menu + diagnosis"], "purple")
box(380, 40, 150, 56, "Qwen2.5-Coder", ["Ollama, local"], "coral")
path("M180 68 L208 68")
path("M350 68 L378 68")

box(210, 140, 140, 124, "Tools (read-only)",
    ["describe_node", "describe_table", "search_fix_knowledge", "search_resolutions", "search_docs"], "gray")
path("M380 88 L365 88 L365 200 L352 200", both=True)
note(280, 282, "at most 6 calls")

box(380, 310, 150, 56, "Plan", ["steps from the menu"], "purple")
path("M500 96 L500 308")
box(210, 310, 140, 56, "Gate dry-run", ["same rules as gate"], "purple")
path("M380 338 L352 338")
note(280, 386, "blocked → one revision")
box(40, 310, 140, 56, "Repair plan", ["→ policy gate (3.10)"], "teal")
path("M210 338 L182 338")

note(40, 418, "Repair calls share a 10k-token budget (over it → escalate); a model error also escalates.", "start")

svg = (f'<svg xmlns="http://www.w3.org/2000/svg" width="{W * 1.0:.0f}" height="{H * 1.0:.0f}" viewBox="0 0 {W} {H}" '
       'font-family="Segoe UI, Helvetica, Arial, sans-serif">\n<title>SafeResolve Repair agent</title>\n'
       '<defs><marker id="a" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" '
       'orient="auto-start-reverse"><path d="M2 1L8 5L2 9" fill="none" stroke="#5F5E5A" stroke-width="1.5" '
       'stroke-linecap="round" stroke-linejoin="round"/></marker></defs>\n'
       f'<rect width="{W}" height="{H}" fill="#FFFFFF"/>\n' + "\n".join(out) + "\n</svg>\n")
OUT.write_text(svg, encoding="utf-8")
import xml.dom.minidom
xml.dom.minidom.parseString(svg)
print("wrote", OUT)
