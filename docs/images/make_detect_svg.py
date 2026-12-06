"""Standalone SVG of the Detect step (as implemented in saferesolve/detect/ and services.py) for the architecture doc.

    python docs/images/make_detect_svg.py   -> docs/images/detect.svg
"""
from pathlib import Path
from xml.sax.saxutils import escape

OUT = Path(__file__).resolve().parent / "detect.svg"
W, H = 680, 420
C = {"gray": ("#F1EFE8", "#5F5E5A", "#2C2C2A", "#5F5E5A"),
     "purple": ("#EEEDFE", "#534AB7", "#3C3489", "#534AB7"),
     "teal": ("#E1F5EE", "#0F6E56", "#085041", "#0F6E56")}
out = []


def box(x, y, title, sub, color, w=130, h=56):
    f, s, t1, t2 = C[color]
    cx = x + w / 2
    out.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="8" fill="{f}" stroke="{s}" stroke-width="0.8"/>')
    out.append(f'<text x="{cx}" y="{y + 22}" text-anchor="middle" font-size="14" font-weight="600" fill="{t1}">{escape(title)}</text>')
    out.append(f'<text x="{cx}" y="{y + 40}" text-anchor="middle" font-size="12" fill="{t2}">{escape(sub)}</text>')


def arrow(d):
    out.append(f'<path d="{d}" fill="none" stroke="#5F5E5A" stroke-width="1.3" marker-end="url(#a)"/>')


def note(cx, y, text):
    out.append(f'<text x="{cx}" y="{y}" text-anchor="middle" font-size="12" fill="#5F5E5A">{escape(text)}</text>')


X = [40, 195, 350, 505]
box(X[0], 20, "Run archive", "Snowflake", "gray")
arrow("M105 76 L105 108")

box(X[0], 110, "1 Fetch", "read-only, temp", "purple")
box(X[1], 110, "2 Verify", "SHA-256 every file", "purple")
box(X[2], 110, "3 Root node", "from run_results", "purple")
box(X[3], 110, "4 Vitals", "vs baseline (z)", "purple")
for d in ("M170 138 L193 138", "M325 138 L348 138", "M480 138 L503 138"):
    arrow(d)
note(105, 184, "copy → state/archives")
note(260, 184, "fail → UNKNOWN, escalate")

box(X[3], 230, "5 Health", "incident opened", "purple")
box(X[2], 230, "6 Evidence", "E1..En, masked", "purple")
box(X[1], 230, "7 Code check", "vs reviewed SQL", "purple")
box(X[0], 230, "8 Data profile", "ANOMALY, snapshot", "purple")
arrow("M570 166 L570 228")
for d in ("M505 258 L482 258", "M350 258 L327 258", "M195 258 L172 258"):
    arrow(d)
note(570, 304, "HEALTHY → close")

box(X[0], 340, "Incident + evidence", "→ build_context → Diagnosis agent", "teal", w=285)
arrow("M105 286 L105 338")

svg = (f'<svg xmlns="http://www.w3.org/2000/svg" width="{W * 1.0:.0f}" height="{H * 1.0:.0f}" viewBox="0 0 {W} {H}" '
       'font-family="Segoe UI, Helvetica, Arial, sans-serif">\n<title>SafeResolve Detect</title>\n'
       '<defs><marker id="a" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" '
       'orient="auto-start-reverse"><path d="M2 1L8 5L2 9" fill="none" stroke="#5F5E5A" stroke-width="1.5" '
       'stroke-linecap="round" stroke-linejoin="round"/></marker></defs>\n'
       f'<rect width="{W}" height="{H}" fill="#FFFFFF"/>\n' + "\n".join(out) + "\n</svg>\n")
OUT.write_text(svg, encoding="utf-8")
import xml.dom.minidom
xml.dom.minidom.parseString(svg)
print("wrote", OUT)
