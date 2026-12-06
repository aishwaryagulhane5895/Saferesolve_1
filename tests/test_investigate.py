"""Investigation on a fake clone: causes proposed by a scripted model, checked by code, clone always dropped."""
from saferesolve.agent.llm import ModelSettings, ScriptedModel, Usage
from saferesolve.detect.service import node_index
from sr1.investigate import Investigator, evaluate, queryable_tables, start_nodes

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
