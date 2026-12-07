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
    assert lines[0].split(",")[-2:] == ["cause", "expected_cause"]


def test_a_label_file_without_classes_names_its_fields_only(tmp_path, capsys):
    s = scorer()
    (tmp_path / "labels.yml").write_text("SFB_02: {kind: x, secret_answer: y}\n", encoding="utf-8")
    with pytest.raises(SystemExit) as e:
        s.load_labels(tmp_path / "labels.yml")
    assert "kind, secret_answer" in str(e.value) and "y" not in str(e.value).split("fields are:")[1].split(".")[0]
