"""3.5 Context builder: each agent gets a budgeted, sectioned context from Detect's output; the leak guard keeps
fault ids and injector paths out of it."""
from saferesolve.config import load_yaml
from saferesolve.context import ContextBuilder, ContextRequest
from saferesolve.context.builder import tokens
from saferesolve.detect.scrub import leaks


def _ctx(sfb53, agent, **extra):
    builder = ContextBuilder.default(load_yaml("context.yml"), owner_rules=load_yaml("business_contracts.yml"))
    inc = {k: v for k, v in sfb53.incident.items() if k != "incident_obj"}
    return builder.build(ContextRequest(agent=agent, incident=inc, bundle=sfb53.inspection.evidence,
                                        **sfb53.inputs, **extra))


def test_the_diagnosis_context_is_ok_within_budget_and_clean(sfb53):
    ctx = _ctx(sfb53, "diagnosis")
    assert ctx.check.decision == "ok", ctx.check.reason
    text = ctx.render()
    total = (load_yaml("context.yml")["diagnosis"].get("total_tokens") or 10 ** 9)
    assert ctx.section("incident") and ctx.section("evidence")
    assert tokens(text) <= total and leaks(text) == []


def test_the_repair_context_carries_the_diagnosis(sfb53):
    d = {"fault_class": "CODE", "root_node": "model.olist_dbt.stg_olist__order_payments", "cause": "x",
         "cited_evidence": ["E1"]}
    ctx = _ctx(sfb53, "repair", diagnosis=d, menu="revert_model_sql, run_tests")
    assert ctx.check.decision == "ok", ctx.check.reason
    assert ctx.section("diagnosis")
