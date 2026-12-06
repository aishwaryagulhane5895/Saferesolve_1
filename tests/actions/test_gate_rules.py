"""The policy gate with modules: SafeResolve's checks, then tier limits and each module's precheck."""
from saferesolve.agent.tools import plan_from_steps
from saferesolve.repair.policy import PolicyGate
from saferesolve.repair.actions.gate import Sr1Gate

from .conftest import BATCH, FCT, STG, FakeCon, actx, query_of

DEDUPE = {"action": "dedupe_batch", "params": {"source": "olist_orders", "batch_date": BATCH, "key": "order_id"}}
TESTS = {"action": "run_tests", "params": {}}


def gate(registry):
    return Sr1Gate(PolicyGate.load(), registry)


def check(g, steps, fault="DATA", con=None, ctx=True):
    plan = plan_from_steps(steps, g.catalogue, "INC-X", 1)
    context = {"actions": actx(query_of(con or FakeCon()))} if ctx else {}
    return g.check(plan, fault, context=context)


def test_a_dedupe_with_duplicates_on_a_declared_key_is_allowed(registry):
    g = gate(registry)
    d = check(g, [DEDUPE, TESTS])
    assert d.allowed, d.reasons
    assert g.last_evidence[1]["ok"] and "5 duplicate order_id of 100 rows" in g.last_evidence[1]["detail"]


def test_prechecks_block_with_the_measured_reason(registry):
    g = gate(registry)
    assert "nothing to remove" in " ".join(check(g, [DEDUPE, TESTS], con=FakeCon(dups=0)).reasons)
    assert "not a double delivery" in " ".join(check(g, [DEDUPE, TESTS], con=FakeCon(rows_day=10, dups=8)).reasons)
    other_key = {**DEDUPE, "params": {**DEDUPE["params"], "key": "customer_id"}}
    assert "not a key the project declares unique" in " ".join(check(g, [other_key, TESTS]).reasons)
    assert "not a source table" in " ".join(check(g, [{**DEDUPE, "params": {**DEDUPE["params"],
                                                                             "source": "nope"}}, TESTS]).reasons)
    assert "precheck cannot run" in " ".join(check(g, [DEDUPE, TESTS], ctx=False).reasons)


def test_tier_and_class_rules(registry):
    g = gate(registry)
    r = check(g, [DEDUPE, DEDUPE, TESTS]).reasons
    assert any("at most 1" in x for x in r)
    assert any("not allowed for fault class CODE" in x for x in check(g, [DEDUPE, TESTS], fault="CODE").reasons)
    bad = {**DEDUPE, "params": {**DEDUPE["params"], "key": "order_id; delete"}}
    assert not check(g, [bad, TESTS]).allowed                 # SafeResolve's own parameter checks still apply


def test_full_refresh_needs_an_incremental_model_and_retry_needs_a_failed_node(registry):
    g = gate(registry)
    assert check(g, [{"action": "full_refresh", "params": {"model": STG}}, TESTS], fault="CODE").allowed
    blocked = check(g, [{"action": "full_refresh", "params": {"model": FCT.replace("fct", "dim")}}, TESTS], fault="CODE")
    assert any("not a model of this run" in x for x in blocked.reasons)
    assert check(g, [{"action": "retry_failed", "params": {}}, TESTS], fault="SYSTEM").allowed
