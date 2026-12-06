"""Rules-baseline repair (pure): the catalogue template of the playbook rule that diagnosed the incident. Used only
when no model is configured.

    TemplatePlanner.load().plan(diagnosis, attempt) -> RepairPlan | None   (config/action_catalogue.yml)
    TemplatePlanner.catalogue                                              the closed action menu

No template for the rule (or no rule) gives None, and the incident escalates. Placeholder: {root_node}. Each step
gets its post-check from the catalogue, never one chosen by the planner.
"""
from typing import Optional
from saferesolve.contracts import Diagnosis
from saferesolve.contracts import PostCheck, RepairPlan, RepairStep
from saferesolve.repair.catalogue import Catalogue
from saferesolve.repair.catalogue import Action, Catalogue
from saferesolve.config import load_yaml


def _fill(value, root_node: str):
    return value.replace("{root_node}", root_node) if isinstance(value, str) else value


def plan_from_template(cat: Catalogue, diagnosis: Diagnosis, attempt: int = 1) -> Optional[RepairPlan]:
    steps_raw = cat.templates.get(diagnosis.rule_id or "")
    if not steps_raw:
        return None
    node = diagnosis.root_node or ""
    steps = []
    for s in steps_raw:
        action = cat.get(s["action"])
        params = {k: _fill(v, node) for k, v in (s.get("params") or {}).items()}
        steps.append(RepairStep(action.name, params, s.get("purpose", ""),
                                PostCheck(action.post_check["check"], dict(params),
                                          action.post_check.get("expected", ""))))
    return RepairPlan(incident_id=diagnosis.incident_id, attempt=attempt, steps=steps,
                      cited=list(diagnosis.cited_evidence), made_by="TEMPLATE")


__all__ = ["Action", "Catalogue", "TemplatePlanner"]


class TemplatePlanner:
    def __init__(self, catalogue: Catalogue):
        self.catalogue = catalogue

    @classmethod
    def load(cls, name: str = "action_catalogue.yml", config_dir=None) -> "TemplatePlanner":
        return cls(Catalogue.from_dict(load_yaml(name, config_dir) or {}))

    def plan(self, diagnosis, attempt: int = 1):
        return plan_from_template(self.catalogue, diagnosis, attempt)
