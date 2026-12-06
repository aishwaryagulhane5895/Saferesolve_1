"""Steps for the human reviewer: written by the model, checked by code, a template when the model gives nothing."""
from saferesolve.agent.llm import ModelSettings, ScriptedModel, Usage
from saferesolve.contracts import Diagnosis
from saferesolve.services import CoreServices
from saferesolve.store import IncidentStore
from saferesolve.agent import reviewer
from saferesolve.services_sr1 import Sr1Services

STATE = {"status": "escalated", "reason": "repair blocked by the policy gate: plan has 0 steps",
         "diagnosis": {"fault_class": "SOURCE", "root_node": None, "cause": "A raw file is missing.",
                       "cited_evidence": ["E2"]},
         "repair": {"english": [], "steps": [], "sandbox_note": "reload_batch is disabled (no stage access)."},
         "policy": {"reasons": ["plan has 0 steps (allowed 1..8)"]}}
GOOD = {"steps": [
    {"step": "Ask the source team to re-deliver olist_order_items_dataset.csv for the batch day.",
     "why": "E2: the loader reports the file missing.", "confirm": "The file is in the stage."},
    {"step": "Reload the batch day and rebuild downstream with a full refresh.", "why": "Tables lack the day.",
     "confirm": "Load log rows > 0, dbt build passes."}]}


def write(answer):
    model = ScriptedModel([answer])
    steps, source = reviewer.write_steps(model, ModelSettings(num_ctx=8192, num_predict=512), STATE, "", Usage())
    return steps, source, model


def test_the_model_writes_the_steps_from_the_facts_on_the_card():
    steps, source, model = write(GOOD)
    assert len(steps) == 2 and source == ModelSettings().model                # written by the model, not template
    prompt = model.seen[0][-1]["content"]
    assert "reload_batch is disabled" in prompt and "SOURCE" in prompt and "plan has 0 steps" in prompt


def test_steps_that_change_data_or_leak_are_dropped_and_a_template_fills_in():
    bad = {"steps": [{"step": "Run DELETE FROM RAW.OLIST_ORDER_ITEMS where price > 100", "why": "x", "confirm": "y"},
                     {"step": "See evaluation/ground_truth/labels.yml", "why": "x", "confirm": "y"},
                     {"step": "Re-deliver the file.", "why": "missing", "confirm": "present"}]}
    steps, source, _ = write(bad)                          # one usable step left: not enough
    assert source.startswith("template") and steps == reviewer.template("SOURCE")
    assert reviewer.clean(bad["steps"]) == [{"step": "Re-deliver the file.", "why": "missing", "confirm": "present",
                                            "commands": []}]


def test_a_model_failure_still_gives_the_reviewer_steps():
    model = ScriptedModel([])                              # no answer: ModelUnavailable
    steps, source = reviewer.write_steps(model, ModelSettings(), STATE, "", Usage())
    assert source.startswith("template (model call failed") and len(steps) == 4
    assert all(reviewer.template(c) for c in ("SOURCE", "DATA", "CODE", "SYSTEM", "UNKNOWN"))


def test_the_card_gets_a_reviewer_section(tmp_path, monkeypatch):
    inc = "INC-0123456789ab"
    svc = object.__new__(Sr1Services)
    svc.store = IncidentStore(tmp_path)
    svc.reviewer_model = (ScriptedModel([GOOD]), ModelSettings(num_ctx=8192, num_predict=512))
    d = Diagnosis(incident_id=inc, rule_id=None, fault_class="SOURCE", root_node=None, cause="x.",
                  cited_evidence=["E2"], mode="AGENT", agreement=1, samples=1)
    svc._ctx = {inc: {"diagnosis": d, "usage": Usage(), "incident": {}}}

    def base_card(self, s):
        self.store.save(inc, "card.json", {"status": "escalated"})
        self.store.save_text(inc, "card.md", "# Incident\n")
        return {"status": "escalated"}
    monkeypatch.setattr(CoreServices, "build_card", base_card)
    svc.build_card({**STATE, "incident_id": inc})
    md = svc.store.path(inc, "card.md").read_text(encoding="utf-8")
    assert "## Steps for the reviewer" in md and "1. **Ask the source team" in md and "confirm: The file" in md
    card = svc.store.load(inc, "card.json")
    assert card["status"] == "escalated" and len(card["reviewer_steps"]["steps"]) == 3   # + decision (code)
    assert svc.store.load(inc, "reviewer_steps.json")["source"]

