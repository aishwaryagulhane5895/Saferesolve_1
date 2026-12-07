"""The policy gate (pure) and its loader. Every plan passes it; any reason blocks the plan.

    PolicyGate.load().check(plan, fault_class) -> PolicyDecision     (config/policy.yml)

Checks, per plan:  a plan exists · 1..max_steps steps · ends with a read-only check step
Checks, per step:  the action is in the catalogue and enabled · fits the diagnosed fault class · parameters are
                   known, required ones present, typed values well-formed · no SQL / shell text · no production
                   name · its post-check is the catalogue's own

Further checks with context: a reverted model must have changed code, every English bullet needs a menu step, and
a plan that already failed is not tried again. The decision carries the plan's repair_hash, so it can never be
reused for a different plan.
"""
import re
from dataclasses import dataclass
from typing import Optional
from saferesolve.contracts import PolicyDecision, RepairPlan
from saferesolve.config import load_yaml


_DBT_NODE = re.compile(r"^(model|seed|snapshot|test)\.[A-Za-z0-9_]+\.[A-Za-z0-9_.]+$")
_DBT_SELECTOR = re.compile(r"^[A-Za-z0-9_.:+*@,/ -]{1,200}$")
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_DBT_MODEL = re.compile(r"^model\.[A-Za-z0-9_]+\.[A-Za-z0-9_]+$")         # a model: never a test, seed or source
_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,127}$")


@dataclass(frozen=True)
class PolicyConfig:
    max_steps: int = 8
    must_end_with_check: bool = True
    forbidden_param_text: str = r"[;'\"`]|--|/\*|\b(drop|delete|truncate|alter|grant|insert|update|merge)\b"
    production_names: str = "SR_PROD"
    # A plan of read-only checks changes nothing; it is not a fix and must escalate instead.
    must_include_fix_step: bool = True


def _type_ok(kind: str, value) -> bool:
    if not isinstance(value, str):
        return False
    pattern = {"dbt_node": _DBT_NODE, "dbt_model": _DBT_MODEL, "dbt_selector": _DBT_SELECTOR, "date": _DATE,
               "identifier": _IDENTIFIER}.get(kind)
    return pattern is not None and pattern.match(value) is not None


def _rename_reasons(i: int, params: dict, context: Optional[dict]) -> list:
    """rename_column must name an identifier that is in the model's SQL and a column its parents really have."""
    old, new, model = params.get("from", ""), params.get("to", ""), params.get("model", "")
    if old and new and old.lower() == new.lower():
        return [f"step {i}: rename_column from and to are the same name"]
    ctx = context or {}
    sql = (ctx.get("model_sql") or {}).get(model)
    if sql is None:
        return [f"step {i}: rename_column: the SQL of {model} is not known, so the edit cannot be checked"]
    if old and not re.search(rf"(?<![A-Za-z0-9_]){re.escape(old)}(?![A-Za-z0-9_])", sql, re.I):
        return [f"step {i}: rename_column: {old!r} does not appear in the SQL of {model}"]
    cols = ctx.get("parent_columns")
    cols = cols(model) if callable(cols) else (cols or {}).get(model) if isinstance(cols, dict) else None
    if cols is None:
        return [f"step {i}: rename_column: the columns of {model}'s parents could not be read from the snapshot"]
    if new and new.upper() not in {c.upper() for c in cols}:
        return [f"step {i}: rename_column: {new!r} is not a column of {model}'s parent tables"]
    return []


def plan_signature(steps, catalogue: dict) -> list:
    """The fix a plan makes: its non-read-only steps as [action, sorted params]. Two plans with the same signature
    make the same change (only their check steps differ). Steps may be RepairStep objects or dicts."""
    actions = (catalogue or {}).get("actions") or {}
    out = []
    for st in steps or []:
        a = st.get("action") if isinstance(st, dict) else st.action
        p = (st.get("params") if isinstance(st, dict) else st.params) or {}
        if not (actions.get(a) or {}).get("read_only"):
            out.append([a, sorted((str(k), str(v)) for k, v in p.items())])
    return out


