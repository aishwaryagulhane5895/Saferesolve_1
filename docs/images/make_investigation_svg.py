"""Standalone SVG of the investigation (saferesolve/agent/investigate.py, sqlguard.py, services_sr1.plan_repair).

    python docs/images/make_investigation_svg.py   -> docs/images/investigation.svg
"""
from pathlib import Path
from xml.sax.saxutils import escape

OUT = Path(__file__).resolve().parent / "investigation.svg"
W, H = 680, 420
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


def arrow(d):
    out.append(f'<path d="{d}" fill="none" stroke="#5F5E5A" stroke-width="1.3" marker-end="url(#a)"/>')


def note(x, y, text, anchor="middle"):
    out.append(f'<text x="{x}" y="{y}" text-anchor="{anchor}" font-size="12" fill="#5F5E5A">{escape(text)}</text>')


# row 1: the short path
box(30, 40, 130, 56, "Diagnosis", ["valid"], "teal")
box(190, 40, 150, 56, "CODE fault and", ["its SQL changed?"], "purple")
box(370, 40, 140, 56, "Confirmed by code", ["no clone, no query"], "teal")
box(530, 40, 125, 56, "Repair agent", ["context"], "teal")
arrow("M160 68 L188 68")
arrow("M340 68 L368 68")
arrow("M510 68 L528 68")
note(354, 60, "yes")
note(276, 126, "no", "start")

# rows 2-3: checks on a clone
box(190, 150, 150, 74, "Clone", ["SR_SBX_*_9", "views rebuilt"], "purple")
box(370, 150, 150, 74, "Qwen2.5-Coder", ["up to 3 causes", "one SELECT each"], "coral")
box(370, 270, 150, 74, "SQL guard", ["SELECT only, allowed", "tables, row cap"], "purple")
box(190, 270, 150, 74, "Run on clone", ["rule checked", "by code"], "purple")
box(530, 270, 125, 92, "Outcome", ["confirmed → plan", "errors only → plan", "refuted → escalate"], "gray")
arrow("M265 96 L265 148")
arrow("M340 187 L368 187")
arrow("M445 224 L445 268")
arrow("M370 307 L342 307")
arrow("M265 344 L265 380 L592 380 L592 364")
arrow("M592 270 L592 98")
note(600, 190, "if planned", "start")

note(30, 410, "The clone is always dropped afterwards · result saved as investigation.json", "start")

svg = (f'<svg xmlns="http://www.w3.org/2000/svg" width="{W * 1.0:.0f}" height="{H * 1.0:.0f}" viewBox="0 0 {W} {H}" '
       'font-family="Segoe UI, Helvetica, Arial, sans-serif">\n<title>SafeResolve investigation</title>\n'
       '<defs><marker id="a" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" '
       'orient="auto-start-reverse"><path d="M2 1L8 5L2 9" fill="none" stroke="#5F5E5A" stroke-width="1.5" '
       'stroke-linecap="round" stroke-linejoin="round"/></marker></defs>\n'
       f'<rect width="{W}" height="{H}" fill="#FFFFFF"/>\n' + "\n".join(out) + "\n</svg>\n")
OUT.write_text(svg, encoding="utf-8")
import xml.dom.minidom
xml.dom.minidom.parseString(svg)
print("wrote", OUT)
