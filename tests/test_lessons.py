"""Shared lesson memory: every approved run writes one general lesson; similar later incidents get it as context."""
import json
import sqlite3

from saferesolve.context.contracts import ContextRequest
from saferesolve.memory.lessons import LessonProvider, lesson_from, record_lesson, similar
from saferesolve.memory.store import MemoryStore
from saferesolve.memory.writer import MemoryWriter, Outcome

STG = "model.olist_dbt.stg_olist__order_payments"
INC = {"incident_id": "INC-aaaaaaaaaaaa", "incident_kind": "FAILURE", "test_kind": "unique", "root_node": STG,
       "symptoms": ["unique_stg_olist__order_payments_payment_key failed: 312 duplicate payment_key"]}
DIAG = {"fault_class": "CODE", "root_node": STG,
        "cause": "payment_key no longer includes payment_sequential, so split payments share a key (SFBENCH_53, "
                 "2026-11-23)"}
PLAN = {"repair_hash": "h1", "steps": [{"action": "revert_model_sql", "params": {"model": STG}},
                                       {"action": "run_tests", "params": {"select": STG}}]}


def con():
    return sqlite3.connect(":memory:")


def test_only_an_approved_run_writes_a_lesson():
    c = con()
    for outcome in ("rejected", "escalated", "awaiting_human"):
        assert record_lesson(c, INC, DIAG, PLAN, outcome, "x") == ""
    assert record_lesson(c, INC, DIAG, {"steps": []}, "approved", "x") == ""      # nothing to follow
    lid = record_lesson(c, INC, DIAG, PLAN, "approved", "restores the reviewed key")
    assert lid and c.execute("select count(*) from lessons").fetchone()[0] == 1
    assert record_lesson(c, INC, DIAG, PLAN, "approved", "again") == lid             # one lesson per incident
    assert c.execute("select count(*) from lessons").fetchone()[0] == 1


def test_a_lesson_is_general_no_incident_ids_or_dates():
    text = lesson_from(INC, DIAG, PLAN, "approved", "ok for INC-aaaaaaaaaaaa on 2026-11-23")["text"]
    assert "SFBENCH_53" not in text and "INC-aaaa" not in text and "2026-11-23" not in text
    assert "[CODE] FAILURE · unique test on a staging model (stg_olist__order_payments)" in text
    assert 'revert_model_sql {"model": "stg_olist__order_payments"}' in text and "APPROVED" in text


def test_a_similar_incident_gets_the_lesson_but_the_same_incident_never_does():
    c = con()
    record_lesson(c, INC, DIAG, PLAN, "approved", "restores the reviewed key")
    other = dict(INC, incident_id="INC-bbbbbbbbbbbb")                                  # same kind, another day
    got = similar(c, other, {"fault_class": "CODE", "root_node": STG, "cause": "duplicate payment_key"})
    assert len(got) == 1 and got[0]["score"] >= 7
    assert similar(c, INC, DIAG) == []                                                 # its own approval: never
    assert similar(c, other, {"fault_class": "SOURCE", "root_node": STG, "cause": "x"}) == []   # other class
    near = {"incident_id": "INC-cccccccccccc", "incident_kind": "FAILURE", "test_kind": "unique",
            "root_node": "model.olist_dbt.stg_olist__orders"}                          # another staging model
    assert similar(c, near, {"fault_class": "CODE", "root_node": near["root_node"], "cause": "duplicate order key"})
    far = {"incident_id": "INC-dddddddddddd", "incident_kind": "ANOMALY", "root_node": "model.olist_dbt.mart_gmv"}
    assert similar(c, far, {"fault_class": "CODE", "root_node": far["root_node"], "cause": "gmv drop"}) == []


def test_both_agents_get_the_lessons_as_context():
    store = MemoryStore(":memory:")
    record_lesson(store.con, INC, DIAG, PLAN, "approved", "restores the reviewed key")
    other = dict(INC, incident_id="INC-bbbbbbbbbbbb")
    p = LessonProvider(store)
    diag = p.provide(ContextRequest(agent="diagnosis", incident=other))
    rep = p.provide(ContextRequest(agent="repair", incident=other, diagnosis=DIAG))
    assert diag and rep and "SIMILAR past incidents" in rep[0].text and rep[0].untrusted and not rep[0].citable
    assert p.provide(ContextRequest(agent="repair", incident=INC, diagnosis=DIAG)) == []


def test_approving_a_proposed_plan_writes_the_lesson_rejecting_does_not():
    store = MemoryStore(":memory:")
    w = MemoryWriter(store)
    trials = [{"attempt": 1, "plan": PLAN, "verdict": "PROPOSED", "checks": {}}]
    done = w.record(Outcome(INC, DIAG, trials, "approved", "me", "restores the reviewed key", "h1"))
    assert done.get("lesson")
    other = dict(INC, incident_id="INC-eeeeeeeeeeee")
    assert not w.record(Outcome(other, DIAG, trials, "rejected", "me", "wrong fix", "h1")).get("lesson")
    rows = [tuple(r) for r in store.con.execute("select source_incident, actions from lessons").fetchall()]
    assert rows == [("INC-aaaaaaaaaaaa", json.dumps(["revert_model_sql", "run_tests"]))]


