"""Loader rules for one day of Olist CSVs, and the offline DuckDB loader.

TABLES, find_file and LoadError are shared with the Snowflake loader (hosts.py) and the fault injector: all 8 files
must be present and no undeclared column is accepted. A folder loads all or nothing.

load_folder / connect_ready load the CSVs into RAW of a local DuckDB file (offline host only).
Usage: python host/load_raw_duckdb.py --source data/OLIST [--db data/olist.duckdb] [--batch-date 2026-11-26]
"""
import argparse
from datetime import date
from pathlib import Path

import duckdb

TABLES = {
    "olist_orders": "olist_orders_dataset.csv",
    "olist_order_items": "olist_order_items_dataset.csv",
    "olist_order_payments": "olist_order_payments_dataset.csv",
    "olist_order_reviews": "olist_order_reviews_dataset.csv",
    "olist_customers": "olist_customers_dataset.csv",
    "olist_products": "olist_products_dataset.csv",
    "olist_sellers": "olist_sellers_dataset.csv",
    "olist_category_translation": "product_category_name_translation.csv",
}


class LoadError(Exception):
    """A batch could not be loaded (missing file or schema drift). Nothing from it was kept."""


def connect_ready(db):
    if not Path(db).exists():
        raise SystemExit(f"{db} not found: run host/init_duckdb.py first")
    con = duckdb.connect(str(db))
    declared = {r[0] for r in con.execute(
        "select table_name from information_schema.tables where table_schema = 'raw'").fetchall()}
    missing = sorted((set(TABLES) | {"olist_load_log"}) - declared)
    if missing:
        con.close()
        raise SystemExit(f"RAW tables not declared: {', '.join(missing)}; run host/init_duckdb.py")
    return con


def find_file(src, fname):
    for name in (fname, fname + ".gz"):
        if (src / name).exists():
            return src / name
    return None


def load_folder(con, src, batch_date, verbose=True):
    """Load one folder in a single transaction. Returns {table: rows loaded}; raises LoadError."""
    src = Path(src)
    missing = [f for f in TABLES.values() if find_file(src, f) is None]
    if missing:
        raise LoadError(f"MISSING FILE in {src}: {', '.join(missing)}. Nothing from this folder was loaded.")
    loaded = {}
    con.execute("begin transaction")
    try:
        for table, fname in TABLES.items():
            path = find_file(src, fname).resolve().as_posix()
            if con.execute("select 1 from raw.olist_load_log where table_name = ? and file = ?",
                           [table, path]).fetchone():
                if verbose:
                    print(f"skip  {table:28} already loaded from {Path(path).name}")
                continue
            select = (f"select *, '{path}' as _source_file, cast('{batch_date}' as date) as _batch_date, "
                      f"cast(current_timestamp as timestamp) as _loaded_at "
                      f"from read_csv('{path}', all_varchar = true, header = true)")
            before = con.execute(f"select count(*) from raw.{table}").fetchone()[0]
            try:
                con.execute(f"insert into raw.{table} by name {select}")
            except duckdb.BinderException as e:
                raise LoadError(f"SCHEMA DRIFT in {Path(path).name}: a column is not declared in raw.{table} "
                                f"(host/infra/duckdb/01_setup.sql). Nothing from this folder was loaded.\n{e}") from e
            rows = con.execute(f"select count(*) from raw.{table}").fetchone()[0] - before
            con.execute("insert into raw.olist_load_log values (?, ?, ?, ?, cast(current_timestamp as timestamp))",
                        [batch_date, table, path, rows])
            loaded[table] = rows
            if verbose:
                print(f"load  {table:28} {rows:>8} rows")
        con.execute("commit")
    except BaseException:
        con.execute("rollback")
        raise
    return loaded


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--source", required=True, help="folder holding the Olist CSV files")
    ap.add_argument("--db", default="data/olist.duckdb")
    ap.add_argument("--batch-date", default=date.today().isoformat())
    args = ap.parse_args()
    con = connect_ready(args.db)
    try:
        load_folder(con, args.source, args.batch_date)
    except LoadError as e:
        raise SystemExit(str(e))
    finally:
        con.close()


if __name__ == "__main__":
    main()
