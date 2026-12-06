"""Smoke fixtures: one Detect pass over the local SFBENCH_53 archive, shared by every component's smoke test (it is
the input each component gets in a real run). Offline: scripted models, no Snowflake, state in a temporary folder."""
import types

import pytest

from testkit import archive, build, isolate, script_models


@pytest.fixture(scope="session")
def sfb53(tmp_path_factory):
    """SimpleNamespace(svc, s, inspection, incident, inputs, state): Detect's output for SFBENCH_53, as the graph's
    later nodes receive it."""
    name = archive("SFBENCH_53")
    mp = pytest.MonkeyPatch()
    state = tmp_path_factory.mktemp("smoke_state")
    isolate(mp, state)
    script_models(mp, [], [])
    try:
        from saferesolve.detect.health import incident_id
        _, svc = build(state)
        s = {"incident_id": incident_id(name), "archive": name}
        s.update(svc.detect(s))
        c = svc._c(s)
        yield types.SimpleNamespace(svc=svc, s=s, inspection=c["inspection"], incident=c["incident"],
                                    inputs=svc._context_inputs(s), state=state)
    finally:
        mp.undo()


@pytest.fixture
def state_dir(tmp_path, monkeypatch):
    """A fresh STATE_DIR for a test that writes (decisions, memory)."""
    isolate(monkeypatch, tmp_path)
    return tmp_path
