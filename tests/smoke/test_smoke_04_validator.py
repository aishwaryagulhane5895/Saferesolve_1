"""3.7 Diagnosis validator: code, not a model, accepts or rejects a diagnosis (real evidence ids, a real node,
CODE only when code changed)."""
from saferesolve.agent.validate import validate
from saferesolve.contracts import Diagnosis
from testkit import STG


def _d(**kw):
    base = dict(incident_id="INC-x", rule_id=None, fault_class="CODE", root_node=STG, cause="payment_key changed.",
                cited_evidence=["E1"], mode="AGENT", agreement=1, samples=1)
    return Diagnosis(**{**base, **kw})


def _check(sfb53, d):
    inc = sfb53.incident
    return validate(d, sfb53.inspection.evidence, 1, inc.get("code_changes"), set(sfb53.inspection.node_index),
                    inc.get("code_changes_upstream"))


def test_a_grounded_code_diagnosis_is_valid(sfb53):
    d = _check(sfb53, _d())
    assert d.valid, d.invalid_reason


def test_made_up_evidence_or_nodes_are_rejected(sfb53):
    assert not _check(sfb53, _d(cited_evidence=["E999"])).valid
    assert not _check(sfb53, _d(root_node="model.olist_dbt.no_such_model")).valid
