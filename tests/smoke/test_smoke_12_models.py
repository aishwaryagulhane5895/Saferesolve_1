"""3.15 Models: every call goes through run_call (fit, invoke, stop check, parse one JSON object, retry once, bill
usage). The model settings come from harness.yml and sr1.yml."""
import pytest

from saferesolve.agent.llm import ModelSettings, ScriptedModel, Usage, run_call
from saferesolve.agent.models import load_config, repair_settings
from saferesolve.config import load_yaml

ASK = [{"role": "user", "content": 'Reply with {"ok": true}.'}]


def test_one_call_parses_json_and_bills_usage():
    usage = Usage()
    assert run_call(ScriptedModel(['{"ok": true}']), ASK, ModelSettings(), usage, "repair") == {"ok": True}
    assert usage.tokens("repair") > 0


def test_a_bad_answer_is_retried_once_then_fails():
    assert run_call(ScriptedModel(["not json", '{"ok": true}']), ASK, ModelSettings(), Usage(), "x") == {"ok": True}
    with pytest.raises(Exception):
        run_call(ScriptedModel(["not json", "still not json"]), ASK, ModelSettings(), Usage(), "x")


def test_both_models_are_configured():
    main = ModelSettings.from_config(load_yaml("harness.yml") or {})
    rep = repair_settings(main, load_config())
    assert main.model and rep.model and main.model != rep.model
