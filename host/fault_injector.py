"""Fault injector: plant one fault, run the pipeline, archive the result, reset.

A fault file (YAML) says what to break and on which day. It holds no answer: the correct diagnosis lives in the
hidden .ground_truth/ folder, which the incident run cannot read. The Snowflake demo builder (make_sf_demo.py) uses
the fault kinds below.

Fault kinds
    batch_edit     DATA or SOURCE  change rows of one table in that day's batch with SQL
                                   (table, set, where)
    rename_column  SOURCE          rename a column in one file's header        (table, from, to)
    add_column     SOURCE          add an undeclared column to one file        (table, name, value)
    drop_file      SOURCE          that day's file for one table is missing    (table)
    duplicate_rows DATA            rows of one table arrive twice (or more)     (table, where, copies,
                                   optional set: change the copies, e.g. new line ids)
    empty_batch    SOURCE          every daily file arrives with zero rows
    skip_batch     SOURCE          the day's batch never arrives (stale feed)
    code_edit      CODE            replace text in one dbt file (must match exactly once)
                                   (file, find, replace)
    db_lock        SYSTEM          another process holds the database during the build

Each run: reset to baseline-v1 -> load clean days before the fault day (one setup build) ->
apply the fault -> load the fault day -> archived dbt build (pipeline FAULT_<id>) -> reset.

Usage (local DuckDB host):
    python host/fault_injector.py run <fault file>.yml [--repeat 3] [--keep]
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import date, timedelta
from pathlib import Path

import duckdb
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
import olist_host as host  # noqa: E402
from load_raw_duckdb import TABLES, find_file  # noqa: E402

ROOT = host.ROOT
FAULT_DIR = ROOT / "data" / "faults"
RUN_LOG = FAULT_DIR / "runs.jsonl"
DAILY_TABLES = ["olist_orders", "olist_order_items", "olist_order_payments", "olist_order_reviews", "olist_customers"]


def edit_csv(src_file, dest_file, sql_body):
    """Read a gzip CSV as text columns, transform it with SQL over table t, write it back."""
    with duckdb.connect() as con:
        con.execute(f"create table t as select * from read_csv('{src_file.as_posix()}', all_varchar = true, header = true)")
        query = sql_body(con)
        dest_file.parent.mkdir(parents=True, exist_ok=True)
        con.execute(f"copy ({query}) to '{dest_file.as_posix()}' (header true, compression gzip)")


def overlay_name(fault) -> str:
    """Neutral folder name for a fault's day copy. The loader quotes this path in its error text, which is archived
    and read by Detect, so it must not carry the fault id (e.g. FC-SRC-04 would reveal SOURCE)."""
    import hashlib
    return "b_" + hashlib.sha256(str(fault["id"]).encode("utf-8")).hexdigest()[:10]


def build_overlay(fault, day):
    """Copy the day's prepared folder and apply a data or source fault. Returns the overlay folder."""
    src = host.day_folder(day)
    dest = FAULT_DIR / overlay_name(fault) / str(day)
    if dest.exists():
        shutil.rmtree(dest)
    shutil.copytree(src, dest)
    kind = fault["kind"]
    if kind in ("batch_edit", "rename_column", "add_column", "drop_file", "duplicate_rows"):
        table = fault["table"]
        f = find_file(dest, TABLES[table])
        if kind == "drop_file":
            f.unlink()
        elif kind == "batch_edit":
            where = fault.get("where", "true")

            def q(con):
                con.execute(f"update t set {fault['set']} where {where}")
                return "select * from t"
            edit_csv(f, f.with_suffix(".tmp.gz"), q)
            f.with_suffix(".tmp.gz").replace(f)
        elif kind == "duplicate_rows":
            where = fault.get("where", "true")
            copies = int(fault.get("copies", 1))
            if copies < 1:
                raise SystemExit("duplicate_rows: copies must be 1 or more")
            change = fault.get("set")
            if change and copies != 1:
                raise SystemExit("duplicate_rows: `set` works with copies: 1 (each copy would collide again)")

            def q(con):
                con.execute(f"create table d as select * from t where {where}")
                if change:                          # e.g. a retry that issues new line numbers
                    con.execute(f"update d set {change}")
                return "select * from t" + " union all select * from d" * copies
            edit_csv(f, f.with_suffix(".tmp.gz"), q)
            f.with_suffix(".tmp.gz").replace(f)
        elif kind == "rename_column":
            edit_csv(f, f.with_suffix(".tmp.gz"), lambda con: f'select * rename ("{fault["from"]}" as "{fault["to"]}") from t')
            f.with_suffix(".tmp.gz").replace(f)
        else:
            edit_csv(f, f.with_suffix(".tmp.gz"), lambda con: f"select *, '{fault['value']}' as \"{fault['name']}\" from t")
            f.with_suffix(".tmp.gz").replace(f)
    elif kind == "empty_batch":
        for table in DAILY_TABLES:
            f = find_file(dest, TABLES[table])
            edit_csv(f, f.with_suffix(".tmp.gz"), lambda con: "select * from t limit 0")
            f.with_suffix(".tmp.gz").replace(f)
    return dest


