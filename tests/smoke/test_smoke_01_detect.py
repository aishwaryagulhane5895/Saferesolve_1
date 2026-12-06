"""3.4 Detect: a sealed run archive is verified file by file, judged unhealthy, and turned into an incident with
evidence, the run's model code and its node index."""
from testkit import ARCHIVES, archive


def test_detect_verifies_the_archive_and_opens_an_incident(sfb53):
    ins = sfb53.inspection
    assert ins.error is None and ins.record.verified
    assert ins.health.health == "UNHEALTHY" and ins.health.kind == "FAILURE"
    assert ins.incident is not None and "unique_stg_olist__order_payments_payment_key" in ins.incident.root.root_node
    assert ins.evidence.items and ins.node_index and ins.model_code


def test_detect_flags_the_changed_model_code(sfb53):
    assert "model.olist_dbt.stg_olist__order_payments" in (sfb53.incident["code_changes"] or [])


def test_a_passing_run_is_not_an_incident():
    from saferesolve.detect.service import DetectionPhase, DetectionRequest
    from saferesolve.services import build_source
    ins = DetectionPhase(build_source("local", ARCHIVES)).execute(
        DetectionRequest(names=[archive("SFBENCH_58")], with_health=True)).inspections[0]
    assert ins.record.verified and ins.incident is None and ins.health.health != "UNHEALTHY"
