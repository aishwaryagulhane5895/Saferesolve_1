r"""Live checks against the real services, skipped unless SR_LIVE=1 (needs Ollama on the GPU and the Snowflake read key
in the container). Read-only: nothing is written to Snowflake and no incident is opened.

    .\scripts\test_integration.ps1 -Live      (sets SR_LIVE=1 inside the container)
"""
import json
import os
import urllib.request

import pytest

pytestmark = pytest.mark.live


def test_ollama_serves_both_models():
    from saferesolve.agent.models import load_config
    host = os.environ.get("OLLAMA_HOST", "http://localhost:11434").rstrip("/")
    if not host.startswith("http"):
        host = "http://" + host
    with urllib.request.urlopen(host + "/api/tags", timeout=10) as r:
        have = {m["name"] for m in json.load(r).get("models", [])}
    want = {v for v in (load_config().get("models") or {}).values() if isinstance(v, str)}
    assert want <= have, f"missing in Ollama: {sorted(want - have)}"


def test_one_real_model_call_returns_json():
    from saferesolve.agent.llm import Usage, run_call
    from saferesolve.agent.models import build_models, load_config
    from saferesolve.config import load_yaml
    client, settings = build_models(load_yaml("harness.yml") or {}, load_config())["repair"]
    out = run_call(client, [{"role": "user", "content": 'Reply with {"ok": true} only.'}], settings, Usage(),
                   "repair")
    assert out.get("ok") is True


def test_snowflake_lists_sealed_runs():
    from saferesolve.services import build_source
    src = build_source("snowflake")
    try:
        runs = src.list_runs(5)
    finally:
        src.close()
    assert runs and all("__" in r.archive for r in runs)
