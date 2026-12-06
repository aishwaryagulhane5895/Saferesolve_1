"""The SQL guard: only read-only checks on allowed tables, always rewritten to the clone."""
import pytest

from saferesolve.agent.sqlguard import Checked, Rejected, check

ALLOWED = {"RAW.OLIST_ORDER_ITEMS", "CORE.FCT_ORDERS", "MARTS.MART_DAILY_REVENUE"}
CLONE = "SR_SBX_INC_ABC_9"


def ok(sql):
    r = check(sql, ALLOWED, CLONE)
    assert isinstance(r, Checked), r
    return r


def test_a_plain_select_is_rewritten_to_the_clone_and_capped():
    r = ok("select _BATCH_DATE, count(*) from RAW.OLIST_ORDER_ITEMS group by 1")
    assert 'SR_SBX_INC_ABC_9."RAW"."OLIST_ORDER_ITEMS"' in r.sql and r.sql.endswith("limit 50")
    assert r.tables == ["RAW.OLIST_ORDER_ITEMS"]


def test_database_prefixes_and_short_names_are_replaced_by_the_clone():
    assert 'SR_SBX_INC_ABC_9."CORE"."FCT_ORDERS"' in ok("select count(*) from SR_PROD.CORE.FCT_ORDERS").sql
    assert 'SR_SBX_INC_ABC_9."MARTS"."MART_DAILY_REVENUE"' in ok("select gmv from mart_daily_revenue").sql
    r = ok('select * from "CORE"."FCT_ORDERS" o join RAW.OLIST_ORDER_ITEMS i on o.order_id = i.order_id')
    assert r.tables == ["CORE.FCT_ORDERS", "RAW.OLIST_ORDER_ITEMS"] and "SR_PROD" not in r.sql


def test_ctes_are_allowed_and_not_rewritten():
    r = ok("with d as (select order_id, count(*) n from RAW.OLIST_ORDER_ITEMS group by 1) select count(*) from d "
           "where n > 1")
    assert r.tables == ["RAW.OLIST_ORDER_ITEMS"] and "from d " in r.sql


@pytest.mark.parametrize("sql", [
    "delete from RAW.OLIST_ORDER_ITEMS",
    "update RAW.OLIST_ORDER_ITEMS set price = 0",
    "select 1 from RAW.OLIST_ORDER_ITEMS; drop table CORE.FCT_ORDERS",
    "create table x as select * from RAW.OLIST_ORDER_ITEMS",
    "select * from CORE.DIM_CUSTOMER",                              # not an allowed table
    "select * from SR_PROD.INFORMATION_SCHEMA.TABLES",
    "select system$whitelist() from RAW.OLIST_ORDER_ITEMS",
    "select * from table(result_scan(last_query_id()))",
    "select * from @my_stage",
    "select 1 -- from RAW.OLIST_ORDER_ITEMS",
    "call SR_ADMIN.OPS.DROP_SANDBOX('x')",
    "",
])
def test_anything_else_is_rejected(sql):
    assert isinstance(check(sql, ALLOWED, CLONE), Rejected)


def test_only_a_sandbox_clone_can_be_the_target():
    assert isinstance(check("select count(*) from CORE.FCT_ORDERS", ALLOWED, "SR_PROD"), Rejected)
