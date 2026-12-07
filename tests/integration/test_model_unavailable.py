"""A model that cannot be reached or loaded (Ollama down, GPU out of memory) is an infrastructure error, not a result:
the model code records it, the diagnosis keeps the real reason, and the evaluation runner stops without writing a row
instead of scoring a fake UNKNOWN diagnosis."""
import importlib.util
import json

import pytest

from testkit import ARCHIVES, ROOT, STEPS, archive, isolate, run


class DownModel:
    """Fails like Ollama does when it cannot load the model."""

    def invoke(self, messages, settings, schema=None):
        raise RuntimeError("llama-server reported out-of-memory during startup: cudaMalloc failed: out of memory")


def down_main(monkeypatch):
    import saferesolve.agent.models as models
    from saferesolve.agent.llm import ScriptedModel

    def fake_build(harness, cfg):
        main = models.ModelSettings.from_config(harness)
        return {"main": (DownModel(), main), "repair": (ScriptedModel([STEPS]), models.repair_settings(main, cfg))}
    monkeypatch.setattr(models, "build_models", fake_build)


def test_an_unreachable_model_is_recorded_as_a_failure():
    from saferesolve.agent.llm import ModelSettings, ModelUnavailable, Usage, run_call
    usage = Usage()
    with pytest.raises(ModelUnavailable):
        run_call(DownModel(), [{"role": "user", "content": "hi"}], ModelSettings(model="m"), usage, "diagnosis")
    assert usage.failures and usage.failures[0]["agent"] == "diagnosis"
    assert "out of memory" in usage.totals()["failures"][0]["error"]


def test_a_wrong_answer_is_not_a_failure():
    from saferesolve.agent.llm import LLMError, ModelSettings, ScriptedModel, Usage, run_call
    usage = Usage()
    with pytest.raises(LLMError):
        run_call(ScriptedModel([]), [{"role": "user", "content": "hi"}], ModelSettings(model="m"), usage, "diagnosis")
    assert usage.failures == [] and "failures" not in usage.totals()


def test_the_diagnosis_keeps_the_model_error(tmp_path, monkeypatch):
    isolate(monkeypatch, tmp_path)
    down_main(monkeypatch)
    inc, out, _ = run(archive("SFBENCH_53"), tmp_path)
    folder = tmp_path / "incidents" / inc
    diag = json.loads((folder / "diagnosis.json").read_text(encoding="utf-8"))
    assert out["status"] == "escalated" and diag["invalid_reason"].startswith("model failed")
    assert json.loads((folder / "usage.json").read_text(encoding="utf-8"))["failures"]


def test_the_runner_stops_without_a_row_when_the_model_is_down(tmp_path, monkeypatch, capsys):
    for key in ("SR_STATE_DIR", "SR_LLM_SEED", "SR_LLM_TEMPERATURE"):
        monkeypatch.setenv(key, "")
    isolate(monkeypatch, tmp_path)
    archive("SFBENCH_53")
    down_main(monkeypatch)
    spec = importlib.util.spec_from_file_location("run_eval", ROOT / "evaluation" / "run_eval.py")
    runner = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(runner)
    args = ["--condition", "A", "--seed", "42", "--incidents", "SFBENCH_53",
            "--host", "local", "--root", str(ARCHIVES), "--out", str(tmp_path / "eval")]
    assert runner.main(args) == 2
    run_dir = tmp_path / "eval" / "custom" / "A" / "42"
    assert not (run_dir / "runs.jsonl").exists()                 # the rerun resumes at this incident
    assert not any((run_dir / "state" / "incidents").glob("INC-*"))   # reset, so it starts from the beginning
    printed = capsys.readouterr().out
    assert printed.count("model unavailable") == 2 and "no row written" in printed
