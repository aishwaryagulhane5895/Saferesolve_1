"""Standalone SVG of the SafeResolve architecture (inline styles, light background) for docs/images/."""
from pathlib import Path
from xml.sax.saxutils import escape

OUT = Path(__file__).resolve().parent / "safe_resolve_architecture.svg"
W, H = 680, 610
C = {  # fill, stroke, title, subtitle
    "gray": ("#F1EFE8", "#5F5E5A", "#2C2C2A", "#5F5E5A"),
    "purple": ("#EEEDFE", "#534AB7", "#3C3489", "#534AB7"),
    "coral": ("#FAECE7", "#993C1D", "#712B13", "#993C1D"),
    "amber": ("#FAEEDA", "#854F0B", "#633806", "#854F0B"),
    "teal": ("#E1F5EE", "#0F6E56", "#085041", "#0F6E56"),
}
out = []


def box(x, y, title, sub, color, w=125, h=56):
    f, s, t1, t2 = C[color]
    cx = x + w / 2
    out.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="8" fill="{f}" stroke="{s}" stroke-width="0.8"/>')
    out.append(f'<text x="{cx}" y="{y + 22}" text-anchor="middle" font-size="14" font-weight="600" fill="{t1}">{escape(title)}</text>')
    out.append(f'<text x="{cx}" y="{y + 40}" text-anchor="middle" font-size="12" fill="{t2}">{escape(sub)}</text>')


def group(y, h, title):
    out.append(f'<rect x="20" y="{y}" width="640" height="{h}" rx="16" fill="none" stroke="#B4B2A9" stroke-width="0.8" stroke-dasharray="5 4"/>')
    out.append(f'<text x="40" y="{y + 24}" font-size="14" font-weight="600" fill="#2C2C2A">{escape(title)}</text>')


def line(d, dashed=False):
    dash = ' stroke-dasharray="4 3"' if dashed else ""
    out.append(f'<path d="{d}" fill="none" stroke="#5F5E5A" stroke-width="1.3"{dash} marker-end="url(#a)"/>')


def note(x, y, text, size=12, color="#5F5E5A"):
    out.append(f'<text x="{x}" y="{y}" font-size="{size}" fill="{color}">{escape(text)}</text>')


X = [40, 195, 350, 505]
group(20, 120, "Host · Snowflake")
box(X[0], 60, "Demo builder", "plants a fault", "gray")
box(X[1], 60, "dbt pipeline", "SR_PROD", "gray")
box(X[2], 60, "Run archive", "sealed, SHA-256", "gray")
box(X[3], 60, "Snapshot, clone", "read-only data", "gray")
line("M165 88 L193 88")
line("M320 88 L348 88")

group(170, 230, "SafeResolve · LangGraph, saved after every step")
box(X[0], 210, "Detect", "verify archive", "purple")
box(X[1], 210, "Context", "evidence, guard", "purple")
box(X[2], 210, "Diagnosis agent", "qwen3:8b", "coral")
box(X[3], 210, "Validate", "rules by code", "purple")
box(X[3], 300, "Investigation", "checks on clone", "purple")
box(X[2], 300, "Repair agent", "qwen2.5-coder:7b", "coral")
box(X[1], 300, "Policy gate", "fix menu rules", "purple")
box(X[0], 300, "Card, runbook", "plan PROPOSED", "purple")
for d in ("M165 238 L193 238", "M320 238 L348 238", "M475 238 L503 238", "M567 266 L567 298",
          "M505 328 L477 328", "M350 328 L322 328", "M195 328 L167 328"):
    line(d)
note(436, 384, "invalid or blocked → escalated card")
line("M412 116 L412 152 L102 152 L102 208")
line("M630 88 L648 88 L648 328 L632 328")

group(430, 120, "Person and memory · memory.db")
box(X[0], 470, "Person", "approve / reject", "amber")
box(X[1], 470, "lessons", "semantic, learned", "teal")
box(X[2], 470, "fix knowledge", "semantic, curated", "teal")
line("M102 356 L102 468")
line("M165 498 L193 498")
line("M257 470 L257 415 L412 415 L412 358", dashed=True)
note(420, 419, "context for similar incidents")

line("M40 585 L70 585")
note(78, 589, "flow, writes")
line("M170 585 L200 585", dashed=True)
note(208, 589, "read as context")
f, s, _, _ = C["coral"]
out.append(f'<rect x="330" y="577" width="14" height="14" rx="3" fill="{f}" stroke="{s}" stroke-width="0.8"/>')
note(350, 589, "local LLM on Ollama (no hosted model)")

svg = (f'<svg xmlns="http://www.w3.org/2000/svg" width="{W * 1.0:.0f}" height="{H * 1.0:.0f}" viewBox="0 0 {W} {H}" '
       f'font-family="Segoe UI, Helvetica, Arial, sans-serif">\n'
       '<title>SafeResolve architecture</title>\n'
       '<defs><marker id="a" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" '
       'orient="auto-start-reverse"><path d="M2 1L8 5L2 9" fill="none" stroke="#5F5E5A" stroke-width="1.5" '
       'stroke-linecap="round" stroke-linejoin="round"/></marker></defs>\n'
       f'<rect width="{W}" height="{H}" fill="#FFFFFF"/>\n' + "\n".join(out) + "\n</svg>\n")
OUT.parent.mkdir(parents=True, exist_ok=True)
OUT.write_text(svg, encoding="utf-8")
import xml.dom.minidom
xml.dom.minidom.parseString(svg)
print("wrote", OUT, len(svg), "bytes")
