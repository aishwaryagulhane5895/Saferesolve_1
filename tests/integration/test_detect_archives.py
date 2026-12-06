"""Detect over every local run archive: each file's SHA-256 matches its manifest, a FAIL run is an incident and a
PASS run is not. No model, no Snowflake."""
import pytest

from testkit import ARCHIVES

NAMES = sorted(p.name for p in ARCHIVES.glob("SFBENCH_*__*") if p.is_dir()) if ARCHIVES.is_dir() else []


@pytest.mark.skipif(not NAMES, reason=f"no local archives in {ARCHIVES}")
@pytest.mark.parametrize("name", NAMES)
def test_every_local_archive_verifies_and_is_classified(name):
    from saferesolve.detect.service import DetectionPhase, DetectionRequest
    from saferesolve.services import build_source
    ins = DetectionPhase(build_source("local", ARCHIVES)).execute(
        DetectionRequest(names=[name], with_health=True)).inspections[0]
    assert ins.error is None and ins.record.verified, f"{name}: archive not verified ({ins.error})"
    if name.endswith("__FAIL"):
        assert ins.health.health == "UNHEALTHY" and ins.incident is not None
        assert ins.evidence is not None and ins.evidence.items, f"{name}: an incident with no evidence"
    else:
        assert ins.health.health != "UNHEALTHY" and ins.incident is None
