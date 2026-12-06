"""Guardrail helpers: the shared Verdict type and the runtime budgets.

A guardrail check returns allow or block(reasons). Budgets are set in harness.yml and enforced in code, never by
the model, so a looping model or a failing repair stops at the limit. The other guardrails live where they act:
context (context/guard.py), tools (agent/tools.py), output (agent/validate.py), plan (repair/policy.py) and
investigation SQL (agent/sqlguard.py).
"""
from dataclasses import dataclass, field
from dataclasses import dataclass, fields


@dataclass(frozen=True)
class Verdict:
    allowed: bool
    layer: str
    reasons: tuple = field(default_factory=tuple)

    def __bool__(self):
        return self.allowed


def allow(layer: str) -> Verdict:
    return Verdict(True, layer)


def block(layer: str, *reasons: str) -> Verdict:
    return Verdict(False, layer, tuple(reasons))


LAYER = "L06_runtime"


class BudgetExceeded(Exception):
    def __init__(self, verdict: Verdict):
        super().__init__("; ".join(verdict.reasons))
        self.verdict = verdict


def check_tokens(used: int, cap: int, what: str) -> Verdict:
    """Token budget: `what` has used `used` model tokens; above `cap` (when cap > 0) it is blocked."""
    if cap and used > cap:
        return block(LAYER, f"{what} used {used} model tokens, over the budget of {cap} (harness.yml repair_tokens)")
    return allow(LAYER)


@dataclass(frozen=True)
class Budgets:
    tool_calls_per_agent_run: int = 6
    agent_seconds: int = 90
    diagnosis_samples: int = 3
    repair_attempts: int = 3
    incident_minutes: int = 10
    credits_per_incident: float = 0.5
    repair_max_steps: int = 8
    evidence_tokens: int = 12000
    repair_tokens: int = 10000          # model tokens (in + out) the Repair agent may use per incident; 0 = no limit

    @classmethod
    def from_config(cls, cfg: dict) -> "Budgets":
        known = {f.name for f in fields(cls)}
        b = (cfg or {}).get("budgets", {})
        unknown = set(b) - known
        if unknown:
            raise ValueError(f"unknown budget keys in harness.yml: {sorted(unknown)}")
        return cls(**b)


