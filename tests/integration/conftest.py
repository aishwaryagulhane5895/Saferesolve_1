"""Integration fixtures: the real graph (build_graph_sr1) on the local run archives in data/sf_bench/archive, with
scripted models in place of Ollama and no Snowflake connection. State goes to a temporary folder, never to state/."""
import pytest

from testkit import isolate, script_models


@pytest.fixture
def offline(tmp_path, monkeypatch):
    """Isolated state; returns set_models(diagnosis_answers, repair_answers) -> the two ScriptedModel objects."""
    isolate(monkeypatch, tmp_path)
    return lambda diagnosis_answers, repair_answers: script_models(monkeypatch, diagnosis_answers, repair_answers)
