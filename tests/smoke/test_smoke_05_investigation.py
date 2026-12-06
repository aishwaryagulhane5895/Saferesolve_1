"""3.8 Investigation: a CODE diagnosis is confirmed by the model's code diff (no clone, no model call); any SQL a
check would run on a clone passes the SQL guard first (SELECT only, clone only)."""
from saferesolve.agent.investigate import confirm_by_code
from saferesolve.agent.sqlguard import Checked, Rejected, check
from testkit import STG


def test_a_code_fault_is_confirmed_by_its_diff(sfb53):
    d = {"fault_class": "CODE", "root_node": STG, "cause": "payment_key changed"}
    h = confirm_by_code(d, sfb53.incident, sfb53.inspection.node_index, sfb53.inspection.model_code)
    assert h is not None and h.status == "confirmed" and h.method == "code"
    assert "payment_sequential" in h.observed


def test_other_classes_are_not_confirmed_by_code(sfb53):
    d = {"fault_class": "DATA", "root_node": STG, "cause": "x"}
    assert confirm_by_code(d, sfb53.incident, sfb53.inspection.node_index, sfb53.inspection.model_code) is None


def test_the_sql_guard_allows_a_select_on_the_clone_only():
    allowed = {"STAGING.STG_OLIST__ORDER_PAYMENTS"}
    ok = check("select count(*) as n from STAGING.STG_OLIST__ORDER_PAYMENTS", allowed, "SR_SBX_INC_X_9")
    assert isinstance(ok, Checked)
    assert isinstance(check("delete from STAGING.STG_OLIST__ORDER_PAYMENTS", allowed, "SR_SBX_INC_X_9"), Rejected)
    assert isinstance(check("select 1 as n", allowed, "SR_PROD"), Rejected)
