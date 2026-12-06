"""The action catalogue (pure): the closed menu of repair actions, each with its post-check. Built from
config/action_catalogue.yml by the loader; nothing here reads files.
"""
from dataclasses import dataclass, field
from typing import Optional


PARAM_TYPES = ("dbt_node", "dbt_model", "dbt_selector", "date", "identifier")
IMPACTS = ("read_only", "reversible_in_clone", "needs_person")


@dataclass(frozen=True)
class Action:
    name: str
    classes: tuple
    params: dict                       # name -> {"type": ..., "required": bool}
    read_only: bool
    post_check: dict                   # {"check": ..., "expected": ...}
    enabled: bool = True
    note: str = ""


@dataclass(frozen=True)
class Catalogue:
    actions: dict = field(default_factory=dict)          # name -> Action
    templates: dict = field(default_factory=dict)        # rule id -> [step dict]

    @classmethod
    def from_dict(cls, raw: dict) -> "Catalogue":
        actions = {}
        for name, a in (raw.get("actions") or {}).items():
            pc = a.get("post_check") or {}
            if not pc.get("check"):
                raise ValueError(f"action {name}: every action needs a post_check")
            if a.get("impact") not in (None, *IMPACTS):
                raise ValueError(f"action {name}: impact must be one of {IMPACTS}")
            if a.get("impact") == "read_only" and not a.get("read_only"):
                raise ValueError(f"action {name}: impact read_only but read_only is false")
            for p, spec in (a.get("params") or {}).items():
                if spec.get("type") not in PARAM_TYPES:
                    raise ValueError(f"action {name}: parameter {p} has unknown type {spec.get('type')}")
            actions[name] = Action(name, tuple(a.get("classes") or ()), dict(a.get("params") or {}),
                                   bool(a.get("read_only", False)), dict(pc), bool(a.get("enabled", True)),
                                   a.get("note", ""))
        templates = {rid: list(steps or []) for rid, steps in (raw.get("templates") or {}).items()}
        for rid, steps in templates.items():
            for s in steps:
                if s.get("action") not in actions:
                    raise ValueError(f"template {rid}: unknown action {s.get('action')}")
        return cls(actions, templates)

    def get(self, name: str) -> Optional[Action]:
        return self.actions.get(name)
