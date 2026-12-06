"""Standalone SVGs for sections 3.12-3.15 of the architecture doc, drawn from the implemented code:

    human_decision.svg   decide.py, memory/writer.py (latest decision wins, card history)
    memory.svg           memory/lessons.py, memory/store.py, memory/semantic.py, agent/reviewer.py memory_text
    guardrails.svg       one guardrail per stage + runtime budgets (guardrails.py, harness.yml)
    models.svg           agent/llm.py run_call, agent/models.py, config/harness.yml, config/sr1.yml

    python docs/images/make_component_svgs.py
"""
from pathlib import Path
from xml.sax.saxutils import escape

HERE = Path(__file__).resolve().parent
C = {"gray": ("#F1EFE8", "#5F5E5A", "#2C2C2A", "#5F5E5A"),
     "purple": ("#EEEDFE", "#534AB7", "#3C3489", "#534AB7"),
     "coral": ("#FAECE7", "#993C1D", "#712B13", "#993C1D"),
     "amber": ("#FAEEDA", "#854F0B", "#633806", "#854F0B"),
     "teal": ("#E1F5EE", "#0F6E56", "#085041", "#0F6E56")}


class Svg:
    def __init__(self, w, h, title):
        self.w, self.h, self.title, self.out = w, h, title, []

    def box(self, x, y, w, h, title, lines, color, step=18, first=40):
        f, s, t1, t2 = C[color]
        cx = x + w / 2
        self.out.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="8" fill="{f}" stroke="{s}" stroke-width="0.8"/>')
        ty = y + 22 if lines else y + h / 2 + 5          # a title alone is centred in its box
        self.out.append(f'<text x="{cx}" y="{ty}" text-anchor="middle" font-size="14" font-weight="600" fill="{t1}">{escape(title)}</text>')
        for k, ln in enumerate(lines):
            self.out.append(f'<text x="{cx}" y="{y + first + step * k}" text-anchor="middle" font-size="12" fill="{t2}">{escape(ln)}</text>')

    def group(self, x, y, w, h, title):
        self.out.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="14" fill="none" stroke="#B4B2A9" stroke-width="0.8" stroke-dasharray="5 4"/>')
        self.out.append(f'<text x="{x + 14}" y="{y + 20}" font-size="13" font-weight="600" fill="#2C2C2A">{escape(title)}</text>')

    def path(self, d, head=True, dashed=False):
        m = ' marker-end="url(#a)"' if head else ""
        dash = ' stroke-dasharray="4 3"' if dashed else ""
        self.out.append(f'<path d="{d}" fill="none" stroke="#5F5E5A" stroke-width="1.3"{dash}{m}/>')

    def note(self, x, y, text, anchor="start"):
        self.out.append(f'<text x="{x}" y="{y}" text-anchor="{anchor}" font-size="12" fill="#5F5E5A">{escape(text)}</text>')

    def save(self, name):
        svg = (f'<svg xmlns="http://www.w3.org/2000/svg" width="{self.w * 1.0:.0f}" height="{self.h * 1.0:.0f}" '
               f'viewBox="0 0 {self.w} {self.h}" font-family="Segoe UI, Helvetica, Arial, sans-serif">\n'
               f'<title>{escape(self.title)}</title>\n'
               '<defs><marker id="a" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" '
               'orient="auto-start-reverse"><path d="M2 1L8 5L2 9" fill="none" stroke="#5F5E5A" stroke-width="1.5" '
               'stroke-linecap="round" stroke-linejoin="round"/></marker></defs>\n'
               f'<rect width="{self.w}" height="{self.h}" fill="#FFFFFF"/>\n' + "\n".join(self.out) + "\n</svg>\n")
        import xml.dom.minidom
        xml.dom.minidom.parseString(svg)
        (HERE / name).write_text(svg, encoding="utf-8")
        print("wrote", HERE / name)


# ---- 3.12 human decision -------------------------------------------------------------------------------------------
s = Svg(680, 350, "SafeResolve human decision")
s.box(30, 110, 130, 56, "Card", ["plan PROPOSED"], "teal")
s.box(185, 110, 140, 56, "Person", ["approve or reject"], "amber")
s.box(350, 92, 150, 92, "Command checks", ["reason ≥ 10 chars", "approver named", "approve: card awaits"], "purple")
s.box(350, 230, 150, 74, "Memory writer", ["latest decision wins", "revokes the opposite"], "purple")
s.box(525, 40, 135, 56, "Card history", ["last 10 + approver"], "teal")
s.box(525, 180, 135, 56, "Approve", ["episode + lesson"], "teal")
s.box(525, 250, 135, 56, "Reject", ["rejected episode"], "gray")
s.path("M160 138 L183 138")
s.path("M325 138 L348 138")
s.path("M425 184 L425 228")
s.path("M500 120 L512 120 L512 68 L523 68")
s.path("M500 262 L512 262 L512 208 L523 208")
s.path("M512 262 L512 278 L523 278")
s.note(30, 336, "python -m saferesolve approve | reject INC-… --reason \"…\" · SafeResolve never applies the fix itself")
s.save("human_decision.svg")

