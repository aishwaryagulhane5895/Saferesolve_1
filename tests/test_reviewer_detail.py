"""Detailed repair steps (6 December): exact facts from the run, runbook.md, and memory read from decided cards."""
import json

from saferesolve.agent.llm import ModelSettings, ScriptedModel, Usage
from saferesolve.agent import reviewer

UID = "model.olist_dbt.stg_olist__order_payments"
RUN_SQL = ("select\n    try_cast(payment_installments as integer) as payment_installments,\n"
           "    try_cast(payment_amount as decimal(12, 2)) as payment_value\nfrom latest")
CODE = {UID: {"path": "models/staging/stg_olist__order_payments.sql", "raw_code": RUN_SQL}}
PLAN = {"steps": [{"action": "rename_column", "params": {"model": UID, "from": "payment_amount", "to": "payment_value"}},
                  {"action": "run_tests", "params": {"select": UID}}]}
EVIDENCE = [{"kind": "run", "content": "status=FAIL"},
            {"kind": "root", "content": "root_type=MODEL\nerror:\n\x1b[31mDatabase Error in model "
                                        "stg_olist__order_payments\n  000904 (42000): SQL compilation error: invalid "
                                        "identifier 'PAYMENT_AMOUNT'\x1b[0m"}]
STATE = {"incident_id": "INC-1ca0e350d410", "archive": "SFBENCH_52__X__FAIL", "status": "awaiting_human",
         "verdict": "PROPOSED", "repair": PLAN,
         "diagnosis": {"fault_class": "CODE", "root_node": UID, "cause": "uses payment_amount, not payment_value",
                       "cited_evidence": ["E2", "E3", "E8"]}}
STEPS = {"steps": [
    {"step": "In models/staging/stg_olist__order_payments.sql change `try_cast(payment_amount as decimal(12, 2))` to "
             "`try_cast(payment_value as decimal(12, 2))`.", "why": "E8: the run's SQL differs from the reviewed one.",
     "confirm": "The file reads payment_value.", "commands": ["git diff models/staging/stg_olist__order_payments.sql"]},
    {"step": "Rebuild the model and everything downstream.", "why": "E2: the model failed.",
     "confirm": "0 errors.", "commands": ["dbt build --select stg_olist__order_payments+"]},
    {"step": "Approve the card.", "why": "the fix is checked.", "confirm": "the card shows approved.",
     "commands": ['python -m saferesolve approve INC-1ca0e350d410 --reason "restores the column"']}]}


def test_exact_facts_give_the_file_the_line_before_and_after_and_the_commands():
    text = reviewer.exact_facts(PLAN, CODE, EVIDENCE, None, "INC-1ca0e350d410", UID)
    assert "Error in the run: Database Error in model stg_olist__order_payments" in text and "\x1b" not in text
    assert ("Change in models/staging/stg_olist__order_payments.sql: line `try_cast(payment_amount as decimal(12, 2)) "
            "as payment_value` -> `try_cast(payment_value as decimal(12, 2)) as payment_value`") in text
    assert "dbt build --select stg_olist__order_payments+" in text
    assert "dbt test --select stg_olist__order_payments+" in text
    assert "python -m saferesolve approve INC-1ca0e350d410 --reason" in text
    assert "EXACT FACTS" in reviewer.facts({"diagnosis": {}}, "", text)


def test_a_revert_shows_the_reviewed_line_and_an_escalation_names_the_failing_file(tmp_path):
    (tmp_path / "models" / "staging").mkdir(parents=True)
    (tmp_path / "models/staging/stg_olist__order_payments.sql").write_text(
        RUN_SQL.replace("payment_amount", "payment_value"), encoding="utf-8")
    text = reviewer.exact_facts({"steps": [{"action": "revert_model_sql", "params": {"model": UID}}]}, CODE, [],
                                tmp_path)
    assert ("line `try_cast(payment_amount as decimal(12, 2)) as payment_value` -> "
            "`try_cast(payment_value as decimal(12, 2)) as payment_value` (the reviewed version)") in text
    blocked = reviewer.exact_facts({}, CODE, EVIDENCE, None, "INC-x", UID)
    assert "The failing model's file: models/staging/stg_olist__order_payments.sql" in blocked


def test_only_safe_commands_are_kept_and_shown():
    steps = reviewer.clean([{"step": "Rename the column.", "why": "E8", "confirm": "it builds",
                             "commands": ["dbt build --select stg_x+", "rm -rf /", "snowsql -q 'select 1'",
                                          "git diff models/x.sql"]}])
    assert steps[0]["commands"] == ["dbt build --select stg_x+", "git diff models/x.sql"]
    md = reviewer.markdown(steps, "qwen2.5-coder:7b")
    assert "`dbt build --select stg_x+`" in md and "rm -rf" not in md
    from saferesolve.logblocks import steps_block
    assert "git diff models/x.sql" in steps_block(steps, "m")
    assert all(s["commands"] == [] for s in reviewer.template("CODE"))


