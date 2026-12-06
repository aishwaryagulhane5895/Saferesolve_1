"""Playbook rules: the agent's known_pattern hint and the rules-only baseline (config/playbook.yml).

A rule matches on the root type and a regex over the root's error text and signature. The first matching rule gives
a RULES diagnosis that cites the root evidence item; no match gives None. An ANOMALY incident (no failing node) never
matches a rule.

    RulesDiagnoser.load().classify(incident, bundle) -> Diagnosis | None     (config/playbook.yml)
    validate_diagnosis(diagnosis, bundle, min_agreement) -> Diagnosis        the validator's checks
"""
import re
from dataclasses import dataclass
from typing import Optional, Sequence
from saferesolve.contracts import FAULT_CLASSES, Diagnosis
from saferesolve.contracts import EvidenceBundle
from saferesolve.contracts import Incident
from saferesolve.agent.validate import validate as validate_diagnosis
from saferesolve.config import load_yaml


@dataclass(frozen=True)
class Rule:
    id: str
    root_type: str
    error_matches: str
    fault_class: str
    cause: str

    @classmethod
    def from_dict(cls, d: dict) -> "Rule":
        when = d.get("when") or {}
        r = cls(d["id"], when.get("root_type", ""), when.get("error_matches", ""), d["fault_class"], d["cause"])
        if r.fault_class not in FAULT_CLASSES:
            raise ValueError(f"rule {r.id}: unknown fault class {r.fault_class}")
        re.compile(r.error_matches)
        return r

    def matches(self, incident: Incident) -> bool:
        root = incident.root
        if root is None or root.root_type != self.root_type:
            return False
        text = f"{root.error_text}\n{root.signature}"
        return bool(re.search(self.error_matches, text, re.I))


def cite(bundle: Optional[EvidenceBundle]) -> list:
    """Evidence ids that support a rule match: the root item, and the load error if present."""
    if bundle is None:
        return []
    return [i.evidence_id for i in bundle.items if i.kind in ("root", "load_error")]


def classify(rules: Sequence[Rule], incident: Incident, bundle: Optional[EvidenceBundle]) -> Optional[Diagnosis]:
    for rule in rules:
        if rule.matches(incident):
            node = incident.root.root_node if incident.root else None
            return Diagnosis(incident_id=incident.incident_id, fault_class=rule.fault_class, root_node=node,
                             cause=rule.cause.replace("{root_node}", node or "the failing model"),
                             cited_evidence=cite(bundle), mode="RULES", rule_id=rule.id)
    return None


__all__ = ["RulesDiagnoser", "validate_diagnosis"]


class RulesDiagnoser:
    def __init__(self, rules):
        self.rules = list(rules)

    @classmethod
    def load(cls, name: str = "playbook.yml", config_dir=None) -> "RulesDiagnoser":
        raw = load_yaml(name, config_dir) or {}
        return cls(Rule.from_dict(r) for r in raw.get("rules", []) or [])

    def classify(self, incident, bundle):
        return classify(self.rules, incident, bundle)
