"""Standalone SVG of the policy gate (saferesolve/repair/policy.py + repair/actions/gate.py Sr1Gate).

    python docs/images/make_gate_svg.py   -> docs/images/policy_gate.svg
"""
from pathlib import Path
from xml.sax.saxutils import escape

OUT = Path(__file__).resolve().parent / "policy_gate.svg"
W, H = 680, 350
C = {"gray": ("#F1EFE8", "#5F5E5A", "#2C2C2A", "#5F5E5A"),
     "purple": ("#EEEDFE", "#534AB7", "#3C3489", "#534AB7"),
     "teal": ("#E1F5EE", "#0F6E56", "#085041", "#0F6E56")}
out = []


def box(x, y, w, h, title, lines, color):
    f, s, t1, t2 = C[color]
    cx = x + w / 2
    out.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="8" fill="{f}" stroke="{s}" stroke-width="0.8"/>')
    out.append(f'<text x="{cx}" y="{y + 22}" text-anchor="middle" font-size="14" font-weight="600" fill="{t1}">{escape(title)}</text>')
    for k, ln in enumerate(lines):
        out.append(f'<text x="{cx}" y="{y + 44 + 20 * k}" text-anchor="middle" font-size="12" fill="{t2}">{escape(ln)}</text>')


def arrow(d):
    out.append(f'<path d="{d}" fill="none" stroke="#5F5E5A" stroke-width="1.3" marker-end="url(#a)"/>')


def note(x, y, text, anchor="start"):
    out.append(f'<text x="{x}" y="{y}" text-anchor="{anchor}" font-size="12" fill="#5F5E5A">{escape(text)}</text>')


box(20, 100, 110, 56, "Repair plan", ["from the agent"], "teal")
box(150, 40, 160, 176, "Plan",
    ["1–8 steps", "has a fix step", "ends with a check", "each English step", "mapped to the menu", "not a failed repeat"],
    "purple")
box(330, 40, 170, 176, "Each step",
    ["in menu, enabled", "fits the fault class", "known, typed params", "no SQL, no SR_PROD",
     "column / model is real", "catalogue post-check"], "purple")
box(520, 40, 140, 176, "Action modules",
    ["T4: a person only", "at most 1 data", "change (T3)", "precheck, read-only", "on the snapshot"], "purple")
arrow("M130 128 L148 128")
arrow("M310 128 L328 128")
arrow("M500 128 L518 128")

box(330, 252, 170, 56, "Allowed", ["→ card, plan PROPOSED"], "teal")
box(520, 252, 140, 56, "Blocked", ["→ escalate, reasons"], "gray")
arrow("M560 216 L560 234 L415 234 L415 250")
arrow("M620 216 L620 250")
note(400, 247, "all pass", "end")
note(628, 238, "any fails")

note(20, 334, "Pure code · the Repair agent dry-runs the same gate first · the decision is tied to the plan's repair_hash")

svg = (f'<svg xmlns="http://www.w3.org/2000/svg" width="{W * 1.0:.0f}" height="{H * 1.0:.0f}" viewBox="0 0 {W} {H}" '
       'font-family="Segoe UI, Helvetica, Arial, sans-serif">\n<title>SafeResolve policy gate</title>\n'
       '<defs><marker id="a" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" '
       'orient="auto-start-reverse"><path d="M2 1L8 5L2 9" fill="none" stroke="#5F5E5A" stroke-width="1.5" '
       'stroke-linecap="round" stroke-linejoin="round"/></marker></defs>\n'
       f'<rect width="{W}" height="{H}" fill="#FFFFFF"/>\n' + "\n".join(out) + "\n</svg>\n")
OUT.write_text(svg, encoding="utf-8")
import xml.dom.minidom
xml.dom.minidom.parseString(svg)
print("wrote", OUT)
