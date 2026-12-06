"""3.9 Repair agent: from the validated diagnosis it researches, then answers with a plan from the fix menu; the
policy gate is dry-run on it. The model is scripted."""
from saferesolve.agent.llm import ScriptedModel, Usage
from saferesolve.agent.repair_agent import RepairAgent
from testkit import LOOK, PLAN, STG

DIAG = {"fault_class": "CODE", "root_node": STG, "cause": "payment_key lost payment_sequential.",
        "cited_evidence": ["E1"]}


def test_the_agent_plans_from_the_menu_and_the_gate_allows_it(sfb53):
    svc = sfb53.svc
    model = ScriptedModel([LOOK, PLAN])
    agent = RepairAgent(model, svc.repair_agent.settings, svc.gate, max_tool_calls=6)
    plan = agent.adapt(DIAG, sfb53.incident, Usage(), schema=svc._schema(sfb53.s),
                       gate_context=svc._gate_context(sfb53.s))
    assert [s.action for s in plan.steps] == ["revert_model_sql", "run_tests"]
    assert svc.gate.check(plan, "CODE", context=svc._gate_context(sfb53.s)).allowed


def test_the_plan_schema_only_offers_actions_for_the_class(sfb53):
    schema = sfb53.svc.repair_agent.plan_schema("CODE")
    actions = schema["properties"]["steps"]["items"]["properties"]["action"]["enum"]
    assert "revert_model_sql" in actions and "reload_batch" not in actions and "rerun_build" not in actions
