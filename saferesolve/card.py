"""The incident card a person reads before deciding, built only from recorded facts.

build_card() returns the IncidentCard and its Markdown: status, diagnosis with citations, the plan in plain English
and as fix-menu steps, the policy gate's decision, each proposed attempt, the memory used and the model usage.
"""
import json

from saferesolve.contracts import IncidentCard



def _impact(action) -> str:
    """The action's impact label from config/action_catalogue.yml (read_only / reversible_in_clone / needs_person)."""
    try:
        from saferesolve.config import load_yaml
        return ((load_yaml("action_catalogue.yml").get("actions") or {}).get(action) or {}).get("impact", "")
    except Exception:
        return ""

def build_card(s: dict, status: str, usage: dict) -> tuple:
    d = s.get("diagnosis") or {}
    plan = s.get("repair") or {}
    trials = s.get("trials") or []
    card = IncidentCard(incident_id=s.get("incident_id", ""), status=status, archive=s.get("archive", ""),
                        signature_id=s.get("signature_id", ""), root_node=s.get("root_node"),
                        reason=s.get("reason") or ("repair verified in the sandbox" if s.get("verdict") == "VERIFIED"
                                                   else "plan allowed by the policy gate; not tried in a sandbox "
                                                   "(plan review mode): review the plan before approving"
                                                   if s.get("verdict") == "PROPOSED" else ""),
                        diagnosis=d or None, repair=plan or None, policy=s.get("policy"), trials=trials,
                        path_taken="escalate" if status == "escalated" else (s.get("path") or "adapt"),
                        memory_used=list(s.get("memory_used") or []))
    lines = [f"# Incident {card.incident_id}", "",
             f"**Status:** {status} · **path:** {card.path_taken} · **verdict:** {s.get('verdict') or '-'}",
             f"**Run:** {card.archive} · **signature:** {card.signature_id or '-'} · **root:** {card.root_node or '-'}"]
    if card.reason:
        lines.append(f"**Reason:** {card.reason}")
    if d:
        lines += ["", "## Diagnosis",
                  f"- class **{d.get('fault_class')}** · root {d.get('root_node') or '-'} · by {d.get('mode')} "
                  f"{d.get('model') or ''}".rstrip(),
                  f"- cause: {d.get('cause') or '-'}",
                  f"- evidence: {', '.join(d.get('cited_evidence') or []) or '-'}"
                  + (f" · invalid: {d.get('invalid_reason')}" if d.get("valid") is False else "")]
    if plan.get("english"):
        lines += ["", "## Plan in plain English (Repair agent)"]
        lines += [f"{i}. {b}" for i, b in enumerate(plan["english"], 1)]
    if plan.get("verification"):
        lines += ["", "## Verification plan (Repair agent)"]
        lines += [f"{i}. {v}" for i, v in enumerate(plan["verification"], 1)]
        lines.append("_The independent verifier decides with its own checks, ending with a full dbt build of the "
                     "clone; this plan explains what the agent expects._")
    if plan.get("sandbox_note"):
        lines += ["", "## Why this cannot run in the sandbox (Repair agent)", plan["sandbox_note"]]
    if plan.get("steps"):
        lines += ["", f"## Plan ({plan.get('made_by')}, hash {plan.get('repair_hash', '-')})"]
        for i, st in enumerate(plan["steps"], 1):
            pc = (st.get("post_check") or {}).get("check", "-")
            imp = st.get("impact") or _impact(st.get("action"))
            lines.append(f"{i}. `{st['action']}` {json.dumps(st.get('params') or {})} · post-check {pc}"
                         + (f" · impact {imp}" if imp else "")
                         + (f" · for plan step {st['bullet']}" if st.get("bullet") else ""))
    pol = s.get("policy") or {}
    if pol:
        lines += ["", "## Policy gate", "allowed" if pol.get("allowed") else "blocked: " + "; ".join(pol.get("reasons") or [])]
    for t in trials:                                  # every attempt is a proposed plan (never run)
        lines += ["", f"## Proposed plan (attempt {t.get('attempt')}) · not tried in a sandbox (plan review mode)"]
    if card.memory_used:
        lines += ["", "## Memory used", ", ".join(card.memory_used)]
    if usage:
        lines += ["", "## Model usage", json.dumps(usage)]
    if status == "awaiting_human":
        lines += ["", "## Decision", "Approve or reject: `python -m saferesolve approve <incident>` / "
                  "`python -m saferesolve reject <incident> --reason \"...\"`. Approval does not change production."]
    return card, "\n".join(lines) + "\n"
