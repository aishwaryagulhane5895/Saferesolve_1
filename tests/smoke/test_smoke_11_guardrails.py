"""3.14 Guardrails: the runtime budgets load from harness.yml, the token budget blocks, the leak guard scrubs fault
ids and injector paths, and the hidden ground truth is not visible to the run."""
import os

from saferesolve.config import load_yaml
from saferesolve.detect.scrub import leaks, scrub
from saferesolve.guardrails import Budgets, check_tokens
from testkit import ROOT


def test_budgets_load_and_the_token_budget_blocks():
    b = Budgets.from_config(load_yaml("harness.yml") or {})
    assert b.repair_tokens > 0 and b.tool_calls_per_agent_run > 0
    assert check_tokens(b.repair_tokens - 1, b.repair_tokens, "repair").allowed
    assert not check_tokens(b.repair_tokens + 1, b.repair_tokens, "repair").allowed


def test_the_scrubber_removes_fault_ids_and_paths():
    text = "planted by DM-07 from .ground_truth/faults/DM-07.yml"
    assert leaks(text) and leaks(scrub(text)) == []


def test_the_ground_truth_is_masked_inside_the_run_container():
    gt = ROOT / ".ground_truth"
    if os.environ.get("SR_STATE_DIR"):                  # inside the sr1 container: a tmpfs mask, always empty
        assert not gt.exists() or not any(gt.iterdir())
