"""Finds the action modules and turns them into catalogue entries.

Every module in repair/actions/dbt/ and repair/actions/snowflake/ that defines `ACTION` is registered.
config/actions.yml switches each one on or off and holds its settings; a module not listed there is off. The merged
catalogue (config/action_catalogue.yml + the enabled modules) feeds the Repair agent's menu, its plan schema and the
policy gate, so adding an action means one module, one template (Snowflake) and one line of config.
"""
import importlib
import pkgutil
from pathlib import Path

import yaml

from saferesolve.repair.actions.base import TIERS, Action

PACKAGES = ("saferesolve.repair.actions.dbt", "saferesolve.repair.actions.snowflake")
from saferesolve.config import CONFIG_DIR

CONFIG = CONFIG_DIR / "actions.yml"


def discover() -> dict:
    out = {}
    for pkg_name in PACKAGES:
        pkg = importlib.import_module(pkg_name)
        for m in pkgutil.iter_modules(pkg.__path__):
            mod = importlib.import_module(f"{pkg_name}.{m.name}")
            a = getattr(mod, "ACTION", None)
            if isinstance(a, Action):
                if a.name in out:
                    raise ValueError(f"two modules define action {a.name}")
                out[a.name] = a
    return out


class Registry:
    def __init__(self, actions: dict, cfg: dict):
        self.all, self.cfg = actions, cfg or {}
        conf = self.cfg.get("actions") or {}
        self.actions = {n: a for n, a in actions.items() if (conf.get(n) or {}).get("enabled", False)}
        self.limits = self.cfg.get("limits") or {}
        for a in actions.values():
            if a.tier not in TIERS:
                raise ValueError(f"action {a.name}: tier must be one of {TIERS}")

    @classmethod
    def load(cls, path=None) -> "Registry":
        p = Path(path or CONFIG)
        cfg = yaml.safe_load(p.read_text(encoding="utf-8")) if p.is_file() else {}
        return cls(discover(), cfg or {})

    def get(self, name: str):
        return self.actions.get(name)

    def settings(self, name: str) -> dict:
        return dict(((self.cfg.get("actions") or {}).get(name)) or {})

    def merge(self, catalogue: dict) -> dict:
        """The catalogue dict with the enabled actions added. A name already in the catalogue is refused."""
        cat = {**(catalogue or {}), "actions": dict((catalogue or {}).get("actions") or {})}
        for n, a in self.actions.items():
            if n in cat["actions"]:
                raise ValueError(f"action {n} already exists in SafeResolve's catalogue")
            cat["actions"][n] = a.catalogue_entry(note=self.settings(n).get("note", ""))
        return cat

    def impact(self, name: str) -> str:
        a = self.all.get(name)
        return a.impact if a else ""


def impact_of(name: str) -> str:
    """Impact label of a module action ('' if `name` is not one); for the card and the run log."""
    global _ALL
    if _ALL is None:
        try:
            _ALL = discover()
        except Exception:
            _ALL = {}
    a = _ALL.get(name)
    return a.impact if a else ""


_ALL = None
