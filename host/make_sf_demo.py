"""Build the Snowflake demo incidents (SFBENCH_51 and up): one planted fault per incident, run through the real
pipeline and archived like any other run.

The planted faults and which incident has which are the ground truth. They live in the hidden .ground_truth/ folder,
which the incident run cannot see. The builder writes the incident list to .ground_truth/runs.jsonl and index.yml.

per incident : SR_PROD = clone of SR_WARM -> load the clean days before the incident day -> load the incident day
                   with one fault (.ground_truth/faults/) -> archived dbt build (pipeline SFBENCH_nn, --target dev,
                   published to RUN_ARCHIVE / RUN_LOG) -> snapshot SR_BENCH_nn (read access for SR_READ_ROLE)

Days: demo k (1-based, faults in file-name order) uses day0 + 18 + k. The warm-up database SR_WARM must already exist
in Snowflake; data/sf_bench/warmups.json records it.

Runs as SR_HARNESS_USER (writes to Snowflake), so YOU run it, in Docker, through scripts\\build_demo.ps1:
    python host/make_sf_demo.py list                         # faults, ids, days (no Snowflake)
    python host/make_sf_demo.py status                       # built or missing (no Snowflake)
    python host/make_sf_demo.py run --only SFBENCH_53        # build one
    python host/make_sf_demo.py run --rebuild SFBENCH_52     # build again (newest archive wins)
Needs SNOWFLAKE_ACCOUNT, SR_HARNESS_KEY_PATH, SR_HARNESS_KEY_PASSPHRASE.
"""
import argparse
import json
import os
import re
import shutil
import sys
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WORK = ROOT / "data" / "sf_bench"
os.environ.setdefault("SR_ARCHIVE_DIR", str(WORK / "archive"))          # local copies of the sealed runs
sys.path.insert(0, str(ROOT / "host"))

import yaml  # noqa: E402

import fault_injector as fi  # noqa: E402
import olist_host as host  # noqa: E402

# Faulted day copies live under a neutral folder: the loader quotes this path in its error text, which is archived
# and read by Detect, so the folder may not name the fault.
fi.FAULT_DIR = WORK / "batches"

# Ground truth (which fault is planted where) lives in the hidden, git-ignored .ground_truth/ folder. It is masked in
# the sr1 container that resolves incidents; only the builder service mounts it (docker-compose.yml).
GROUND_TRUTH = ROOT / ".ground_truth"
DEMO_FAULTS = GROUND_TRUTH / "faults"
PUBLIC = GROUND_TRUTH / "index.yml"
RUNS = GROUND_TRUTH / "runs.jsonl"
FIRST_OFFSET = 18                      # the benchmark incidents use day0 + 7 .. day0 + 18; demos come after
FIRST_NUMBER = 51                      # demos start at SFBENCH_51 (the benchmark is SFBENCH_01..12)
CLASSES = ("CODE", "SOURCE", "SYSTEM")
SUPPORTED = {"batch_edit", "duplicate_rows", "empty_batch", "drop_file", "add_column", "rename_column",
             "skip_batch", "code_edit"}


def demo_plan() -> dict:
    """{SFBENCH_nn: {fault, expected_class, kind, description, day_offset}} in file-name order. No Snowflake."""
    out = {}
    if not any(DEMO_FAULTS.glob("DM-*.yml")):
        raise SystemExit(f"no faults in {DEMO_FAULTS}: the ground truth is hidden from the sr1 service; "
                         "use scripts/build_demo.ps1 (builder service)")
    for k, f in enumerate(sorted(DEMO_FAULTS.glob("DM-*.yml")), start=1):
        fault = yaml.safe_load(f.read_text(encoding="utf-8"))
        cls = fault.get("expected_class")
        if cls not in CLASSES:
            raise SystemExit(f"{f.name}: expected_class must be one of {CLASSES} (demo faults are not DATA)")
        if fault.get("id") != f.stem:
            raise SystemExit(f"{f.name}: id must equal the file name")
        out[f"SFBENCH_{FIRST_NUMBER + k - 1:02d}"] = {"fault": f.stem, "expected_class": cls, "kind": fault["kind"],
                                                       "description": fault.get("description", ""),
                                                       "day_offset": FIRST_OFFSET + k}
    return out


def snapshot_name(inc_id: str) -> str:
    n = int(inc_id.split("_")[1])
    if n < FIRST_NUMBER:
        raise ValueError(f"{inc_id} is in the scored benchmark range")
    return f"SR_BENCH_{n:02d}"


def produced() -> dict:
    if not RUNS.exists():
        return {}
    return {r["id"]: r for r in map(json.loads, RUNS.read_text(encoding="utf-8").splitlines()) if r.get("archive")}


def write_public(plan: dict, done: dict) -> None:
    out = {"incidents": {}}
    for i, p in sorted(plan.items()):
        r = done.get(i, {})
        out["incidents"][i] = {"fault": p["fault"], "expected_class": p["expected_class"], "kind": p["kind"],
                               "description": p["description"], "snapshot": snapshot_name(i),
                               "archive": r.get("archive"), "status": r.get("status"), "day": r.get("day")}
    PUBLIC.write_text("# Snowflake DEMO incidents: GROUND TRUTH, hidden from the incident run. Built by host/make_sf_demo.py.\n" +
                      yaml.safe_dump(out, sort_keys=True), encoding="utf-8")