def test_the_runbook_md_holds_the_technical_steps_and_nothing_ran():
    exact = reviewer.exact_facts(PLAN, CODE, EVIDENCE, None, "INC-1ca0e350d410", UID)
    md = reviewer.runbook_markdown(reviewer.clean(STEPS["steps"]), "qwen2.5-coder:7b", STATE, exact, "")
    for s in ("# Runbook · INC-1ca0e350d410", "Nothing here was executed", "class **CODE**", "## Approved plan",
              "`rename_column`", "## Exact facts", "payment_amount", "## Steps", "```bash",
              "dbt build --select stg_olist__order_payments+", "python -m saferesolve approve"):
        assert s in md, s


def _decided(root, inc, decision, cls="CODE", node=UID, reason="restores the reviewed column name", steps=None):
    (root / inc).mkdir(parents=True)
    card = {"incident_id": inc, "diagnosis": {"fault_class": cls, "root_node": node, "cause": "a renamed column"},
            "reviewer_steps": {"steps": steps or reviewer.clean(STEPS["steps"])}}
    if decision:
        card["decision"] = {"decision": decision, "approver": "aish", "reason": reason,
                            "decided_at": f"2026-12-06T1{len(list(root.iterdir()))}:00:00+00:00"}
    (root / inc / "card.json").write_text(json.dumps(card), encoding="utf-8")


def test_memory_reads_approved_and_rejected_cards_of_similar_incidents(tmp_path):
    _decided(tmp_path, "INC-ok", "approved")
    _decided(tmp_path, "INC-no", "rejected", reason="rewrote the whole model; only one line was wrong")
    _decided(tmp_path, "INC-data", "approved", cls="DATA")                   # another class: not similar
    _decided(tmp_path, "INC-open", None)                                    # not decided: not memory
    _decided(tmp_path, "INC-now", "approved")                               # the incident itself: excluded
    text = reviewer.memory_text(tmp_path, "CODE", UID, "INC-now")
    assert "[INC-ok · APPROVED by aish · reason: restores the reviewed column name" in text
    assert "REJECTED: DO NOT REPEAT" in text and "only one line was wrong" in text
    assert "INC-data" not in text and "INC-open" not in text and "INC-now" not in text
    assert "dbt build --select stg_olist__order_payments+" in text and "(same root)" in text
    assert reviewer.memory_text(tmp_path, "SYSTEM") == ""


def test_the_steps_prompt_carries_the_memory_and_the_card_writes_runbook_md(tmp_path, monkeypatch):
    model = ScriptedModel([STEPS])
    steps, src = reviewer.write_steps(model, ModelSettings(num_ctx=8192, num_predict=1024), STATE, "", Usage(),
                                      exact="Command: dbt build --select stg_olist__order_payments+",
                                      memory="[INC-ok · APPROVED by aish · reason: x]")
    prompt = model.seen[0][-1]["content"]
    assert "SIMILAR INCIDENTS A PERSON DECIDED" in prompt and "INC-ok" in prompt and "EXACT FACTS" in prompt
    assert len(steps) == 3 and steps[1]["commands"] == ["dbt build --select stg_olist__order_payments+"]
    # the card step: runbook.md next to the card
    import types
    from saferesolve.contracts import Diagnosis
    from saferesolve.services import CoreServices
    from saferesolve.store import IncidentStore
    from saferesolve.services_sr1 import Sr1Services
    inc = "INC-1ca0e350d410"
    _decided(tmp_path, "INC-ok", "approved")
    svc = object.__new__(Sr1Services)
    svc.store, svc.sandbox, svc.fixer = IncidentStore(tmp_path), None, None
    svc.reviewer_model = (ScriptedModel([STEPS]), ModelSettings(num_ctx=8192, num_predict=1024))
    d = Diagnosis(incident_id=inc, rule_id=None, fault_class="CODE", root_node=UID, cause="x.",
                  cited_evidence=["E8"], mode="AGENT", agreement=1, samples=1)
    ins = types.SimpleNamespace(model_code=CODE, evidence=types.SimpleNamespace(items=EVIDENCE))
    svc._ctx = {inc: {"diagnosis": d, "usage": Usage(), "incident": {"root_node": UID}, "inspection": ins}}

    def base_card(self, s):
        self.store.save(inc, "card.json", {"status": "awaiting_human"})
        self.store.save_text(inc, "card.md", "# Incident\n")
        return {"status": "awaiting_human"}
    monkeypatch.setattr(CoreServices, "build_card", base_card)
    svc.build_card({**STATE, "incident_id": inc})
    rb = svc.store.path(inc, "runbook.md").read_text(encoding="utf-8")
    assert "## Steps" in rb and "dbt build --select stg_olist__order_payments+" in rb
    assert "## Similar incidents a person decided" in rb and "INC-ok" in rb           # memory from the approved card
    assert "Technical runbook: runbook.md" in svc.store.path(inc, "card.md").read_text(encoding="utf-8")
    assert "line `try_cast(payment_amount" in rb                                       # exact facts from the run


