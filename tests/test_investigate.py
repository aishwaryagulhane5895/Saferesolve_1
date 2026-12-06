"""Investigation on a fake clone: causes proposed by a scripted model, checked by code, clone always dropped."""
from saferesolve.agent.llm import ModelSettings, ScriptedModel, Usage
from saferesolve.detect.service import node_index
from saferesolve.agent.investigate import Investigator, evaluate, queryable_tables, start_nodes

MART, FCT, STG = "model.p.mart_daily_revenue", "model.p.fct_order_items", "model.p.stg_items"
SRC = "source.p.olist.olist_order_items"
INDEX = node_index({
    "nodes": {
        MART: {"resource_type": "model", "name": "mart_daily_revenue", "schema": "marts", "alias": "mart_daily_revenue",
               "config": {"materialized": "table"}, "depends_on": {"nodes": [FCT]}},
        FCT: {"resource_type": "model", "name": "fct_order_items", "schema": "core", "alias": "fct_order_items",
              "config": {"materialized": "incremental"}, "depends_on": {"nodes": [STG]}},
        STG: {"resource_type": "model", "name": "stg_items", "schema": "staging", "alias": "stg_items",
              "config": {"materialized": "view"}, "depends_on": {"nodes": [SRC]}}},
    "sources": {SRC: {"resource_type": "source", "name": "olist_order_items", "schema": "raw",
                      "identifier": "olist_order_items"}}})
CFG = {"investigation": {"hypotheses": 3, "clone_attempt": 9, "row_cap": 50}}


class FakeCon:
    """Answers the clone queries: INFORMATION_SCHEMA columns, and each check by a keyword in its SQL."""

    def __init__(self, answers):
        self.answers, self.sql = answers, []

    def cursor(self):
        outer = self

        class Cur:
            description = None

            def execute(self, sql):
                outer.sql.append(sql)
                if sql.lower().startswith("alter session"):
                    self.description = None
                    return self
                if "INFORMATION_SCHEMA.COLUMNS" in sql:
                    self.description, self.rows = [("COLUMN_NAME",), ("DATA_TYPE",)], [("ORDER_ID", "TEXT"),
                                                                                        ("PRICE", "NUMBER")]
                    return self
                for key, (cols, rows) in outer.answers.items():
                    if key in sql:
                        if isinstance(rows, Exception):
                            raise rows
                        self.description, self.rows = [(c,) for c in cols], rows
                        return self
                self.description, self.rows = [("N",)], [(0,)]
                return self

            def fetchall(self):
                return self.rows

            def close(self):
                pass
        return Cur()


class FakeClient:
    def __init__(self, con, fail_create=False):
        self.con, self.fail_create, self.created, self.dropped = con, fail_create, [], []

    def create(self, snapshot, incident_id, attempt):
        if self.fail_create:
            raise RuntimeError("no warehouse")
        self.created.append((snapshot, incident_id, attempt))
        return {"sandbox": "SR_SBX_INC_X_9"}

    def drop(self, name):
        self.dropped.append(name)


HYPS = {"hypotheses": [
    {"cause": "Order items duplicated on the batch day", "where": "RAW.OLIST_ORDER_ITEMS",
     "sql": "select count(*) - count(distinct order_id) as dup_rows from RAW.OLIST_ORDER_ITEMS",
     "true_if": {"column": "dup_rows", "op": ">", "value": 0}},
    {"cause": "Prices doubled", "where": "CORE.FCT_ORDER_ITEMS.PRICE",
     "sql": "select avg(price) as mean_price from CORE.FCT_ORDER_ITEMS", "true_if": {"column": "mean_price", "op": ">",
                                                                                    "value": 500}},
    {"cause": "Someone deleted rows", "sql": "delete from RAW.OLIST_ORDER_ITEMS",
     "true_if": {"column": "_row_count", "op": ">", "value": 0}}]}


def run(answers, client=None, hyps=HYPS):
    con = FakeCon(answers)
    client = client or FakeClient(con)
    model = ScriptedModel([hyps])
    inv = Investigator(model, ModelSettings(num_ctx=8192, num_predict=512), CFG).run(
        sandbox_client=client, snapshot="SR_BENCH_03", incident_id="INC-X", incident={"incident_kind": "ANOMALY"},
        diagnosis={"fault_class": "DATA", "root_node": MART, "cause": "Inflated values."}, index=INDEX,
        vital_nodes=[("gmv", MART)], batch_date="2026-11-20", usage=Usage())
    return inv, con, client, model


