"""Guardrail layer 6: the Repair agent stops (BudgetExceeded) once it has used more than repair_tokens model tokens."""
import types

import pytest

from saferesolve.agent.llm import ModelReply, ModelSettings, Usage, run_call
from saferesolve.guardrails import Budgets, BudgetExceeded, check_tokens
from saferesolve.services import CoreServices
from saferesolve.store import IncidentStore


def reply(inp, out, text='{"ok": true}'):
    return ModelReply(text, "stop", inp, out, 0.1)


class FakeModel:
    def __init__(self, inp=3000, out=1000):
        self.calls, self.inp, self.out = 0, inp, out

    def invoke(self, messages, settings, schema=None):
        self.calls += 1
        return reply(self.inp, self.out)


def settings():
    return ModelSettings(model="m", num_ctx=16384, num_predict=512)


def test_the_budget_comes_from_harness_yml_and_defaults_to_10000():
    assert Budgets().repair_tokens == 10000
    assert Budgets.from_config({"budgets": {"repair_tokens": 5000}}).repair_tokens == 5000
    assert check_tokens(10000, 10000, "x").allowed and not check_tokens(10001, 10000, "x").allowed
    assert check_tokens(10 ** 9, 0, "x").allowed                    # 0 = no limit


def test_only_repair_calls_count_and_the_call_that_crosses_raises():
    u = Usage(limits={"repair": 10000})
    u.add("diagnosis", reply(9000, 900), 0)                         # diagnosis: not the repair budget
    u.add("investigate", reply(9000, 900), 0)
    u.add("repair", reply(6000, 1000), 0)
    u.add("repair_revise", reply(2500, 500), 0)                     # 10000: at the limit, still allowed
    with pytest.raises(BudgetExceeded) as e:
        u.add("repair_tailor", reply(1, 0), 0)                      # 10001: over
    assert "10001" in str(e.value) and e.value.verdict.layer == "L06_runtime"
    assert u.tokens("repair") == 10001 and len(u.calls) == 5      # the crossing call is still billed


def test_estimated_prompt_counts_when_the_model_reports_no_input():
    u = Usage(limits={"repair": 100})
    with pytest.raises(BudgetExceeded):
        u.add("repair", ModelReply("{}", "stop", None, 10, 0.1), 95)


def test_run_call_makes_no_more_calls_once_the_budget_is_spent():
    u, m = Usage(limits={"repair": 10000}), FakeModel(inp=3000, out=1000)
    run_call(m, [{"role": "user", "content": "x"}], settings(), u, "repair")      # 4000
    run_call(m, [{"role": "user", "content": "x"}], settings(), u, "repair")      # 8000
    with pytest.raises(BudgetExceeded):
        run_call(m, [{"role": "user", "content": "x"}], settings(), u, "repair")  # 12000: stops after this call
    with pytest.raises(BudgetExceeded):
        run_call(m, [{"role": "user", "content": "x"}], settings(), u, "repair_revise")
    assert m.calls == 3                                               # the 4th was never sent to the model
    run_call(m, [{"role": "user", "content": "x"}], settings(), u, "reviewer_steps")   # other agents go on


def test_plan_repair_escalates_with_the_reason_and_writes_budget_json(tmp_path):
    svc = object.__new__(CoreServices)
    svc.store, svc.repair_tokens, svc.planner = IncidentStore(tmp_path), 10000, None
    usage = Usage(limits={"repair": 10000})

    class Agent:
        def adapt(self, *a, **k):
            usage.add("repair", reply(9000, 2000), 0)
    svc.repair_agent = Agent()
    d = types.SimpleNamespace(to_dict=lambda: {}, valid=True)
    svc._ctx = {"INC-1": {"diagnosis": d, "usage": usage, "incident": {}, "procedure": None}}
    svc._c = lambda s: svc._ctx[s["incident_id"]]
    svc._schema = svc._gate_context = svc._context_inputs = lambda s: {}
    svc._save_context = lambda *a: None
    out = CoreServices.plan_repair(svc, {"incident_id": "INC-1", "attempt": 1})
    assert out["status"] == "escalated" and out["repair"] == {}
    assert out["reason"].startswith("repair stopped by the token budget") and "11000" in out["reason"]
    saved = svc.store.load("INC-1", "budget.json")
    assert saved["repair_tokens_used"] == 11000 and saved["repair_tokens_cap"] == 10000
