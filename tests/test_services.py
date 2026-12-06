"""Sr1Services: investigation before repair planning, escalation when nothing is confirmed, card section."""
import types

from saferesolve.config import load_yaml
from saferesolve.context import ContextRequest
from saferesolve.contracts import Diagnosis
from saferesolve.services import CoreServices
from saferesolve.store import IncidentStore
from sr1.investigate import Hypothesis, Investigation
from sr1.services import InvestigationProvider, Sr1Services, context_config

INC = "INC-0123456789ab"


def services(tmp_path, inv, escalate=True):
    svc = object.__new__(Sr1Services)
    svc.store = IncidentStore(tmp_path)
    svc.sandbox = types.SimpleNamespace(trial=types.SimpleNamespace(sbx="client"))
    svc.sr1_cfg = {"investigation": {"escalate_when_none_confirmed": escalate}}
    calls = []

    class Inv:
        def run(self, **kw):
            calls.append(kw)
            return inv
    svc.investigator = Inv()
    d = Diagnosis(incident_id=INC, rule_id=None, fault_class="DATA", root_node="model.p.x", cause="x.",
                  cited_evidence=["E1"], mode="AGENT", agreement=1, samples=1)
    d.valid = True
    ins = types.SimpleNamespace(node_index={}, vital_nodes=[("gmv", "model.p.x")], batch_date="2026-11-20")
    svc._ctx = {INC: {"diagnosis": d, "inspection": ins, "usage": None,
                      "incident": {"incident_id": INC, "incident_obj": types.SimpleNamespace(snapshot="SR_BENCH_03")}}}
    return svc, calls


def inv_with(*statuses):
    return Investigation(clone="SR_SBX_X_9", model="coder", hypotheses=[
        Hypothesis(i, f"cause {i}", status=s, true_if={"column": "n", "op": ">", "value": 0}, observed="1")
        for i, s in enumerate(statuses, start=1)])


def test_nothing_confirmed_escalates_with_the_checks_and_skips_planning(tmp_path, monkeypatch):
    svc, calls = services(tmp_path, inv_with("not_confirmed", "rejected", "error"))
    monkeypatch.setattr(CoreServices, "plan_repair", lambda self, s: {"repair": "planned"})
    out = svc.plan_repair({"incident_id": INC})
    assert out["status"] == "escalated" and "none of the 3 proposed causes" in out["reason"]
    assert calls[0]["snapshot"] == "SR_BENCH_03" and calls[0]["sandbox_client"] == "client"
    assert svc.store.load(INC, "investigation.json")["confirmed_rank"] is None


def test_a_confirmed_cause_goes_into_the_repair_context_and_planning_runs(tmp_path, monkeypatch):
    svc, calls = services(tmp_path, inv_with("not_confirmed", "confirmed"))
    monkeypatch.setattr(CoreServices, "plan_repair", lambda self, s: {"repair": "planned"})
    assert svc.plan_repair({"incident_id": INC}) == {"repair": "planned"}
    text = svc._ctx[INC]["incident"]["investigation"]
    assert "cause 2 CONFIRMED" in text and text.index("cause 2 [confirmed]") < text.index("cause 1 [not_confirmed]")
    svc.plan_repair({"incident_id": INC})                                     # attempt 2: not investigated again
    assert len(calls) == 1


def test_the_repair_context_gets_an_investigation_section_after_the_menu():
    cfg = context_config(load_yaml("context.yml"), tokens=700)
    secs = list(cfg["repair"]["sections"])
    assert secs[secs.index("menu") + 1] == "investigation"
    assert cfg["repair"]["total_tokens"] == load_yaml("context.yml")["repair"]["total_tokens"] + 700
    req = ContextRequest(agent="repair", incident={"incident_id": INC, "investigation": "cause 1 CONFIRMED ..."})
    items = InvestigationProvider().provide(req)
    assert items and items[0].untrusted and not items[0].citable
