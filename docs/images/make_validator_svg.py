"""Standalone SVG of the diagnosis validator (saferesolve/agent/validate.py, services.validate_diagnosis).

    python docs/images/make_validator_svg.py   -> docs/images/diagnosis_validator.svg
"""
from pathlib import Path
from xml.sax.saxutils import escape

OUT = Path(__file__).resolve().parent / "diagnosis_validator.svg"
W, H = 680, 270
C = {"gray": ("#F1EFE8", "#5F5E5A", "#2C2C2A", "#5F5E5A"),
     "purple": ("#EEEDFE", "#534AB7", "#3C3489", "#534AB7"),
     "teal": ("#E1F5EE", "#0F6E56", "#085041", "#0F6E56")}
out = []


def box(x, y, w, h, title, lines, color, step=18, first=40):
    f, s, t1, t2 = C[color]
    cx = x + w / 2
    out.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="8" fill="{f}" stroke="{s}" stroke-width="0.8"/>')
    out.append(f'<text x="{cx}" y="{y + 22}" text-anchor="middle" font-size="14" font-weight="600" fill="{t1}">{escape(title)}</text>')
    for k, ln in enumerate(lines):
        out.append(f'<text x="{cx}" y="{y + first + step * k}" text-anchor="middle" font-size="12" fill="{t2}">{escape(ln)}</text>')


def arrow(d):
    out.append(f'<path d="{d}" fill="none" stroke="#5F5E5A" stroke-width="1.3" marker-end="url(#a)"/>')


def note(x, y, text, anchor="start"):
    out.append(f'<text x="{x}" y="{y}" text-anchor="{anchor}" font-size="12" fill="#5F5E5A">{escape(text)}</text>')


box(30, 102, 120, 56, "Diagnosis", ["from the agent"], "teal")
box(175, 102, 130, 56, "Resolve root", ["short name → node"], "purple")
box(320, 40, 200, 180, "Checks (all must pass)",
    ["known, specific class", "one-sentence cause", "evidence cited, all exist", "root is a node of this run",
     "CODE: some model's SQL changed", "CODE: root is a changed model", "enough samples agree"],
    "purple", step=20, first=46)
box(545, 58, 110, 56, "Valid", ["→ plan_repair"], "teal")
box(545, 146, 110, 56, "Invalid", ["→ escalate"], "gray")
arrow("M150 130 L173 130")
arrow("M305 130 L318 130")
arrow("M520 86 L543 86")
arrow("M520 174 L543 174")
note(545, 222, "reason on the card")
note(30, 254, "Pure code, no model · result saved as diagnosis.json")

svg = (f'<svg xmlns="http://www.w3.org/2000/svg" width="{W * 1.0:.0f}" height="{H * 1.0:.0f}" viewBox="0 0 {W} {H}" '
       'font-family="Segoe UI, Helvetica, Arial, sans-serif">\n<title>SafeResolve diagnosis validator</title>\n'
       '<defs><marker id="a" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" '
       'orient="auto-start-reverse"><path d="M2 1L8 5L2 9" fill="none" stroke="#5F5E5A" stroke-width="1.5" '
       'stroke-linecap="round" stroke-linejoin="round"/></marker></defs>\n'
       f'<rect width="{W}" height="{H}" fill="#FFFFFF"/>\n' + "\n".join(out) + "\n</svg>\n")
OUT.write_text(svg, encoding="utf-8")
import xml.dom.minidom
xml.dom.minidom.parseString(svg)
print("wrote", OUT)