# ---------------------------------------------------------------- Snowflake helpers
def grant_read(sf, db):
    sf.q(f"grant usage on database {db} to role SR_READ_ROLE")
    sf.q(f"grant usage on all schemas in database {db} to role SR_READ_ROLE")
    sf.q(f"grant select on all tables in database {db} to role SR_READ_ROLE")
    sf.q(f"grant select on all views in database {db} to role SR_READ_ROLE")


def restore_prod_from(sf, source):
    sf.q(f"create or replace database SR_PROD clone {source}")
    sf.regrant_read()
    sf.q("merge into SR_ADMIN.OPS.HOST_STATE s using (select 'snowflake' p) n on s.platform = n.p "
         "when matched then update set last_loaded = (select max(batch_date) from SR_PROD.RAW.OLIST_LOAD_LOG), "
         "updated_at = SYSDATE()")


def _printf_to_snowflake(sql: str) -> str:
    """printf('%.Nf', expr) -> TO_VARCHAR(ROUND(expr, N), 'FM…0.00'); other text unchanged."""
    out, i, low = [], 0, sql.lower()
    while True:
        j = low.find("printf(", i)
        if j < 0:
            return "".join(out) + sql[i:]
        depth, k, args, start = 0, j + len("printf("), [], j + len("printf(")
        while k < len(sql):
            ch = sql[k]
            if ch == "(":
                depth += 1
            elif ch == ")":
                if depth == 0:
                    break
                depth -= 1
            elif ch == "," and depth == 0:
                args.append(sql[start:k])
                start = k + 1
            k += 1
        args.append(sql[start:k])
        fmt = args[0].strip().strip("'")
        if len(args) != 2 or not (fmt.startswith("%.") and fmt.endswith("f")):
            raise SystemExit(f"cannot translate printf for Snowflake: {sql[j:k + 1]}")
        n = int(fmt[2:-1])
        mask = "FM999999999990" + ("." + "0" * n if n else "")
        out.append(sql[i:j] + f"TO_VARCHAR(ROUND({args[1].strip()}, {n}), '{mask}')")
        i = k + 1


_DAY = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_ROWID_PICK = re.compile(r"rowid\s+in\s*\(\s*select\s+rowid\s+from\s+t\s+order\s+by\s+([\w\s,]+?)\s+limit\s+(\d+)\s*\)",
                         re.I)


def _batch_refs(sql: str, table: str, day: str) -> str:
    """DuckDB fault SQL may name the day's file as table `t` and pick rows by `rowid`; neither exists in Snowflake."""
    if not _DAY.match(str(day)):
        raise SystemExit(f"unexpected batch day: {day!r}")
    batch = f"(select * from {table} where _BATCH_DATE = '{day}') t"
    sql = _ROWID_PICK.sub(lambda m: f"({m.group(1).strip()}) in (select {m.group(1).strip()} from {batch} "
                                    f"order by {m.group(1).strip()} limit {m.group(2)})", sql)
    if re.search(r"\browid\b", sql, re.I):
        raise SystemExit(f"cannot translate rowid for Snowflake: {sql}")
    return re.sub(r"\bfrom\s+t\b(?!\s*\.)", f"from {batch}", sql, flags=re.I)


def _sf_fragment(sql: str, table: str = "", day: str = "") -> str:
    sql = _printf_to_snowflake(sql)
    if table:
        sql = _batch_refs(sql, table, day)
    return sql.replace("%", "%%")


def plant_after_load(sf, fault, day):
    """batch_edit / duplicate_rows / empty_batch: change the loaded day's RAW rows with SQL. Returns rows affected."""
    kind, cur = fault["kind"], sf.connect().cursor()
    if kind == "empty_batch":
        n = 0
        for t in fi.DAILY_TABLES:
            n += cur.execute(f"delete from SR_PROD.RAW.{t.upper()} where _BATCH_DATE = %s", (str(day),)).rowcount or 0
        cur.execute("update SR_PROD.RAW.OLIST_LOAD_LOG set ROW_COUNT = 0 where BATCH_DATE = %s and TABLE_NAME in (" +
                    ", ".join(["%s"] * len(fi.DAILY_TABLES)) + ")", (str(day), *fi.DAILY_TABLES))
        return n
    table = f"SR_PROD.RAW.{fault['table'].upper()}"
    where = _sf_fragment(fault.get("where", "true"), table, str(day))
    if kind == "batch_edit":
        return cur.execute(f"update {table} set {_sf_fragment(fault['set'])} where _BATCH_DATE = %s and ({where})",
                           (str(day),)).rowcount or 0
    if kind == "duplicate_rows":
        copies, change = int(fault.get("copies", 1)), fault.get("set")
        cur.execute(f"create or replace temporary table SR_PROD.RAW.SR_TMP_DUP as select * from {table} "
                    f"where _BATCH_DATE = %s and ({where})", (str(day),))
        if change:
            cur.execute(f"update SR_PROD.RAW.SR_TMP_DUP set {_printf_to_snowflake(change)}")
        n = 0
        for _ in range(copies):
            n += cur.execute(f"insert into {table} select * from SR_PROD.RAW.SR_TMP_DUP").rowcount or 0
        cur.execute("drop table if exists SR_PROD.RAW.SR_TMP_DUP")
        return n
    raise SystemExit(f"plant_after_load: unexpected kind {kind}")