def test_views_are_never_offered_and_start_follows_the_diagnosis():
    tables = [t for _, t in queryable_tables(INDEX, [MART])]
    assert tables == ["MARTS.MART_DAILY_REVENUE", "CORE.FCT_ORDER_ITEMS", "RAW.OLIST_ORDER_ITEMS"]
    assert start_nodes({"root_node": MART}, {}, INDEX, [("gmv", MART)]) == [MART]


def test_each_cause_is_checked_by_code_and_only_its_own_rule_confirms_it():
    inv, con, client, model = run({"dup_rows": (["DUP_ROWS"], [(812,)]), "mean_price": (["MEAN_PRICE"], [(120.5,)])})
    assert [h.status for h in inv.hypotheses] == ["confirmed", "not_confirmed", "rejected"]
    assert inv.confirmed.rank == 1 and inv.hypotheses[0].observed == "812"
    assert "only SELECT" in inv.hypotheses[2].reason                          # the delete never ran
    assert not any(s.lower().startswith("delete") for s in con.sql)
    run_sql = [s for s in con.sql if "dup_rows" in s][0]
    assert 'SR_SBX_INC_X_9."RAW"."OLIST_ORDER_ITEMS"' in run_sql and run_sql.endswith("limit 50")
    assert client.created == [("SR_BENCH_03", "INC-X", 9)] and client.dropped == ["SR_SBX_INC_X_9"]
    assert "STG_ITEMS" not in model.seen[0][-1]["content"]                    # views are not offered
    assert "cause 1 CONFIRMED" in inv.context_text() and "**cause 1 confirmed**" in inv.markdown()


def test_a_failing_check_is_an_error_not_a_confirmation_and_the_clone_is_still_dropped():
    inv, _, client, _ = run({"dup_rows": (["DUP_ROWS"], RuntimeError("timeout")),
                             "mean_price": (["MEAN_PRICE"], [(120.0,)])})
    assert inv.hypotheses[0].status == "error" and inv.confirmed is None
    assert client.dropped == ["SR_SBX_INC_X_9"]


def test_no_clone_means_no_checks():
    inv, _, client, model = run({}, client=FakeClient(FakeCon({}), fail_create=True))
    assert "could not be created" in inv.error and inv.hypotheses == [] and model.seen == []


def test_rules_are_evaluated_by_code():
    assert evaluate({"column": "n", "op": ">", "value": 0}, ["N"], [(3,)])[0]
    assert not evaluate({"column": "n", "op": ">", "value": 0}, ["N"], [])[0]
    assert evaluate({"column": "_row_count", "op": ">=", "value": 2}, ["X"], [(1,), (2,)])[0]
    assert not evaluate({"column": "missing", "op": ">", "value": 0}, ["N"], [(3,)])[0]
    assert evaluate({"column": "state", "op": "==", "value": "SP"}, ["STATE"], [("SP",)])[0]
    assert not evaluate({"column": "state", "op": ">", "value": "SP"}, ["STATE"], [("SP",)])[0]


def test_a_column_named_row_count_is_tested_by_its_value_not_by_the_number_of_rows():
    """Live (6 Dec, SFBENCH_51): 'select count(*) as _row_count ...' returned one row (22244); the evaluator counted the
    rows (1 > 0) and every such cause was 'confirmed'. A real _row_count column is now tested by its value."""
    from saferesolve.agent.investigate import evaluate
    rule = {"column": "_row_count", "op": ">", "value": 0}
    assert evaluate(rule, ["_ROW_COUNT"], [(0,)]) == (False, "0", "")           # the count was 0: not confirmed
    assert evaluate(rule, ["_ROW_COUNT"], [(22244,)])[:2] == (True, "22244")    # observed shows the real value
    assert evaluate(rule, ["ORDER_ID"], [("a",), ("b",)])[:2] == (True, "2")    # no such column: rows are counted
    assert evaluate(rule, ["ORDER_ID"], [])[:2] == (False, "0")


