"""Standalone SVG of the context builder (saferesolve/context/builder.py and its providers) for the architecture doc.

    python docs/images/make_context_svg.py   -> docs/images/context_builder.svg
"""
from pathlib import Path
from xml.sax.saxutils import escape

OUT = Path(__file__).resolve().parent / "context_builder.svg"
W, H = 680, 460
C = {"gray": ("#F1EFE8", "#5F5E5A", "#2C2C2A", "#5F5E5A"),
     "purple": ("#EEEDFE", "#534AB7", "#3C3489", "#534AB7"),
     "teal": ("#E1F5EE", "#0F6E56", "#085041", "#0F6E56")}
out = []


def box(x, y, w, h, title, lines, color):
    f, s, t1, t2 = C[color]
    cx = x + w / 2
    out.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="8" fill="{f}" stroke="{s}" stroke-width="0.8"/>')
    out.append(f'<text x="{cx}" y="{y + 20}" text-anchor="middle" font-size="14" font-weight="600" fill="{t1}">{escape(title)}</text>')
    for k, ln in enumerate(lines):
        out.append(f'<text x="{cx}" y="{y + 38 + 18 * k}" text-anchor="middle" font-size="12" fill="{t2}">{escape(ln)}</text>')


def path(d, head=True):
    m = ' marker-end="url(#a)"' if head else ""
    out.append(f'<path d="{d}" fill="none" stroke="#5F5E5A" stroke-width="1.3"{m}/>')


def note(x, y, text, anchor="start"):
    out.append(f'<text x="{x}" y="{y}" text-anchor="{anchor}" font-size="12" fill="#5F5E5A">{escape(text)}</text>')


# providers (sections per agent, config/context.yml order)
box(30, 50, 200, 130, "Diagnosis agent sections",
    ["incident · evidence", "vitals · code facts", "dbt model · contract", "lineage · memory", "lessons"], "teal")
box(30, 210, 200, 130, "Repair agent sections",
    ["diagnosis · menu · failure", "vitals · code facts", "dbt model · contract", "lineage · schema · memory",
     "investigation · lessons"], "teal")
note(130, 36, "providers", "middle")

# the seven steps
steps = [("1 Collect", "providers for this agent"), ("2 Guard", "drop leaks and secrets"),
         ("3 Dedupe", "same SHA-256 kept once"), ("4 Order", "section priority, relevance"),
         ("5 Budget", "token caps per section, total"), ("6 Validate", "required, fresh, consistent"),
         ("7 Final check", "guard the rendered text")]
for k, (t, s) in enumerate(steps):
    y = 30 + 54 * k
    box(260, y, 200, 44, t, [s], "purple")
    if k:
        path(f"M360 {y - 10} L360 {y - 2}")

path("M230 115 L245 115", head=False)
path("M230 275 L245 275 L245 52 L258 52")

# outcomes
box(490, 300, 150, 44, "Escalate", ["required section missing"], "gray")
path("M460 322 L488 322")
box(490, 354, 150, 44, "Agent context", ["→ model prompt"], "teal")
path("M460 376 L488 376")
note(565, 418, "leak in final text →", "middle")
note(565, 434, "ContextLeak, run stops", "middle")

note(30, 424, "Section caps and order: config/context.yml")
note(30, 442, "Saved per agent: context_diagnosis.json, context_repair_n.json")

svg = (f'<svg xmlns="http://www.w3.org/2000/svg" width="{W * 1.0:.0f}" height="{H * 1.0:.0f}" viewBox="0 0 {W} {H}" '
       'font-family="Segoe UI, Helvetica, Arial, sans-serif">\n<title>SafeResolve context builder</title>\n'
       '<defs><marker id="a" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" '
       'orient="auto-start-reverse"><path d="M2 1L8 5L2 9" fill="none" stroke="#5F5E5A" stroke-width="1.5" '
       'stroke-linecap="round" stroke-linejoin="round"/></marker></defs>\n'
       f'<rect width="{W}" height="{H}" fill="#FFFFFF"/>\n' + "\n".join(out) + "\n</svg>\n")
OUT.write_text(svg, encoding="utf-8")
import xml.dom.minidom
xml.dom.minidom.parseString(svg)
print("wrote", OUT)