def faulted_project(fault):
    """Copy the dbt project to a temp folder and apply one exact text replacement."""
    tmp = Path(tempfile.mkdtemp(prefix="sr_fault_dbt_"))
    proj = tmp / "olist_dbt"
    shutil.copytree(ROOT / "host" / "olist_dbt", proj, ignore=shutil.ignore_patterns("target", "logs", "dbt_packages"))
    path = proj / fault["file"]
    text = path.read_text(encoding="utf-8")
    if text.count(fault["find"]) != 1:
        shutil.rmtree(tmp)
        raise SystemExit(f"code_edit: the find text must occur exactly once in {fault['file']} "
                         f"(found {text.count(fault['find'])})")
    path.write_text(text.replace(fault["find"], fault["replace"]), encoding="utf-8")
    return tmp, proj


def hold_lock():
    code = ("import duckdb, sys, time; c = duckdb.connect(sys.argv[1]); "
            "print('locked', flush=True); time.sleep(900)")
    p = subprocess.Popen([sys.executable, "-c", code, str(host.DB)], stdout=subprocess.PIPE, text=True)
    p.stdout.readline()   # wait until the lock is actually held
    return p


def run_fault_day(fault, day, pipeline):
    """Load `day` with `fault` planted (None = a clean day), then one archived dbt build named `pipeline`.
    Returns (dbt exit code, archive name, load error). Shared by benchmark mode and evaluation/make_benchmark.py."""
    kind, overlay, skip, project, tmp, locker = (fault or {}).get("kind"), None, (), None, None, None
    if kind in ("batch_edit", "rename_column", "add_column", "drop_file", "empty_batch", "duplicate_rows"):
        overlay = {str(day): build_overlay(fault, day)}
    elif kind == "skip_batch":
        skip = (str(day),)
    elif kind == "code_edit":
        tmp, project = faulted_project(fault)
    elif kind not in (None, "db_lock"):
        raise SystemExit(f"unknown fault kind {kind}")
    try:
        _, load_error = host.load_pending(day, allow_future=True, overlay=overlay, skip=skip)
        if kind == "db_lock":
            locker = hold_lock()
        code, name = host.run_dbt_archived(pipeline, "build", project=project, load_error=load_error)
    finally:
        if locker:
            locker.kill()
            locker.wait()
        if tmp:
            shutil.rmtree(tmp, ignore_errors=True)
    return code, name, load_error


def run_once(fault, keep):
    c = host.cfg()
    day = date.fromisoformat(c["day0"]) + timedelta(days=int(fault.get("day", 0)))
    host.cmd_reset(verify=False)
    if day > date.fromisoformat(c["day0"]):   # make the day before the fault the last good run
        _, err = host.load_pending(day - timedelta(days=1), allow_future=True)
        if err:
            raise SystemExit(f"setup load failed: {err}")
        host.run_dbt_archived(f"SETUP_{fault['id']}", "build")

    code, name, load_error = run_fault_day(fault, day, f"FAULT_{fault['id']}")

    archive_dir = Path(os.environ.get("SR_ARCHIVE_DIR", ROOT / "data" / "archive"))
    record = json.loads((archive_dir / name / "archive.json").read_text(encoding="utf-8")) if name else {}
    outcome = {"fault": fault["id"], "day": str(day), "archive": name, "dbt_exit": code,
               "status": record.get("status"), "load_error": (load_error or "").splitlines()[0] if load_error else None,
               "failing_nodes": sorted(n["unique_id"] for n in record.get("failing_nodes", [])),
               "counts": record.get("counts")}
    FAULT_DIR.mkdir(parents=True, exist_ok=True)
    with open(RUN_LOG, "a", encoding="utf-8") as f:
        f.write(json.dumps(outcome) + "\n")
    if not keep:
        host.cmd_reset(verify=False)
    return outcome


def signature(o):
    return (o["status"], o["load_error"], tuple(o["failing_nodes"]))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("fault_file")
    r.add_argument("--repeat", type=int, default=1)
    r.add_argument("--keep", action="store_true", help="leave the faulted state instead of resetting")
    a = ap.parse_args()
    fault = yaml.safe_load(Path(a.fault_file).read_text(encoding="utf-8"))
    outcomes = []
    for i in range(a.repeat):
        o = run_once(fault, keep=a.keep and i == a.repeat - 1)
        outcomes.append(o)
        print(f"run {i + 1}: {o['archive']}  status={o['status']}  failing={len(o['failing_nodes'])}"
              + (f"  load_error={o['load_error'][:90]}" if o["load_error"] else ""))
    same = len({signature(o) for o in outcomes}) == 1
    if a.repeat > 1:
        print(f"reproducible across {a.repeat} runs: {'YES' if same else 'NO'}")
    sys.exit(0 if same else 1)


if __name__ == "__main__":
    main()
