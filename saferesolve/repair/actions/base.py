"""The contract every action module follows, and the small types it uses.

An action is one module in repair/actions/dbt/ or repair/actions/snowflake/ that defines `ACTION = SomeAction()`. The model
only names the action and fills typed parameters; the module's code decides everything else:

    precheck(params, ctx) -> Evidence      read-only check on the incident snapshot, run by the policy gate (and
                                            the Repair agent's gate dry-run). ok=False blocks the plan.

Modules feed the fix menu and the gate's prechecks only; the plan is never run.

Tiers: T0 read-only · T1 rebuild from existing inputs · T2 one model's SQL in the clone's project copy ·
T3 raw rows of ONE table and ONE batch day in the clone · T4 a person does it (never runs).
"""
import re
from dataclasses import dataclass, field
from typing import Callable, Optional

TIERS = ("T0", "T1", "T2", "T3", "T4")
IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,127}$")
DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
DB = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,127}$")


@dataclass
class Evidence:
    ok: bool
    detail: str = ""                    # what code measured; shown in the gate's reason and on the card
    facts: dict = field(default_factory=dict)


@dataclass
class ActionContext:
    """What a module may look at. `query` runs read-only SQL on `database` (the snapshot at the gate, the clone at
    run time); `index` is the run's dbt manifest (detect.service.node_index)."""
    index: dict
    database: str
    query: Optional[Callable] = None
    incident: dict = field(default_factory=dict)
    batch_date: str = ""
    settings: dict = field(default_factory=dict)   # this action's block of config/actions.yml


class Action:
    name: str = ""
    platform: str = ""                  # dbt | snowflake
    tier: str = "T0"
    classes: tuple = ()
    params: dict = {}                   # name -> {"type": dbt_model | date | identifier | ..., "required": bool}
    read_only: bool = False
    post_check_name: str = ""
    expected: str = ""
    impact: str = "reversible_in_clone"
    describe: str = ""                  # one line for the menu and the docs

    def catalogue_entry(self, enabled: bool = True, note: str = "") -> dict:
        """The action as a catalogue entry (same keys as config/action_catalogue.yml, plus tier)."""
        return {"impact": self.impact, "classes": list(self.classes), "params": dict(self.params),
                "read_only": self.read_only, "enabled": enabled, "tier": self.tier, "platform": self.platform,
                "note": note or self.describe,
                "post_check": {"check": self.post_check_name, "expected": self.expected}}

    def precheck(self, params: dict, ctx: ActionContext) -> Evidence:
        return Evidence(True)


def check_values(values) -> None:
    """Every value filled into a template is an identifier, a date or a database name; anything else is refused."""
    for k, v in values:
        v = str(v)
        if k == "batch_date":
            if not DATE.match(v):
                raise ValueError(f"{k} is not a date: {v!r}")
        elif not IDENT.match(v):
            raise ValueError(f"{k} is not an identifier: {v!r}")


def source_of(index: dict, table: str) -> Optional[str]:
    """The dbt source unique_id whose table is `table` (case-insensitive), or None."""
    t = (table or "").upper()
    return next((u for u, n in (index or {}).items() if n.get("kind") == "source"
                 and (n.get("table") or n.get("name") or "").upper() == t), None)


def declared_keys(index: dict, source_uid: str) -> list:
    """Columns the project declares unique for this source: a `unique` test on the source or on a model that reads
    it directly, or such a model's unique_key. Upper-case, sorted."""
    readers = {u for u, n in (index or {}).items() if n.get("kind") == "model" and source_uid in (n.get("parents") or [])}
    keys = set()
    for u, n in (index or {}).items():
        if n.get("kind") == "test" and n.get("test") == "unique" and n.get("column") and (
                n.get("attached") in readers | {source_uid} or source_uid in (n.get("parents") or [])):
            keys.add(n["column"].upper())
    for u in readers:
        k = index[u].get("unique_key")
        if isinstance(k, str) and IDENT.match(k):
            keys.add(k.upper())
    return sorted(keys)


