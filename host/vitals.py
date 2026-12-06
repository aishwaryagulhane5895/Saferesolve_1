"""Run vitals: business metrics captured at archive time.

Marts change on every run, so a past run's values cannot be rebuilt later. The archiver therefore writes
`vitals.json` into the run folder before sealing: it is hashed and verified like every other file, and Detect
compares it with earlier runs.

What is measured, for the run's newest batch day B (= newest BATCH_DATE in the load log):

    gmv                  MART_DAILY_REVENUE.GMV                  for PURCHASE_DATE = B   (BRL)
    average_order_value  MART_DAILY_REVENUE.AVERAGE_ORDER_VALUE  for PURCHASE_DATE = B   (BRL)
    counted_orders       MART_DAILY_REVENUE.COUNTED_ORDERS       for PURCHASE_DATE = B   (orders)
    avg_item_price       mean RAW order item PRICE with _BATCH_DATE = B                   (BRL)
    rows_loaded          RAW load log ROW_COUNT per table for BATCH_DATE = B               (rows)
    warn_tests           tests with status `warn` in this run's run_results.json           (tests)

A day's folder carries the orders purchased that day, so purchase date B and batch B describe the same day. When the load of a new day was refused, B stays the previous day; the archive's
`load_error.txt` says so. A metric that cannot be read is written as `"value": null` with a reason, never
invented; a capture failure (database locked, no connection) is recorded in `errors` and never stops the
archive. The Snowflake SQL here is the same text as in the ARCHIVE_RUN procedure.
"""
import json
import os
from datetime import date, datetime, timezone
from decimal import Decimal

SCHEMA_VERSION = 1

DEFINITIONS = {
    "gmv": ("BRL", "MART_DAILY_REVENUE.GMV for purchase date = batch date (items of counted orders)"),
    "average_order_value": ("BRL", "MART_DAILY_REVENUE.AVERAGE_ORDER_VALUE for purchase date = batch date"),
    "counted_orders": ("orders", "MART_DAILY_REVENUE.COUNTED_ORDERS for purchase date = batch date"),
    "avg_item_price": ("BRL", "mean RAW order item price with _batch_date = batch date"),
    "warn_tests": ("tests", "tests with status warn in this run's run_results.json"),
}

# {batch} is a bind (%s) from the PC and a date literal inside Snowflake's ARCHIVE_RUN.
LOCAL_SQL = {
    "batch_date": "select max(batch_date) from raw.olist_load_log",
    "mart": "select counted_orders, gmv, average_order_value from marts.mart_daily_revenue where purchase_date = {batch}",
    "item_price": "select count(*), avg(try_cast(price as double)) from raw.olist_order_items where _batch_date = {batch}",
    "rows_loaded": "select table_name, sum(row_count) from raw.olist_load_log where batch_date = {batch} group by 1 order by 1",
}
SNOWFLAKE_SQL = {
    "batch_date": "select max(BATCH_DATE) from SR_PROD.RAW.OLIST_LOAD_LOG",
    "mart": "select COUNTED_ORDERS, GMV, AVERAGE_ORDER_VALUE from SR_PROD.MARTS.MART_DAILY_REVENUE where PURCHASE_DATE = {batch}",
    "item_price": "select count(*), avg(try_cast(PRICE as double)) from SR_PROD.RAW.OLIST_ORDER_ITEMS where _BATCH_DATE = {batch}",
    "rows_loaded": "select TABLE_NAME, sum(ROW_COUNT) from SR_PROD.RAW.OLIST_LOAD_LOG where BATCH_DATE = {batch} group by 1 order by 1",
}


def _num(v):
    if v is None:
        return None
    if isinstance(v, Decimal):
        v = float(v)
    return round(float(v), 4) if isinstance(v, float) else int(v)


def _metric(name, value, reason=None, **extra):
    unit, definition = DEFINITIONS[name]
    m = {"value": _num(value), "unit": unit, "definition": definition}
    if value is None:
        m["missing_reason"] = reason or "not available"
    m.update(extra)
    return m


def warn_tests(results):
    nodes = sorted(r["unique_id"] for r in (results or []) if r.get("status") == "warn")
    return _metric("warn_tests", len(nodes), nodes=nodes) if results is not None else \
        _metric("warn_tests", None, "no run_results.json (dbt did not finish)")


