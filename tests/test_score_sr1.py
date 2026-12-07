"""The scorer on made-up labels and runs (never the real ground truth): outcomes, failed component, metrics,
always-escalate baseline, paired comparison with A, and the three output files."""
import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
LABELS = """
incidents:
  SFB_01: {clean: true}
  SFB_02: {fault_class: SOURCE, root_node: raw.olist_order_items, needs_person: true, cause: Extra discount column in the items file}
  SFB_03: {fault_class: CODE, root_node: stg_olist__order_payments, acceptable_actions: [revert_model_sql]}
  SFB_04: {fault_class: DATA, root_node: fct_orders, acceptable_actions: [dedupe_batch, rerun_model]}
"""


def scorer():
    spec = importlib.util.spec_from_file_location("score_sr1", ROOT / "evaluation" / "score_sr1.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def row(inc, status, cls=None, root=None, actions=(), **kw):
    return {"incident": inc, "status": status, "fault_class": cls, "root_node": root, "plan_actions": list(actions),
            "git": "abc123", **kw}


A = [row("SFBENCH_01", "closed_healthy"),
     row("SFBENCH_02", "escalated", "SOURCE", "source.olist_dbt.olist.olist_order_items", diag_valid=True,
         cause="The items file has an undeclared column discount."),
     row("SFBENCH_03", "awaiting_human", "CODE", "model.olist_dbt.stg_olist__order_payments",
         ["revert_model_sql", "run_tests"]),
     row("SFBENCH_04", "escalated", "DATA", "model.olist_dbt.fct_orders", inv_ran=True,
         inv_statuses=["not_confirmed"], inv_confirmed=False)]
B = [row("SFBENCH_01", "escalated", "DATA", "x"),
     row("SFBENCH_02", "escalated", "DATA", "raw.olist_order_items"),
     row("SFBENCH_03", "awaiting_human", "CODE", "stg_olist__order_payments", ["full_refresh"]),
     row("SFBENCH_04", "awaiting_human", "DATA", "fct_orders", ["dedupe_batch", "run_tests"])]


def write(tmp_path, cond, seed, rows):
    d = tmp_path / "eval" / "dev" / cond / str(seed)
    d.mkdir(parents=True)
    (d / "runs.jsonl").write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")


def test_each_run_gets_the_right_outcome_and_component():
    s = scorer()
    labels = {s.incident_key(k): s.label_from(v) for k, v in __import__("yaml").safe_load(LABELS)["incidents"].items()}
    got = [s.score_run(r, labels[r["incident"]]) for r in A]
    assert got == [("correct_close", ""), ("correct_escalation", ""), ("correct_diagnosis_good_plan", ""),
                   ("unneeded_escalation", "investigation")]
    got = [s.score_run(r, labels[r["incident"]]) for r in B]
    assert got == [("false_alarm", "detect"), ("wrong_diagnosis", "diagnosis"),
                   ("correct_diagnosis_wrong_plan", "repair"), ("correct_diagnosis_good_plan", "")]
    assert s.score_run({"incident": "SFBENCH_03", "error": "Ollama down"}, labels["SFBENCH_03"])[0] == "run_error"


def test_incident_names_and_roots_are_normalised():
    s = scorer()
    assert s.incident_key("SFB_5") == s.incident_key("SFBENCH_05__2026T__FAIL") == "SFBENCH_05"
    assert s.short("source.olist_dbt.olist.olist_order_items") == s.short("raw.olist_order_items") == "olist_order_items"


def test_the_report_has_metrics_baseline_and_paired_deltas(tmp_path):
    s = scorer()
    (tmp_path / "labels.yml").write_text(LABELS, encoding="utf-8")
    for seed in (42, 43):
        write(tmp_path, "A", seed, A)
        write(tmp_path, "B", seed, B)
    assert s.main(["--eval-dir", str(tmp_path / "eval"), "--labels", str(tmp_path / "labels.yml"),
                   "--split", "all", "--out", str(tmp_path / "out")]) == 0
    m = json.loads((tmp_path / "out" / "metrics.json").read_text(encoding="utf-8"))
    a, b = m["conditions"]["A"], m["conditions"]["B"]
    assert a["success_rate"] == 0.75 and b["success_rate"] == 0.25
    assert a["class_accuracy"] == 1.0 and b["class_accuracy"] == pytest.approx(0.667, abs=0.001)
    assert a["detection_precision"] == 1.0 and b["detection_precision"] == 0.75
    assert a["consistency"] == 1.0 and a["failed_component"] == {"investigation": 2}
    assert m["baseline"]["success_rate"] == 0.25                       # only SFB_02 is a correct escalation
    p = m["paired"]["B vs A"]
    assert (p["pairs"], p["wins"], p["losses"], p["ties"]) == (8, 2, 6, 0)
    assert p["delta_success"] == -0.5
    lines = (tmp_path / "out" / "outcomes.csv").read_text(encoding="utf-8").splitlines()
    assert len(lines) == 17 and lines[0].startswith("condition,seed,incident,outcome")
    md = (tmp_path / "out" / "report.md").read_text(encoding="utf-8")
    assert "| A | 8 | 75% |" in md and "| B vs A | 8 | 2 | 6 | 0 |" in md and "always-escalate" in md
    assert "## Diagnoses: SafeResolve against the expected answer" in md
    assert "| SFBENCH_02 | A | 42 | SOURCE · olist_order_items | SOURCE · olist_order_items | – | correct_escalation |" in md
    assert "| SFBENCH_02 | B | 42 | DATA · olist_order_items | SOURCE · olist_order_items | – | wrong_diagnosis |" in md
    assert "| SFBENCH_01 | A | 42 | closed healthy | clean day | – | correct_close |" in md
    assert lines[0].split(",")[8:10] == ["expected_class", "expected_root"]
    assert len(m["diagnoses"]) == 16
    assert "## Causes: SafeResolve's diagnosis against the ground truth" in md
    assert "- **Ground truth:** SOURCE · olist_order_items: Extra discount column in the items file" in md
    assert ("- **A · seed 42** (correct_escalation): SOURCE · olist_order_items: The items file has an undeclared "
            "column discount.") in md
    assert lines[0].split(",")[-3:] == ["cause", "expected_cause", "planted_change"]


def test_a_label_file_without_classes_names_its_fields_only(tmp_path, capsys):
    s = scorer()
    (tmp_path / "labels.yml").write_text("SFB_02: {kind: x, secret_answer: y}\n", encoding="utf-8")
    with pytest.raises(SystemExit) as e:
        s.load_labels(tmp_path / "labels.yml")
    assert "kind, secret_answer" in str(e.value) and "y" not in str(e.value).split("fields are:")[1].split(".")[0]


def test_a_nested_or_named_description_is_found_and_fields_list_names_only(tmp_path, capsys):
    s = scorer()
    (tmp_path / "labels.yml").write_text(
        "SFB_03:\n  fault_class: CODE\n  root_node: dim_date\n  fault: {kind: macro, text_of_fault: Month times ten}\n"
        "SFB_04:\n  fault_class: DATA\n  root_node: x\n  details: Prices halved\n", encoding="utf-8")
    labels = s.load_labels(tmp_path / "labels.yml")
    assert labels["SFBENCH_04"]["cause"] == "Prices halved"                 # a known name at the top level
    assert labels["SFBENCH_03"]["cause"] == ""                              # unknown nested name: not guessed
    s.CAUSE_FIELD = "fault.text_of_fault"                                   # --cause-field
    try:
        assert s.load_labels(tmp_path / "labels.yml")["SFBENCH_03"]["cause"] == "Month times ten"
    finally:
        s.CAUSE_FIELD = None
    assert s.main(["--labels", str(tmp_path / "labels.yml"), "--fields"]) == 0
    out = capsys.readouterr().out
    assert "fault.text_of_fault  (str)" in out and "Month times ten" not in out and "Prices halved" not in out


def test_the_planted_code_edit_is_shown_as_the_ground_truth(tmp_path):
    s = scorer()
    (tmp_path / "labels.yml").write_text(
        "SFB_09:\n  fault_class: CODE\n  root_node: fct_order_items\n"
        "  fault:\n    kind: code_edit\n    file: models/core/fct_order_items.sql\n"
        "    find: \"    group by order_id\"\n    replace: \"    group by order_id, product_id\"\n"
        "SFB_10:\n  fault_class: SOURCE\n  root_node: raw.olist_order_items\n"
        "  changes: [{kind: add_column, table: order_items, name: discount, value: '0'}]\n", encoding="utf-8")
    labels = s.load_labels(tmp_path / "labels.yml")
    assert labels["SFBENCH_09"]["planted"] == (
        "code_edit in models/core/fct_order_items.sql: `group by order_id` -> `group by order_id, product_id`")
    assert labels["SFBENCH_10"]["planted"] == "add_column in order_items (name=discount, value=0)"
    write(tmp_path, "A", 42, [row("SFBENCH_09", "escalated", "CODE", "fct_order_items")])
    assert s.main(["--eval-dir", str(tmp_path / "eval"), "--labels", str(tmp_path / "labels.yml"), "--split", "all",
                   "--out", str(tmp_path / "out")]) == 0
    md = (tmp_path / "out" / "report.md").read_text(encoding="utf-8")
    assert ("- **Planted change:** code_edit in models/core/fct_order_items.sql: `group by order_id` -> "
            "`group by order_id, product_id`") in md
    assert "## Ground truth per incident" in md
    assert ("| SFBENCH_09 | CODE · fct_order_items | code_edit in models/core/fct_order_items.sql: `group by order_id` "
            "-> `group by order_id, product_id` |") in md
    head = (tmp_path / "out" / "outcomes.csv").read_text(encoding="utf-8").splitlines()[0]
    assert head.endswith("expected_cause,planted_change")


def test_the_planted_change_is_read_from_the_fault_file_the_label_names(tmp_path, capsys):
    s = scorer()
    (tmp_path / "faults").mkdir()
    (tmp_path / "faults" / "FX-CODE-09.yml").write_text(
        "id: FX-CODE-09\nkind: code_edit\nfile: models/core/fct_order_items.sql\n"
        "find: \"    group by order_id\"\nreplace: \"    group by order_id, product_id\"\n"
        "description: Order items grouped by order only\n", encoding="utf-8")
    (tmp_path / "faults" / "other.yml").write_text(
        "pipeline: SFBENCH_10\nkind: drop_file\ntable: order_items\n", encoding="utf-8")
    (tmp_path / "labels.yml").write_text(
        "SFB_09: {fault_class: CODE, root_node: fct_order_items, fault: FX-CODE-09}\n"
        "SFB_10: {fault_class: SOURCE, root_node: raw.olist_order_items}\n", encoding="utf-8")
    labels = s.load_labels(tmp_path / "labels.yml")
    assert labels["SFBENCH_09"]["planted"] == (
        "code_edit in models/core/fct_order_items.sql: `group by order_id` -> `group by order_id, product_id`")
    assert labels["SFBENCH_09"]["cause"] == "Order items grouped by order only"      # taken from the fault file
    assert labels["SFBENCH_10"]["planted"] == "drop_file in order_items"             # matched by its incident
    assert s.main(["--labels", str(tmp_path / "labels.yml"), "--fields"]) == 0
    out = capsys.readouterr().out
    assert "fault files found beside it: 2" in out and "find  (str)" in out and "group by" not in out


def test_labels_are_joined_to_fault_files_through_an_incident_list(tmp_path):
    s = scorer()
    (tmp_path / "faults").mkdir()
    (tmp_path / "faults" / "FC-CODE-03.yml").write_text(
        "id: FC-CODE-03\nkind: code_edit\nfile: models/core/fct_order_items.sql\n"
        "find: \"    group by order_id\"\nreplace: \"    group by order_id, product_id\"\n"
        "description: Items are grouped by order only, so products merge\n", encoding="utf-8")
    (tmp_path / "snowflake").mkdir()
    (tmp_path / "snowflake" / "index.yml").write_text(
        "incidents:\n  SFBENCH_09: {fault: FC-CODE-03, expected_class: CODE}\n", encoding="utf-8")
    (tmp_path / "labels.yml").write_text(
        "SFB_09: {fault_class: CODE, root_node: fct_order_items, review_notes: ok}\n", encoding="utf-8")
    lab = s.load_labels(tmp_path / "labels.yml")["SFBENCH_09"]
    assert lab["planted"] == (
        "code_edit in models/core/fct_order_items.sql: `group by order_id` -> `group by order_id, product_id`")
    assert lab["cause"] == "Items are grouped by order only, so products merge"


def test_a_single_demo_incident_is_scored_against_the_demo_index(tmp_path):
    """eval_demo.ps1: runs in eval/custom, answers from a demo index.yml ({incidents: {SFBENCH_nn: {fault, ...}}}) and
    its fault files. The demo labels give no acceptable actions, so the plan is shown but not judged."""
    s = scorer()
    gt = tmp_path / "gt"
    (gt / "faults").mkdir(parents=True)
    (gt / "faults" / "DM-CODE-01.yml").write_text(
        "id: DM-CODE-01\nkind: code_edit\nfile: models/staging/stg_olist__order_payments.sql\n"
        "find: \"md5(order_id || '-' || payment_sequential)\"\nreplace: \"md5(order_id)\"\n", encoding="utf-8")
    (gt / "index.yml").write_text(
        "incidents:\n  SFBENCH_53: {fault: DM-CODE-01, expected_class: CODE, kind: code_edit,\n"
        "               description: payment_key loses payment_sequential so split payments share a key}\n",
        encoding="utf-8")
    d = tmp_path / "eval" / "custom" / "A" / "42"
    d.mkdir(parents=True)
    (d / "runs.jsonl").write_text(json.dumps(row(
        "SFBENCH_53", "awaiting_human", "CODE", "model.olist_dbt.stg_olist__order_payments",
        ["revert_model_sql", "run_tests"], cause="payment_key no longer includes payment_sequential.")) + "\n",
        encoding="utf-8")
    assert s.main(["--eval-dir", str(tmp_path / "eval"), "--labels", str(gt / "index.yml"), "--split", "custom",
                   "--out", str(tmp_path / "out")]) == 0
    md = (tmp_path / "out" / "report.md").read_text(encoding="utf-8")
    assert "| SFBENCH_53 | A | 42 | CODE · stg_olist__order_payments | CODE · any root |" in md
    assert "correct_diagnosis_plan_unscored" in md
    assert ("code_edit in models/staging/stg_olist__order_payments.sql: `md5(order_id || '-' || payment_sequential)` "
            "-> `md5(order_id)`") in md
    assert "payment_key loses payment_sequential so split payments share a key" in md
