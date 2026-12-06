"""evaluation/run_eval.py, offline: condition A over local archives with scripted models writes a manifest and one
row per incident into its own folder, and a rerun resumes instead of running again."""
import importlib.util
import json

from testkit import ARCHIVES, DIAGNOSIS, LOOK, PLAN, ROOT, STEPS, repair_budget


def load_runner():
    spec = importlib.util.spec_from_file_location("run_eval", ROOT / "evaluation" / "run_eval.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_condition_a_writes_one_row_per_incident_and_resumes(tmp_path, offline, monkeypatch, capsys):
    for key in ("SR_STATE_DIR", "SR_LLM_SEED", "SR_LLM_TEMPERATURE"):      # restored after the test
        monkeypatch.setenv(key, "")
    offline([DIAGNOSIS], [LOOK, PLAN, STEPS, STEPS])
    repair_budget(monkeypatch, 50000)
    args = ["--condition", "A", "--seed", "43", "--incidents", "SFBENCH_53,SFBENCH_58,SFBENCH_99",
            "--host", "local", "--root", str(ARCHIVES), "--out", str(tmp_path / "eval")]
    assert load_runner().main(args) == 0
    run_dir = tmp_path / "eval" / "A" / "43"
    manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["seed"] == 43 and manifest["settings"]["seed"] == 43 and manifest["investigation"] is True
    assert manifest["settings"]["temperature"] == [0.2, 0.2]
    rows = {r["incident"]: r for r in map(json.loads, (run_dir / "runs.jsonl").read_text().splitlines())}
    a = rows["SFBENCH_53"]
    assert a["status"] == "awaiting_human" and a["fault_class"] == "CODE" and a["inv_method"] == "code"
    assert a["plan_actions"] == ["revert_model_sql", "run_tests"] and a["gate_allowed"] is True
    assert a["health"] == "UNHEALTHY" and "diagnose" in a["path"] and a["seed"] == 43
    assert (run_dir / "state" / "incidents" / a["inc_id"] / "card.json").is_file()
    assert rows["SFBENCH_58"]["status"] != "awaiting_human" and rows["SFBENCH_58"]["fault_class"] is None
    assert "no run starts with" in rows["SFBENCH_99"]["error"]

    assert load_runner().main(args) == 0                                     # rerun: resumes, adds nothing
    assert len((run_dir / "runs.jsonl").read_text().splitlines()) == 3
    assert "already in runs.jsonl, skipped" in capsys.readouterr().out
