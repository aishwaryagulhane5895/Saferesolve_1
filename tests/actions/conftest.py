"""Shared fakes for the action-module tests: a small manifest index and a Snowflake connection that counts rows."""
import types

import pytest


SRC = "source.p.olist.olist_orders"
STG = "model.p.stg_orders"
FCT = "model.p.fct_orders"
UNIQ = "test.p.unique_stg_orders_order_id.1"
INDEX = {
    SRC: {"kind": "source", "name": "olist_orders", "schema": "RAW", "table": "olist_orders", "parents": []},
    STG: {"kind": "model", "name": "stg_orders", "materialized": "view", "parents": [SRC], "unique_key": ""},
    FCT: {"kind": "model", "name": "fct_orders", "materialized": "incremental", "parents": [STG], "unique_key": "order_id"},
    UNIQ: {"kind": "test", "name": "unique_stg_orders_order_id", "test": "unique", "column": "order_id",
           "attached": STG, "parents": [STG]},
}
BATCH = "2026-11-20"


class FakeCon:
    """Answers batch_counts.sql with (rows on the day, duplicate keys, rows on other days); after the INSERT
    OVERWRITE the duplicates are gone (or, with bad=True, too many rows are gone)."""

    def __init__(self, rows_day=100, dups=5, other=900, bad=False):
        self.state, self.sql, self.bad = (rows_day, dups, other), [], bad

    def cursor(self):
        con = self

        class Cur:
            def execute(self, sql):
                con.sql.append(sql)
                self.last = sql
                if sql.lower().startswith("insert overwrite"):
                    d, k, o = con.state
                    con.state = (d - k - (3 if con.bad else 0), 0, o)

            def fetchall(self):
                if '"_BATCH_DATE" <=' in self.last:
                    return [("2026-11-20", con.state[0]), ("2026-11-19", 98)]
                if self.last.lower().startswith("select"):
                    return [con.state]
                return []

            def close(self):
                pass
        return Cur()


@pytest.fixture
def registry():
    from saferesolve.repair.actions.registry import Registry, discover
    return Registry(discover(), {"limits": {"max_t3_steps": 1},
                                 "actions": {n: {"enabled": True} for n in discover()}})


def actx(query=None, incident=None, database="SR_BENCH_01"):
    from saferesolve.repair.actions.base import ActionContext
    return ActionContext(INDEX, database, query, incident or {"incident_kind": "FAILURE", "root_node": UNIQ}, BATCH)


def query_of(con):
    def q(sql):
        cur = con.cursor()
        cur.execute(sql)
        return cur.fetchall()
    return q


def ns(**kw):
    return types.SimpleNamespace(**kw)
