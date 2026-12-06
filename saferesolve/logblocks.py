"""Readable summary blocks for the run log (state/logs/<time>__<incident>.log).

The run log is chronological; these blocks show in one place what each step decided:

    REPAIR AGENT      after the policy gate, per attempt: model and usage, diagnosis, context, investigation, the
                      agent's drafts and why the gate blocked them, the final plan, the gate and the outcome
    REVIEWER STEPS    after the card: the steps a person follows

Each block is one log record, so the timestamp appears once. DraftCapture holds the Repair agent's draft lines
(repair_agent._log_plan) for the REPAIR AGENT block instead of scattering them through the log.
"""
import json
import logging

W = 96
REPAIR_AGENTS = ("repair", "repair_revise", "repair_tailor")


def _rule(title: str = "", right: str = "") -> str:
    if not title:
        return "=" * W
    head = f"==== {title} "
    tail = f" {right} ====" if right else ""
    return head + "=" * max(4, W - len(head) - len(tail)) + tail


LABEL = 16


def _wrap(text: str, width: int = W - LABEL - 4) -> list:
    words, lines, cur = str(text or "-").split(), [], ""
    for w in words:
        if cur and len(cur) + 1 + len(w) > width:
            lines.append(cur)
            cur = w
        else:
            cur = f"{cur} {w}".strip()
    return lines + [cur] if cur else lines or ["-"]


def _field(label: str, value) -> list:
    """'label         value' with continuation lines indented under the value."""
    parts = _wrap(value) if not isinstance(value, list) else [str(v) for v in value] or ["-"]
    return [f"  {label:<{LABEL}}{parts[0]}"] + [f"  {'':<{LABEL}}{p}" for p in parts[1:]]


def _usage(usage, agents) -> str:
    calls = [c for c in (getattr(usage, "calls", None) or []) if c.get("agent") in agents]
    if not calls:
        return "no model call"
    i = sum(c.get("input_tokens") or 0 for c in calls)
    o = sum(c.get("output_tokens") or 0 for c in calls)
    return f"{len(calls)} call(s) · {i:,} in / {o:,} out · {sum(c.get('seconds') or 0 for c in calls):.1f} s"


def repair_block(*, attempt, model_name, usage, diagnosis: dict, context, investigation, drafts: list,
                 plan: dict, policy: dict, status: str, reason: str) -> str:
    from saferesolve.card import _impact as _base_impact
    from saferesolve.repair.actions.registry import impact_of

    def _impact(action):
        return _base_impact(action) or impact_of(action)
    d, plan, policy = diagnosis or {}, plan or {}, policy or {}
    out = [_rule(f"REPAIR AGENT · attempt {attempt}", f"{model_name} · {_usage(usage, REPAIR_AGENTS)}")]
    out += _field("Diagnosis", f"{d.get('fault_class') or '-'} · root {d.get('root_node') or '-'}")
    out += _field("", f"cause: {d.get('cause') or '-'}")
    if context is not None:
        secs = sorted({i.section for i in context.items}, key=[i.section for i in context.items].index)
        out += _field("Context", f"{context.used_tokens:,} / {context.budget_tokens:,} tokens · " + ", ".join(secs))
    if investigation is not None:
        c = investigation.confirmed
        out += _field("Investigation", (f"cause {c.rank} CONFIRMED: {c.cause}" if c else
                                        "no cause confirmed" + (f" ({investigation.error})" if investigation.error else ""))
                      + f" · {len(investigation.hypotheses)} checked")
    if drafts:
        out += ["  Drafts (each plan the agent proposed, with the gate's dry-run verdict)"]
        out += [f"    {ln[4:] if ln.startswith('    ') else ln.strip()}".rstrip() for ln in drafts]
    out.append("  Final plan")
    eng = plan.get("english") or []
    out += _field("  English", [f"{i}. {b}" for i, b in enumerate(eng, 1)] if eng else "(none)")
    acts = [f"{i}. {s.get('action')} {json.dumps(s.get('params') or {})} · post-check "
            f"{(s.get('post_check') or {}).get('check', '-')}" + (f" · impact {_impact(s.get('action'))}"
                                                               if _impact(s.get('action')) else "")
            + (f" · for step {s.get('bullet')}" if s.get("bullet") else "")
            for i, s in enumerate(plan.get("steps") or [], 1)]
    out += _field("  Actions", acts if acts else "(none)")
    ver = plan.get("verification") or []
    if ver:
        out += _field("  Verify", [f"{i}. {v}" for i, v in enumerate(ver, 1)])
    if plan.get("sandbox_note"):
        out += _field("  Sandbox note", plan["sandbox_note"])
    if policy:
        out += _field("Policy gate", "ALLOWED" if policy.get("allowed") else "BLOCKED")
        for r in policy.get("reasons") or []:
            out += _field("", f"- {r}")
    out += _field("Outcome", f"{status or 'running'}" + (f": {reason}" if reason else ""))
    out.append(_rule())
    return "\n".join(out)


def steps_block(steps: list, source: str) -> str:
    out = [_rule("REVIEWER STEPS", source)]
    for i, s in enumerate(steps or [], 1):
        out += _field(f"{i}.", s.get("step"))
        out += _field("   why", s.get("why"))
        out += _field("   confirm", s.get("confirm"))
        if s.get("commands"):
            out += _field("   commands", list(s["commands"]))
    out.append(_rule())
    return "\n".join(out)


class DraftCapture(logging.Filter):
    """Holds the Repair agent's draft-plan lines for the REPAIR AGENT block; every other line passes through."""

    def __init__(self):
        super().__init__()
        self.lines = []

    def filter(self, record: logging.LogRecord) -> bool:
        if record.funcName == "_log_plan":
            self.lines.append(record.getMessage())
            return False
        return True

    def take(self) -> list:
        out, self.lines = self.lines, []
        return out