def build(platform, captured_by, query, results):
    """Assemble vitals.json. `query(key, batch)` runs SQL[key] and returns all rows (batch may be None)."""
    out = {"schema_version": SCHEMA_VERSION, "platform": platform, "captured_by": captured_by,
           "captured_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ"),
           "batch_date": None, "metrics": {}, "rows_loaded": {}, "errors": []}
    out["metrics"]["warn_tests"] = warn_tests(results)
    try:
        b = query("batch_date", None)[0][0]
    except Exception as e:                                       # noqa: BLE001 — recorded, never fatal
        out["errors"].append(f"batch date: {type(e).__name__}: {str(e)[:200]}")
        for k in ("gmv", "average_order_value", "counted_orders", "avg_item_price"):
            out["metrics"][k] = _metric(k, None, "host not readable at archive time")
        return out
    if b is None:
        out["errors"].append("load log is empty")
        for k in ("gmv", "average_order_value", "counted_orders", "avg_item_price"):
            out["metrics"][k] = _metric(k, None, "no batch loaded")
        return out
    b = b if isinstance(b, date) else date.fromisoformat(str(b)[:10])
    out["batch_date"] = b.isoformat()

    def safe(key):
        try:
            return query(key, b), None
        except Exception as e:                                   # noqa: BLE001
            out["errors"].append(f"{key}: {type(e).__name__}: {str(e)[:200]}")
            return None, "query failed"

    rows, err = safe("mart")
    if rows:
        counted, gmv, aov = rows[0]
        out["metrics"]["gmv"] = _metric("gmv", gmv)
        out["metrics"]["average_order_value"] = _metric("average_order_value", aov)
        out["metrics"]["counted_orders"] = _metric("counted_orders", int(counted) if counted is not None else None)
    else:
        why = err or "no MART_DAILY_REVENUE row for the batch date"
        for k in ("gmv", "average_order_value", "counted_orders"):
            out["metrics"][k] = _metric(k, None, why)
    rows, err = safe("item_price")
    if rows and rows[0][0]:
        out["metrics"]["avg_item_price"] = _metric("avg_item_price", rows[0][1], item_rows=int(rows[0][0]))
    else:
        out["metrics"]["avg_item_price"] = _metric("avg_item_price", None, err or "no order items in the batch")
    rows, _ = safe("rows_loaded")
    out["rows_loaded"] = {str(t).lower(): int(n) for t, n in (rows or [])}
    return out


def capture_local(db_path, results):
    """Vitals from the Local DuckDB host (read-only connection)."""
    def query(key, batch):
        import duckdb
        with duckdb.connect(str(db_path), read_only=True) as con:
            sql = LOCAL_SQL[key].replace("{batch}", "?")
            return con.execute(sql, [batch] if batch is not None else []).fetchall()
    return build("local", "host/archive_run.py", query, results)


def snowflake_connection():
    """SR_READ_USER when its key is set (least privilege), else the harness user dbt ran as."""
    import snowflake.connector
    who = "READ" if os.environ.get("SR_READ_KEY_PATH") else "HARNESS"
    return snowflake.connector.connect(
        account=os.environ["SNOWFLAKE_ACCOUNT"], user=f"SR_{who}_USER", role=f"SR_{who}_ROLE",
        warehouse="SR_XS_WH", authenticator="SNOWFLAKE_JWT", private_key_file=os.environ[f"SR_{who}_KEY_PATH"],
        private_key_file_pwd=os.environ[f"SR_{who}_KEY_PASSPHRASE"],
        session_parameters={"QUERY_TAG": "sr_vitals", "TIMEZONE": "UTC"}, login_timeout=30, network_timeout=120)


def capture_snowflake(results, connect=snowflake_connection):
    """Vitals from Snowflake for a run driven from the PC."""
    try:
        con = connect()
    except Exception as e:                                       # noqa: BLE001
        def query(key, batch, _e=e):
            raise RuntimeError(f"no Snowflake connection: {type(_e).__name__}")
        return build("snowflake", "host/archive_run.py", query, results)
    with con:
        def query(key, batch):
            sql = SNOWFLAKE_SQL[key].replace("{batch}", "%s")
            return con.cursor().execute(sql, (batch,) if batch is not None else None).fetchall()
        return build("snowflake", "host/archive_run.py", query, results)


def capture(target, results, db_path):
    """Entry point for host/archive_run.py: the right capture for the dbt target."""
    if target in (None, "local"):
        return capture_local(db_path, results)
    if target == "dev":
        return capture_snowflake(results)

    def unsupported(key, batch):
        raise RuntimeError(f"no vitals capture for dbt target {target!r}")
    return build(str(target), "host/archive_run.py", unsupported, results)


def dumps(vitals):
    return json.dumps(vitals, indent=2, sort_keys=False, default=str)