# ---- 3.13 memory ---------------------------------------------------------------------------------------------------
s = Svg(680, 330, "SafeResolve memory")
s.box(30, 135, 130, 56, "Person", ["approve / reject"], "amber")
s.group(190, 30, 190, 265, "memory.db and files")
s.box(205, 60, 160, 56, "lessons", ["semantic, from approvals"], "teal")
s.box(205, 135, 160, 56, "fix_knowledge.yml", ["semantic, curated"], "gray")
s.box(205, 210, 160, 56, "decided cards", ["state/incidents"], "teal")
s.box(490, 40, 160, 56, "Diagnosis agent", ["similar lessons"], "coral")
s.box(490, 120, 160, 56, "Repair agent", ["lessons, fix facts"], "coral")
s.box(490, 210, 160, 56, "Runbook steps", ["follow / avoid"], "purple")
s.path("M160 163 L180 163", head=False)
s.path("M180 88 L180 238", head=False)
s.path("M180 88 L203 88")
s.path("M180 238 L203 238")
s.note(176, 80, "approve only", anchor="end")
s.path("M365 82 L488 68", dashed=True)
s.path("M365 96 L488 144", dashed=True)
s.path("M365 163 L488 152", dashed=True)
s.path("M365 238 L488 238", dashed=True)
s.note(30, 320, "Solid: written on a decision · dashed: read as context, for similar incidents only, never the same one")
s.save("memory.svg")

# ---- 3.14 guardrails -----------------------------------------------------------------------------------------------
s = Svg(680, 340, "SafeResolve guardrails")
row1 = [("Detect", ["SHA-256 every file", "read-only user"]), ("Context", ["leak guard, scrub", "token caps"]),
        ("Agents", ["read-only tools", "≤ 6 calls, JSON only"]), ("Validator", ["evidence, real node", "CODE needs change"])]
row2 = [("Person", ["approves or rejects", "nothing runs alone"]), ("Runbook", ["safe commands only", "no data-changing SQL"]),
        ("Policy gate", ["fix menu, prechecks", "no SQL, no SR_PROD"]), ("Investigation", ["SQL guard: SELECT", "throw-away clone"])]
X = [30, 190, 350, 510]
for (t, ls), x in zip(row1, X):
    s.box(x, 40, 140, 74, t, ls, "purple")
for (t, ls), x in zip(row2, X):
    s.box(x, 150, 140, 74, t, ls, "teal" if t == "Person" else "purple")
for x in (170, 330, 490):
    s.path(f"M{x} 77 L{x + 18} 77")
s.path("M580 114 L580 148")
for x in (510, 350, 190):
    s.path(f"M{x} 187 L{x - 18} 187")
s.box(30, 254, 620, 56, "Runtime budgets and isolation",
      ["10k repair tokens · 12k evidence tokens · 6 tool calls · 2 attempts · ground truth hidden from the run"], "gray")
s.save("guardrails.svg")

# ---- 3.15 models ---------------------------------------------------------------------------------------------------
s = Svg(680, 390, "SafeResolve models")
users = [("Diagnosis agent", 40), ("Investigation", 100), ("Repair agent", 160), ("Reviewer steps", 220)]
for t, y in users:
    s.box(30, y, 150, 44, t, [], "purple")
s.group(270, 30, 390, 240, "Ollama · local GPU · no hosted model")
s.box(290, 62, 170, 56, "qwen3:8b", ["thinking off"], "coral")
s.box(290, 172, 170, 56, "qwen2.5-coder:7b", ["no thinking mode"], "coral")
s.box(480, 62, 165, 166, "Settings",
      ["temperature 0.2", "seed 42", "context 16k tokens", "answer ≤ 1024 tokens", "timeout 120 s"], "gray",
      step=20, first=46)
s.path("M180 62 L288 90")
s.path("M180 122 L288 196")
s.path("M180 182 L288 200")
s.path("M180 242 L288 204")
s.note(30, 300, "Every call (agent/llm.py run_call):")
steps = [("1 Fit", "fits context"), ("2 Invoke", "via LangChain"), ("3 Stop?", "not cut off"),
         ("4 Parse", "one JSON"), ("5 Retry", "once"), ("6 Bill", "usage, budget")]
for k, (t, sub) in enumerate(steps):
    x = 30 + k * 107
    s.box(x, 312, 95, 56, t, [sub], "purple")
    if k:
        s.path(f"M{x - 12} 340 L{x - 2} 340")
s.save("models.svg")
