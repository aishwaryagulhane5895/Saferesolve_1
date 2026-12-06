"""3.11 Card and runbook: the reviewer steps are written by the model (or a template when it fails), unsafe steps are
dropped, and the card and runbook are built from the run's state. Nothing is executed."""
from saferesolve.agent.llm import ModelSettings, ScriptedModel, Usage
from saferesolve.agent import reviewer
from saferesolve.card import build_card
from testkit import STEPS, STG

STATE = {"incident_id": "INC-x", "archive": "SFBENCH_53__x__FAIL", "status": "awaiting_human", "verdict": "PROPOSED",
         "diagnosis": {"fault_class": "CODE", "root_node": STG, "cause": "payment_key lost payment_sequential.",
                       "cited_evidence": ["E1"]},
         "repair": {"english": ["Revert the model."], "steps": [{"action": "revert_model_sql",
                                                                "params": {"model": STG}}]}}


def test_the_model_writes_the_reviewer_steps_and_the_runbook():
    steps, source = reviewer.write_steps(ScriptedModel([STEPS]), ModelSettings(), STATE, "", Usage())
    assert steps and not source.startswith("template")
    md = reviewer.runbook_markdown(steps, source, STATE)
    assert "stg_olist__order_payments" in md


def test_a_model_failure_falls_back_to_the_template():
    steps, source = reviewer.write_steps(ScriptedModel([]), ModelSettings(), STATE, "", Usage())
    assert steps and source.startswith("template")


def test_data_changing_steps_are_dropped():
    bad = {"steps": [{"step": "Run DELETE FROM raw.olist_order_payments to clear duplicates.", "why": "x",
                      "confirm": "y"}]}
    steps, _ = reviewer.write_steps(ScriptedModel([bad]), ModelSettings(), STATE, "", Usage())
    assert all("DELETE" not in s.get("step", "").upper() for s in steps)


def test_the_card_is_built_from_the_state():
    card = build_card(STATE, "awaiting_human", {})
    assert card is not None
