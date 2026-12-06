"""Readable run-log blocks: the repair agent per attempt, the reviewer steps, the technical fix."""
import logging
import types

from saferesolve.agent.llm import Usage
from saferesolve import logblocks as B
from saferesolve.agent.investigate import Hypothesis, Investigation
from saferesolve.logblocks import DraftCapture

PLAN = {"english": ["Restore the reviewed SQL of stg_customers.", "Run its tests."],
        "steps": [{"action": "revert_model_sql", "params": {"model": "model.p.stg"}, "bullet": 1,
                   "post_check": {"check": "tests_pass_for_node"}},
                  {"action": "run_tests", "params": {}, "bullet": 2, "post_check": {"check": "tests_pass"}}],
        "verification": ["the not_null test passes"], "sandbox_note": ""}


def usage():
    u = Usage()
    u.calls = [{"agent": "repair", "input_tokens": 2259, "output_tokens": 210, "seconds": 12.1},
               {"agent": "repair_revise", "input_tokens": 2541, "output_tokens": 74, "seconds": 1.8},
               {"agent": "diagnosis", "input_tokens": 999, "output_tokens": 9, "seconds": 5.0}]
    return u


def test_the_repair_block_reads_top_to_bottom():
    ctx = types.SimpleNamespace(used_tokens=496, budget_tokens=5400,
                                items=[types.SimpleNamespace(section=s) for s in ("diagnosis", "menu", "schema")])
    inv = Investigation(hypotheses=[Hypothesis(1, "duplicates", status="confirmed")])
    text = B.repair_block(attempt=1, model_name="qwen2.5-coder:7b", usage=usage(),
                          diagnosis={"fault_class": "CODE", "root_node": "model.p.stg", "cause": "Wrong column."},
                          context=ctx, investigation=inv, drafts=["    first plan (gate dry-run: blocked)",
                                                                  "      blocked because: plan has 0 steps"],
                          plan=PLAN, policy={"allowed": False, "reasons": ["plan must end with a check"]},
                          status="escalated", reason="repair blocked by the policy gate")
    lines = text.splitlines()
    assert lines[0].startswith("==== REPAIR AGENT · attempt 1") and "2 call(s) · 4,800 in / 284 out" in lines[0]
    assert lines[-1] == "=" * B.W
    for want in ("Diagnosis       CODE · root model.p.stg", "496 / 5,400 tokens · diagnosis, menu, schema",
                 "cause 1 CONFIRMED: duplicates", "first plan (gate dry-run: blocked)",
                 "1. Restore the reviewed SQL of stg_customers.",
                 '1. revert_model_sql {"model": "model.p.stg"} · post-check tests_pass_for_node · impact '
                 'reversible_in_clone · for step 1', "1. the not_null test passes", "BLOCKED",
                 "- plan must end with a check", "escalated: repair blocked by the policy gate"):
        assert want in text, want


def test_the_steps_block():
    steps = B.steps_block([{"step": "Re-deliver the file.", "why": "E2: missing", "confirm": "file present"}],
                          "qwen2.5-coder:7b")
    assert "==== REVIEWER STEPS" in steps and "1.              Re-deliver the file." in steps


def test_draft_lines_are_held_for_the_block_and_other_lines_pass():
    cap = DraftCapture()
    rec = logging.LogRecord("saferesolve.run", logging.INFO, "repair_agent.py", 1, "    first plan", None, None,
                            func="_log_plan")
    other = logging.LogRecord("saferesolve.run", logging.INFO, "llm.py", 1, "model call", None, None, func="run_call")
    assert cap.filter(rec) is False and cap.filter(other) is True
    assert cap.take() == ["    first plan"] and cap.take() == []
