"""Templates take only validated values; reads are SELECT-only."""
import pytest

from saferesolve.repair.actions.executor import Reader, render_sql

from .conftest import FakeCon, query_of

V = {"db": "SR_SBX_INC_X_1", "schema": "RAW", "table": "olist_orders", "batch_date": "2026-11-20", "key": "ORDER_ID"}


def test_a_template_is_filled_only_with_identifiers_and_dates():
    (sql,) = render_sql("dedupe_batch.sql", V)
    assert sql.startswith("insert overwrite into SR_SBX_INC_X_1.RAW.olist_orders")
    assert "partition by \"ORDER_ID\"" in sql and "'2026-11-20'" in sql and "--" not in sql
    for bad in ({**V, "key": "x; drop table y"}, {**V, "batch_date": "2026-11-20' or 1=1"}, {**V, "table": "a.b"}):
        with pytest.raises(ValueError):
            render_sql("dedupe_batch.sql", bad)
    with pytest.raises(ValueError):                           # a placeholder with no value
        render_sql("dedupe_batch.sql", {k: v for k, v in V.items() if k != "key"})


def test_the_reader_runs_selects_only():
    r = Reader(query_of(FakeCon()), "SR_BENCH_01")
    assert r.rows("batch_counts.sql", **{k: v for k, v in V.items() if k != "db"}) == [(100, 5, 900)]
    with pytest.raises(ValueError):
        r.rows("dedupe_batch.sql", **{k: v for k, v in V.items() if k != "db"})