def test_approve_writes_the_lesson_automatically_and_a_similar_run_reads_it(tmp_path, monkeypatch, capsys):
    """End to end: `python -m saferesolve approve` on a card awaiting a person writes the lesson in the same step
    (no extra command); the next similar incident's Repair agent context contains it; a rejection writes none."""
    import saferesolve.config as config
    from saferesolve.decide import main as decide
    from saferesolve.store import IncidentStore
    monkeypatch.setattr(config, "STATE_DIR", tmp_path)
    store = IncidentStore(tmp_path / "incidents")
    card = {"incident_id": INC["incident_id"], "status": "awaiting_human", "verdict": "PROPOSED", "incident": INC,
            "diagnosis": DIAG, "trials": [{"attempt": 1, "plan": PLAN, "verdict": "PROPOSED"}]}
    store.save(INC["incident_id"], "card.json", card)
    assert decide([INC["incident_id"], "--reason", "restores the reviewed key", "--approver", "me"], "approved") == 0
    out = capsys.readouterr().out
    assert "written to the shared lesson memory" in out and "Fix a person APPROVED" in out
    saved = store.load(INC["incident_id"], "card.json")
    assert saved["decision"]["lesson_id"].startswith("LS-")

    mem = MemoryStore.default()
    assert mem.con.execute("select count(*) from lessons").fetchone()[0] == 1
    later = dict(INC, incident_id="INC-ffffffffffff")                     # a similar incident, another day
    items = LessonProvider(mem).provide(ContextRequest(agent="repair", incident=later, diagnosis=DIAG))
    assert items and "revert_model_sql" in items[0].text

    other = dict(INC, incident_id="INC-999999999999")
    store.save(other["incident_id"], "card.json", dict(card, incident_id=other["incident_id"], incident=other))
    assert decide([other["incident_id"], "--reason", "wrong fix for this case", "--approver", "me"], "rejected") == 0
    assert mem.con.execute("select count(*) from lessons").fetchone()[0] == 1   # rejection: no lesson


def test_the_latest_decision_wins_and_the_card_keeps_the_history(tmp_path, monkeypatch, capsys):
    """approve -> reject -> approve on the same incident: each flip revokes what the earlier decision put in memory
    (kept, never shown to the agents); the card and card.md keep every decision with its approver."""
    import saferesolve.config as config
    from saferesolve.decide import main as decide
    from saferesolve.store import IncidentStore
    monkeypatch.setattr(config, "STATE_DIR", tmp_path)
    store = IncidentStore(tmp_path / "incidents")
    i = INC["incident_id"]
    store.save(i, "card.json", {"incident_id": i, "status": "awaiting_human", "verdict": "PROPOSED", "incident": INC,
                                "diagnosis": DIAG, "trials": [{"attempt": 1, "plan": PLAN, "verdict": "PROPOSED"}]})
    store.save_text(i, "card.md", "# Incident card\n\n## Diagnosis\nx\n")
    mem = MemoryStore.default()
    later = dict(INC, incident_id="INC-ffffffffffff")

    def shown():                                   # what a similar later incident's Repair agent is given
        return LessonProvider(mem).provide(ContextRequest(agent="repair", incident=later, diagnosis=DIAG))

    def status(table, where):
        return [r[0] for r in mem.con.execute(f"select status from {table} where {where}").fetchall()]

    assert decide([i, "--reason", "restores the reviewed key", "--approver", "asha"], "approved") == 0
    assert shown() and status("lessons", "1=1") == ["active"]

    assert decide([i, "--reason", "on second look this hides the real bug", "--approver", "ravi"], "rejected") == 0
    out = capsys.readouterr().out
    assert "replaces the earlier decision: approved by asha" in out
    assert shown() == [] and status("lessons", "1=1") == ["revoked"]                # kept, never shown
    assert status("episodes", "decision = 'approved'") == ["revoked"]
    assert status("episodes", "decision = 'rejected'") == ["active"]
    neg = mem.search_resolutions("CODE")
    assert [e.decision for e in neg] == ["rejected"]                                   # only the rejection is shown

    assert decide([i, "--reason", "confirmed with the data owner", "--approver", "asha"], "approved") == 0
    assert shown() and status("lessons", "1=1") == ["active"]                          # active again
    assert status("episodes", "decision = 'rejected'") == ["revoked"]
    assert [e.decision for e in mem.search_resolutions("CODE")] == ["approved"]

    card = store.load(i, "card.json")
    assert [(d["decision"], d["approver"]) for d in card["decisions"]] == [
        ("approved", "asha"), ("rejected", "ravi"), ("approved", "asha")]
    assert card["decision"]["approver"] == "asha" and card["decision"]["decision"] == "approved"
    md = store.path(i, "card.md").read_text(encoding="utf-8")
    assert md.count("## Decisions (latest decision wins)") == 1 and "| 2 | rejected | ravi |" in md
    assert "| 3 | approved **(current)** | asha |" in md and "## Diagnosis" in md


def test_the_lessons_section_is_in_both_agents_context_config():
    from saferesolve.config import load_yaml
    cfg = load_yaml("context.yml")
    assert "lessons" in cfg["diagnosis"]["sections"] and "lessons" in cfg["repair"]["sections"]
