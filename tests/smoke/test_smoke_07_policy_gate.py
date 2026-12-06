"""3.10 Policy gate: code checks every plan against the fix menu (known, enabled actions that fit the class, valid
parameters, prechecks). Nothing the gate blocks reaches the card as a plan."""
from saferesolve.agent.tools import plan_from_steps
from testkit import STG


def _plan(svc, steps):
    return plan_from_steps(steps, svc.gate.catalogue, "INC-x", 1, made_by="LLM")


def test_a_menu_plan_for_the_changed_model_is_allowed(sfb53):
    svc = sfb53.svc
    plan = _plan(svc, [{"action": "revert_model_sql", "params": {"model": STG}},
                       {"action": "run_tests", "params": {"select": STG}}])
    d = svc.gate.check(plan, "CODE", context=svc._gate_context(sfb53.s))
    assert d.allowed, d.reasons


def test_wrong_class_unchanged_model_and_disabled_actions_are_blocked(sfb53):
    svc, ctx = sfb53.svc, sfb53.svc._gate_context(sfb53.s)
    assert not svc.gate.check(_plan(svc, [{"action": "rerun_build", "params": {}}]), "CODE", context=ctx).allowed
    unchanged = "model.olist_dbt.stg_olist__orders"
    assert not svc.gate.check(_plan(svc, [{"action": "revert_model_sql", "params": {"model": unchanged}}]), "CODE",
                              context=ctx).allowed
    assert not svc.gate.check(_plan(svc, [{"action": "reload_batch", "params": {}}]), "SOURCE", context=ctx).allowed
    assert not svc.gate.check(_plan(svc, []), "CODE", context=ctx).allowed
