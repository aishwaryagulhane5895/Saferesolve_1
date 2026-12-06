"""The whole run, offline: detect -> context -> Diagnosis agent -> validator -> investigation -> Repair agent ->
policy gate -> card and runbook -> a person's decision -> lesson memory, on the local SFBENCH_53 archive (a CODE
fault: stg_olist__order_payments lost payment_sequential from payment_key, so the unique test fails).
Models are scripted; nothing connects to Ollama or Snowflake."""
import pytest

from testkit import DIAGNOSIS, LOOK, PLAN, STEPS, STG, archive, repair_budget, run


@pytest.fixture
def proposed(tmp_path, offline, monkeypatch):
    """SFBENCH_53 run to the end with a correct diagnosis and a menu plan."""
    offline([DIAGNOSIS], [LOOK, PLAN, STEPS, STEPS])
    repair_budget(monkeypatch, 50000)
    return run(archive("SFBENCH_53"), tmp_path)


def test_a_code_fault_ends_with_a_proposed_plan_on_the_card(proposed):
    inc, out, services = proposed
    assert out["status"] == "awaiting_human", out.get("reason")
    assert out["verdict"] == "PROPOSED"
    card = services.store.load(inc, "card.json")
    assert card["diagnosis"]["fault_class"] == "CODE" and card["diagnosis"]["root_node"] == STG
    assert [s["action"] for s in card["trials"][-1]["plan"]["steps"]] == ["revert_model_sql", "run_tests"]
    assert services.store.path(inc, "card.md").exists()


def test_the_code_fault_is_confirmed_by_the_diff_without_a_clone(proposed):
    inc, _, services = proposed
    inv = services.store.load(inc, "investigation.json")
    assert inv["confirmed_rank"] is not None
    assert any(h.get("method") == "code" for h in inv["hypotheses"]), inv["hypotheses"]


def test_approving_the_card_writes_a_lesson_and_a_reject_revokes_it(proposed, capsys):
    from saferesolve.decide import main as decide
    from saferesolve.memory.store import MemoryStore
    inc, _, _ = proposed
    assert decide([inc, "--reason", "restores the reviewed payment_key", "--approver", "tester"], "approved") == 0
    mem = MemoryStore.default()
    assert [r[0] for r in mem.con.execute("select status from lessons")] == ["active"]
    assert decide([inc, "--reason", "on second look this is the wrong model", "--approver", "tester"], "rejected") == 0
    assert [r[0] for r in mem.con.execute("select status from lessons")] == ["revoked"]
    assert "replaces the earlier decision" in capsys.readouterr().out


def test_a_wrong_diagnosis_is_stopped_by_the_validator(tmp_path, offline, monkeypatch):
    """A root node that is not in the run fails validation (after one correction round): escalated, no plan."""
    bad = {"final": dict(DIAGNOSIS["final"], root_node="model.olist_dbt.no_such_model")}
    offline([bad, bad], [STEPS, STEPS])
    inc, out, services = run(archive("SFBENCH_53"), tmp_path)
    assert out["status"] == "escalated"
    assert not services.store.load(inc, "card.json").get("trials")


def test_the_repair_token_budget_escalates_and_writes_budget_json(tmp_path, offline, monkeypatch):
    offline([DIAGNOSIS], [LOOK, PLAN, STEPS, STEPS])
    repair_budget(monkeypatch, 500)
    inc, out, services = run(archive("SFBENCH_53"), tmp_path)
    assert out["status"] == "escalated" and "token budget" in out["reason"]
    assert services.store.load(inc, "budget.json")


def test_a_passing_run_opens_no_incident(tmp_path, offline):
    offline([], [])
    _, out, _ = run(archive("SFBENCH_58"), tmp_path)
    assert out["status"] != "awaiting_human"