def test_a_code_cause_is_confirmed_by_the_code_check_with_no_clone_query_or_model_call(tmp_path):
    """6 December (SFBENCH_53): the CODE diagnosis named a model whose SQL changed; that change confirms it."""
    (tmp_path / "models").mkdir()
    (tmp_path / "models" / "stg_items.sql").write_text("select md5(order_id || '-' || seq) as k from t\n")
    code = {STG: {"path": "models/stg_items.sql", "raw_code": "select md5(order_id) as k from t\n",
                  "compiled_code": "select 1"}}
    client, model = FakeClient(FakeCon({})), ScriptedModel([HYPS])
    inv = Investigator(model, ModelSettings(num_ctx=8192, num_predict=512), CFG)
    from saferesolve.agent import investigate as I
    orig = I.confirm_by_code
    I.confirm_by_code = lambda d, inc, idx, mc, repo=None: orig(d, inc, idx, mc, repo=tmp_path)
    try:
        out = inv.run(sandbox_client=client, snapshot="SR_BENCH_53", incident_id="INC-X",
                      incident={"incident_kind": "FAILURE", "code_changes": [STG]},
                      diagnosis={"fault_class": "CODE", "root_node": STG, "cause": "key drops seq"}, index=INDEX,
                      vital_nodes=[], batch_date="", usage=Usage(), model_code=code)
    finally:
        I.confirm_by_code = orig
    h = out.confirmed
    assert h is not None and h.method == "code" and h.where == "models/stg_items.sql"
    assert "md5(order_id)" in h.observed and client.created == [] and model.seen == []
    assert "CONFIRMED by Detect's code check" in out.context_text() and "**Confirmed by code**" in out.markdown()


def test_code_confirmation_needs_a_code_diagnosis_on_a_changed_model():
    from saferesolve.agent.investigate import confirm_by_code
    code = {STG: {"path": "models/stg_items.sql", "raw_code": "select 2"}}
    assert confirm_by_code({"fault_class": "DATA", "root_node": STG}, {"code_changes": [STG]}, INDEX, code) is None
    assert confirm_by_code({"fault_class": "CODE", "root_node": STG}, {"code_changes": [FCT]}, INDEX, code) is None


def test_a_view_is_recreated_in_the_clone_from_the_run_s_sql_and_then_queryable():
    code = {STG: {"compiled_code": 'select order_id, price * 2 as price from SR_PROD.raw.olist_order_items'}}
    con = FakeCon({"dup_rows": (["DUP_ROWS"], [(3,)])})
    client = FakeClient(con)
    hyps = {"hypotheses": [{"cause": "doubled in staging", "where": "STAGING.STG_ITEMS.PRICE", "why": "E1",
                            "sql": "select count(*) as dup_rows from STAGING.STG_ITEMS",
                            "true_if": {"column": "dup_rows", "op": ">", "value": 0}}]}
    model = ScriptedModel([hyps])
    inv = Investigator(model, ModelSettings(num_ctx=8192, num_predict=512), CFG).run(
        sandbox_client=client, snapshot="SR_BENCH_03", incident_id="INC-X", incident={"incident_kind": "FAILURE"},
        diagnosis={"fault_class": "DATA", "root_node": STG, "cause": "x"}, index=INDEX, vital_nodes=[],
        batch_date="", usage=Usage(), model_code=code)
    ddl = [s for s in con.sql if s.startswith("create or replace view")]
    assert ddl == ['create or replace view SR_SBX_INC_X_9."STAGING"."STG_ITEMS" as\n'
                   "select order_id, price * 2 as price from SR_SBX_INC_X_9.raw.olist_order_items"]
    assert inv.views_rebuilt == ["STAGING.STG_ITEMS"] and "STAGING.STG_ITEMS" in inv.tables
    assert inv.confirmed is not None and client.dropped == ["SR_SBX_INC_X_9"]


def test_view_sql_that_could_leave_the_clone_is_refused():
    import pytest
    from saferesolve.agent.investigate import view_ddl
    with pytest.raises(ValueError):
        view_ddl("SR_SBX_A_9", "STAGING.X", "select * from SR_ADMIN.OPS.RUN_LOG")
    with pytest.raises(ValueError):
        view_ddl("SR_SBX_A_9", "STAGING.X", "select 1; drop table y")
    with pytest.raises(ValueError):
        view_ddl("SR_PROD", "STAGING.X", "select 1")
    assert '"SR_PROD"' not in view_ddl("SR_SBX_A_9", "STAGING.X", 'select * from "SR_PROD"."RAW"."T"')


def test_only_checks_that_ran_can_rule_a_cause_out():
    from saferesolve.agent.investigate import Hypothesis, Investigation
    assert not Investigation(hypotheses=[Hypothesis(1, "a", status="error"), Hypothesis(2, "b", status="rejected")]).refuted
    assert Investigation(hypotheses=[Hypothesis(1, "a", status="not_confirmed")]).refuted


def test_where_and_why_are_required_in_every_cause():
    from saferesolve.agent.investigate import SYSTEM, schema_for
    item = schema_for(3)["properties"]["hypotheses"]["items"]
    assert {"where", "why"} <= set(item["required"])
    assert item["properties"]["where"]["minLength"] >= 3 and item["properties"]["why"]["minLength"] >= 5
    assert 'never name a\n  column of your SELECT "_row_count"' in SYSTEM
