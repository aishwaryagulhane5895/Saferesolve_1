"""Diagnosis validation by code (pure, no model).

valid = the fault class is a known, specific class; the cause is one non-empty sentence; at least one evidence
id is cited and every cited id exists in the bundle; agreement reaches min_agreement (rules: 1 of 1);
a CODE diagnosis needs at least one model whose code differs from the reviewed project (when that is known).
"""
from typing import Optional
from saferesolve.contracts import FAULT_CLASSES, Diagnosis
from saferesolve.contracts import EvidenceBundle


def validate(d: Diagnosis, bundle: Optional[EvidenceBundle], min_agreement: int = 2,
             changed_models: Optional[list] = None, known_nodes: Optional[set] = None,
             upstream_changed: Optional[list] = None) -> Diagnosis:
    """changed_models: model ids whose SQL differs from the reviewed project (None = unknown, not checked).
    known_nodes: unique_ids of the run's manifest (None = unknown); a root_node outside it was made up.
    upstream_changed: the changed models that feed the incident (None = unknown). A CODE diagnosis must name one of
    them as its root. When none feeds the incident, the CODE answer is kept with a warning in the log, because the
    code check sees model SQL only (not macros or dbt_project.yml)."""
    reasons = []
    if d.fault_class == "CODE" and upstream_changed:
        short = {u.split(".")[-1] for u in upstream_changed}
        if (d.root_node or "") not in upstream_changed and (d.root_node or "").split(".")[-1] not in short:
            reasons.append(f"fault class CODE, but root node {d.root_node!r} is not a changed model that feeds the "
                           f"incident ({', '.join(upstream_changed)})")
    elif d.fault_class == "CODE" and upstream_changed == [] and changed_models:
        import logging
        logging.getLogger("saferesolve.run").warning(
            "    warning: CODE, but no changed model feeds the incident (changed: %s)", ", ".join(changed_models))
    if known_nodes and d.root_node and d.root_node not in known_nodes:
        reasons.append(f"root node {d.root_node!r} is not a node of this run's manifest")
    if d.fault_class == "CODE" and changed_models is not None and not changed_models:
        reasons.append("fault class CODE, but no model's code differs from the reviewed project")
    if d.fault_class not in FAULT_CLASSES or d.fault_class == "UNKNOWN":
        reasons.append(f"fault class {d.fault_class!r} is not a specific known class")
    if not d.cause.strip() or d.cause.count(". ") > 1:
        reasons.append("cause must be one sentence")
    ids = bundle.ids() if bundle else set()
    if not d.cited_evidence:
        reasons.append("no evidence cited")
    missing = [e for e in d.cited_evidence if e not in ids]
    if missing:
        reasons.append(f"cited evidence does not exist: {missing}")
    need = 1 if d.mode == "RULES" else min_agreement
    if d.agreement < need:
        reasons.append(f"only {d.agreement} of {d.samples} samples agree (need {need})")
    d.valid = not reasons
    d.invalid_reason = "; ".join(reasons)
    return d