# ---------------------------------------------------------------- build
def build_demo(c, inc_id: str, p: dict) -> None:
    fault = yaml.safe_load((DEMO_FAULTS / f"{p['fault']}.yml").read_text(encoding="utf-8"))
    kind = fault["kind"]
    if kind not in SUPPORTED:
        raise SystemExit(f"{inc_id}: kind {kind!r} is not supported on Snowflake")
    day = date.fromisoformat(c["day0"]) + timedelta(days=p["day_offset"])
    sf = host.sf_host()
    project, tmp, err, affected = None, None, None, None
    try:
        restore_prod_from(sf, "SR_WARM")
        _, err = sf.load_pending(c, day - timedelta(days=1), allow_future=True)
        if err:
            raise SystemExit(f"{inc_id}: clean days failed to load: {err}")
        if kind in ("drop_file", "add_column", "rename_column"):
            local = fi.build_overlay(fault, day)
            _, err = sf.load_pending(c, day, allow_future=True, overlay={str(day): (local, "@unused")})
        elif kind == "skip_batch":
            _, err = sf.load_pending(c, day, allow_future=True, skip=(str(day),))
        else:
            _, err = sf.load_pending(c, day, allow_future=True)
            if err:
                raise SystemExit(f"{inc_id}: the incident day failed to load before the fault was planted")
            if kind in ("batch_edit", "duplicate_rows", "empty_batch"):
                affected = plant_after_load(sf, fault, day)
                if not affected:
                    raise SystemExit(f"{inc_id}: the fault changed 0 rows")
        if kind == "code_edit":
            tmp, project = fi.faulted_project(fault)
    finally:
        sf.close()
    try:
        code, name = host.run_dbt_archived(inc_id, "build", project=project, load_error=err, target="dev")
    finally:
        if tmp:
            shutil.rmtree(tmp, ignore_errors=True)
    if not name:
        raise SystemExit(f"{inc_id}: dbt did not archive a run")
    snap = snapshot_name(inc_id)
    sf = host.sf_host()
    try:
        sf.q(f"create or replace database {snap} clone SR_PROD")
        grant_read(sf, snap)
    finally:
        sf.close()
    status = "FAIL" if name.endswith("__FAIL") else "PASS"
    RUNS.parent.mkdir(parents=True, exist_ok=True)
    with RUNS.open("a", encoding="utf-8") as f:
        f.write(json.dumps({"id": inc_id, "fault": p["fault"], "expected_class": p["expected_class"], "kind": kind,
                            "file": fault.get("file") or fault.get("table") or "",
                            "description": p["description"], "archive": name, "snapshot": snap, "day": str(day),
                            "dbt_exit": code, "status": status, "load_error": bool(err),
                            "rows_changed": affected}) + "\n")
    print(f"{inc_id}: {p['fault']} ({p['expected_class']}) -> {name} (snapshot {snap}, {status})")


def cmd_list():
    for i, p in demo_plan().items():
        print(f"{i}  {p['expected_class']:<7} {p['fault']:<13} {p['kind']:<14} day0+{p['day_offset']}  {p['description']}")


def cmd_run(only, rebuild=()):
    c, plan = host.cfg(), demo_plan()
    if not (WORK / "warmups.json").exists():
        raise SystemExit("no warm-ups (SR_WARM) recorded in data/sf_bench/warmups.json")
    unknown = [i for i in [*(only or []), *rebuild] if i not in plan]
    if unknown:
        raise SystemExit(f"unknown demo incident(s): {unknown}")
    done = produced()
    todo = [i for i in sorted(plan) if (i not in done or i in rebuild) and (not only or i in only)]
    print(f"{len(todo)} demo incident(s) to build")
    try:
        for i in todo:
            build_demo(c, i, plan[i])
    finally:
        sf = host.sf_host()                          # leave SR_PROD as the warm state
        try:
            restore_prod_from(sf, "SR_WARM")
        finally:
            sf.close()
        write_public(plan, produced())
    print(f"done; public index: {PUBLIC.relative_to(ROOT)}")


def cmd_status():
    plan, done = demo_plan(), produced()
    for i, p in plan.items():
        r = done.get(i)
        print(f"{i}  {p['expected_class']:<7} {'built' if r else 'missing':<8} {r['archive'] if r else ''}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list")
    r = sub.add_parser("run")
    r.add_argument("--only", nargs="*")
    r.add_argument("--rebuild", nargs="*", default=[])
    sub.add_parser("status")
    a = ap.parse_args()
    {"list": cmd_list, "status": cmd_status}.get(a.cmd, lambda: cmd_run(a.only, a.rebuild))()


if __name__ == "__main__":
    main()