def test_invented_commands_are_dropped_and_missing_details_are_sent_back_once():
    """Live (6 Dec): an invented 'dbt run-operation rename_column', no file/line, and no decision step."""
    assert reviewer.clean([{"step": "x", "why": "y", "confirm": "z", "commands": [
        "dbt run-operation rename_column --args '{}'", "dbt build --select a+", "git restore m.sql"]}])[0][
        "commands"] == ["dbt build --select a+"]                       # restore undoes an edit
    exact = reviewer.exact_facts(PLAN, CODE, EVIDENCE, None, "INC-1ca0e350d410", UID)
    vague = {"steps": [{"step": "Rename the column in the model.", "why": "E8", "confirm": "ok", "commands": []},
                       {"step": "Rebuild.", "why": "E2", "confirm": "ok",
                        "commands": ["dbt build --select stg_olist__order_payments+"]}]}
    probs = reviewer.gaps(reviewer.clean(vague["steps"]), exact)
    assert any("must name the file models/staging/stg_olist__order_payments.sql" in p for p in probs)
    assert any("decision step" in p for p in probs)
    good = {"steps": [dict(STEPS["steps"][0], step=STEPS["steps"][0]["step"] + " The line becomes "
                           "`try_cast(payment_value as decimal(12, 2)) as payment_value,`."), *STEPS["steps"][1:]]}
    model = ScriptedModel([vague, good])
    steps, src = reviewer.write_steps(model, ModelSettings(num_ctx=8192, num_predict=1024), STATE, "", Usage(),
                                      exact=exact)
    assert len(model.seen) == 2 and "must name the file" in model.seen[1][-1]["content"]
    assert reviewer.gaps(steps, exact) == [] and src == ModelSettings().model


def test_code_completes_what_the_model_still_leaves_out():
    """Live (6 Dec, after the send-back): no build-downstream step and no decision step; and git restore right after
    the edit, which would undo the fix."""
    exact = reviewer.exact_facts(PLAN, CODE, EVIDENCE, None, "INC-1ca0e350d410", UID)
    steps = reviewer.clean([{"step": "Edit models/staging/stg_olist__order_payments.sql: the line becomes "
                                     "`try_cast(payment_value as decimal(12, 2)) as payment_value,`.",
                             "why": "E8", "confirm": "payment_value",
                             "commands": ["git diff models/staging/stg_olist__order_payments.sql",
                                          "git restore models/staging/stg_olist__order_payments.sql"]}])
    assert steps[0]["commands"] == ["git diff models/staging/stg_olist__order_payments.sql"]   # restore dropped
    done = reviewer.complete(steps, exact)
    assert done[1]["commands"] == ["dbt build --select stg_olist__order_payments+"]
    assert done[-1]["commands"][0].startswith("python -m saferesolve approve INC-1ca0e350d410")
    assert all("Added by code" in s["why"] for s in done[1:]) and reviewer.gaps(done, exact) == []
    assert reviewer.complete(done, exact) == done                                   # nothing added twice


def test_code_inserts_the_exact_edit_when_the_model_does_not_name_it():
    """Live (6 Dec, third run): 'Change the column name ... in the model' with neither file nor line."""
    exact = reviewer.exact_facts(PLAN, CODE, EVIDENCE, None, "INC-1ca0e350d410", UID)
    vague = reviewer.clean([{"step": "Change the column name in the stg_olist__order_payments model.", "why": "E8",
                             "confirm": "ok", "commands": []}])
    done = reviewer.complete(vague, exact)
    assert done[0]["step"] == ("Edit models/staging/stg_olist__order_payments.sql: change the line "
                               "`try_cast(payment_amount as decimal(12, 2)) as payment_value` to "
                               "`try_cast(payment_value as decimal(12, 2)) as payment_value`.")
    assert done[0]["commands"] == ["git diff models/staging/stg_olist__order_payments.sql"]
    assert reviewer.gaps(done, exact) == [] and reviewer.complete(done, exact) == done
