"""The policy gate with the action modules: the core gate on the merged catalogue, plus tier rules.

The core checks run first (catalogue, class fit, typed parameters, no SQL text, no production name, post-check,
ends with a check, ...). Then, for steps whose action comes from a module:

    T4 never runs                         a person does it; it may only be named in the English plan
    at most limits.max_t3_steps T3 steps  default 1: one data change per plan
    the module's precheck                 read-only on the incident snapshot; ok=False blocks with its reason

The same gate object is given to the Repair agent, so its dry run sees these reasons and can re-plan.
"""
from dataclasses import replace

from saferesolve.contracts import PolicyDecision
from saferesolve.repair.policy import PolicyGate


class Sr1Gate(PolicyGate):
    def __init__(self, base: PolicyGate, registry):
        super().__init__(registry.merge(base.catalogue), base.cfg)
        self.registry, self.last_evidence = registry, {}

    def extra_reasons(self, plan, context) -> list:
        self.last_evidence = {}
        if plan is None:
            return []
        reasons, t3 = [], 0
        actx = (context or {}).get("actions")
        for i, st in enumerate(plan.steps, 1):
            a = self.registry.get(st.action)
            if a is None:
                continue
            if a.tier == "T4":
                reasons.append(f"step {i}: {a.name} is done by a person; name it in the English plan, not as a step")
                continue
            t3 += a.tier == "T3"
            if actx is None:
                reasons.append(f"step {i}: {a.name}: the incident's facts are not available, so its precheck cannot run")
                continue
            try:
                ev = a.precheck(dict(st.params or {}), replace(actx, settings=self.registry.settings(a.name)))
            except Exception as e:                       # a missing or malformed parameter is reported as a reason
                reasons.append(f"step {i}: {a.name}: precheck could not run ({type(e).__name__})")
                continue
            self.last_evidence[i] = {"action": a.name, "ok": ev.ok, "detail": ev.detail, "facts": ev.facts}
            if not ev.ok:
                reasons.append(f"step {i}: {a.name}: {ev.detail}")
        limit = int(self.registry.limits.get("max_t3_steps", 1))
        if t3 > limit:
            reasons.append(f"plan has {t3} data-change (T3) steps; at most {limit} per plan")
        return reasons

    def check(self, plan, fault_class: str, skeleton=None, context=None):
        d = super().check(plan, fault_class, skeleton, context)
        extra = self.extra_reasons(plan, context)
        if not extra:
            return d
        return PolicyDecision(False, [*d.reasons, *extra], d.repair_hash)