def check(plan: Optional[RepairPlan], fault_class: str, catalogue: dict, cfg: PolicyConfig,
          skeleton: Optional[list] = None, context: Optional[dict] = None) -> PolicyDecision:
    """context (optional): {"model_sql": {model_id: sql}, "parent_columns": callable(model_id) -> set | None,
    "code_changed": [model ids whose SQL differs from the reviewed project] or None (unknown),
    "failed_plans": [plan_signature of earlier attempts that failed]}."""
    if plan is None:
        return PolicyDecision(False, ["no repair available for this diagnosis (no catalogue template)"])
    reasons = []
    # A plan built from a learned procedure (made_by PROCEDURE) must keep that procedure's actions, in order.
    if plan.made_by == "PROCEDURE":
        actual = [s.action for s in plan.steps]
        if skeleton is None:
            reasons.append("tailored plan without its procedure: the step sequence cannot be checked")
        elif actual != list(skeleton):
            reasons.append(f"tailored plan changed the procedure's steps: {actual} != {list(skeleton)}")
    actions = catalogue.get("actions") or {}
    if not 1 <= len(plan.steps) <= cfg.max_steps:
        reasons.append(f"plan has {len(plan.steps)} steps (allowed 1..{cfg.max_steps})")
    forbidden = re.compile(cfg.forbidden_param_text, re.I)
    prod = re.compile(rf"\b({cfg.production_names})\b", re.I)
    for i, step in enumerate(plan.steps, start=1):
        a = actions.get(step.action)
        if a is None:
            reasons.append(f"step {i}: action {step.action!r} is not in the catalogue")
            continue
        if not a.get("enabled", True):
            reasons.append(f"step {i}: action {step.action} is disabled ({a.get('note', 'no reason given')})")
        if fault_class not in (a.get("classes") or []):
            reasons.append(f"step {i}: action {step.action} is not allowed for fault class {fault_class}")
        spec = a.get("params") or {}
        for p in step.params:
            if p not in spec:
                reasons.append(f"step {i}: unknown parameter {p!r}")
        for p, s in spec.items():
            if s.get("required") and p not in step.params:
                reasons.append(f"step {i}: missing required parameter {p!r}")
            if p in step.params and not _type_ok(s.get("type"), step.params[p]):
                reasons.append(f"step {i}: parameter {p} is not a valid {s.get('type')}")
        for p, v in step.params.items():
            if forbidden.search(str(v)):
                reasons.append(f"step {i}: parameter {p} contains SQL or shell text")
            if prod.search(str(v)):
                reasons.append(f"step {i}: parameter {p} names production")
        if step.action == "rename_column":
            reasons += _rename_reasons(i, step.params, context)
        # Reverting a model whose SQL already equals the reviewed version changes nothing, so it cannot be the fix.
        changed = (context or {}).get("code_changed")
        if step.action == "revert_model_sql" and changed is not None and step.params.get("model") not in changed:
            reasons.append(f"step {i}: revert_model_sql: {step.params.get('model')} already matches the reviewed "
                           "version, so reverting changes nothing"
                           + (f" (models with changed code: {', '.join(changed[:5])})" if changed else
                              " (no model's code differs from the reviewed project)"))
        # A model changed only through a macro it uses: reverting the model file changes nothing. A person restores
        # the macro, so the plan is blocked and the card escalates with the macro's diff.
        macro_only = (context or {}).get("macro_only") or []
        target = str(step.params.get("model") or "")
        if step.action == "revert_model_sql" and target and (
                target in macro_only or target.split(".")[-1] in {m.split(".")[-1] for m in macro_only}):
            reasons.append(f"step {i}: revert_model_sql: {target.split('.')[-1]}'s own SQL matches the reviewed "
                           "version; its change comes from a macro it uses, which revert_model_sql cannot restore "
                           "(a person restores the macro)")
        expected = (a.get("post_check") or {}).get("check")
        if step.post_check is None or step.post_check.check != expected:
            reasons.append(f"step {i}: post-check must be the catalogue's {expected!r}")
    # The English plan must be carried out completely: a bullet with no menu step means no safe fix exists.
    if plan.english:
        done = {s.bullet for s in plan.steps}
        for b, text in enumerate(plan.english, start=1):
            if b not in done:
                reasons.append(f"plan step {b} has no matching menu action: {str(text)[:120]}")
    # A plan that makes the same change as one that already failed is not tried again.
    failed = (context or {}).get("failed_plans") or []
    sig = plan_signature(plan.steps, catalogue)
    if sig and sig in failed:
        reasons.append("plan makes the same change as an earlier attempt that failed (same actions and parameters); "
                       "it would fail the same way")
    if cfg.must_include_fix_step and plan.steps and all((actions.get(s.action) or {}).get("read_only")
                                                        for s in plan.steps):
        reasons.append("plan has no fix step: read-only checks alone change nothing")
    if cfg.must_end_with_check and plan.steps:
        last = actions.get(plan.steps[-1].action) or {}
        if not last.get("read_only"):
            reasons.append("plan must end with a read-only check step")
    return PolicyDecision(not reasons, reasons, plan.repair_hash)


__all__ = ["PolicyConfig", "PolicyGate", "plan_signature"]


class PolicyGate:
    def __init__(self, catalogue: dict, cfg: PolicyConfig):
        self.catalogue, self.cfg = catalogue, cfg

    @classmethod
    def load(cls, policy: str = "policy.yml", catalogue: str = "action_catalogue.yml", config_dir=None) -> "PolicyGate":
        raw = load_yaml(policy, config_dir) or {}
        defaults = PolicyConfig()
        cfg = PolicyConfig(int(raw.get("max_steps", defaults.max_steps)),
                           bool(raw.get("must_end_with_check", defaults.must_end_with_check)),
                           raw.get("forbidden_param_text", defaults.forbidden_param_text),
                           raw.get("production_names", defaults.production_names),
                           bool(raw.get("must_include_fix_step", defaults.must_include_fix_step)))
        return cls(load_yaml(catalogue, config_dir) or {}, cfg)

    def check(self, plan, fault_class: str, skeleton=None, context=None):
        return check(plan, fault_class, self.catalogue, self.cfg, skeleton, context)
