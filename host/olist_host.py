"""Host pipeline commands for the local DuckDB host and for Snowflake.

Local stand-ins for the Snowflake pieces:
    daily     = task graph SR_OLIST_DAILY: load every pending day, then one archived dbt build
    baseline  = baseline-v1 checksums + SR_BASELINE clone (here: a copy of the DuckDB file)
    reset     = CREATE OR REPLACE DATABASE ... CLONE SR_BASELINE (here: copy the file back)
    replay    = reset, then load and build day by day up to a date

Usage (from the project folder):
    python host/olist_host.py status
    python host/olist_host.py baseline [--force]
    python host/olist_host.py daily [--through 2026-11-05]
    python host/olist_host.py reset
    python host/olist_host.py replay --through 2026-11-04
    python host/olist_host.py checksum [--compare]

Snowflake (harness settings in the environment):
    python host/olist_host.py --host snowflake status
    python host/olist_host.py --host snowflake daily --through 2026-11-03
    python host/olist_host.py parity --through 2026-11-03      # Local reference vs Snowflake

Environment: SR_DUCKDB_PATH (default data/olist.duckdb), SR_ARCHIVE_DIR (default data/archive),
SR_HOST (local | snowflake).
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import duckdb
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
from load_raw_duckdb import LoadError, connect_ready, load_folder  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
DB = Path(os.environ.get("SR_DUCKDB_PATH", ROOT / "data" / "olist.duckdb")).resolve()
PREPARED = ROOT / "data" / "prepared"
CONFIG = ROOT / "host" / "config" / "olist.yml"
BASELINE_DB = ROOT / "data" / "baseline" / "olist_baseline.duckdb"
BASELINE_JSON = ROOT / "host" / "baseline" / "baseline-v1.json"
CHECKSUM_SCHEMAS = ("raw", "core", "marts")
VOLATILE = {"_loaded_at", "last_change_at", "loaded_at"}   # wall-clock load times differ between replays


def cfg():
    if not CONFIG.exists():
        raise SystemExit("host/config/olist.yml not found: run host/prepare_olist.py --day0 YYYY-MM-DD first")
    return yaml.safe_load(CONFIG.read_text())


def day_folder(d, overlay=None):
    if overlay and str(d) in overlay:
        return Path(overlay[str(d)])
    return PREPARED / "daily" / str(d)


def loaded_batch_dates(con):
    return {r[0] for r in con.execute("select distinct batch_date from raw.olist_load_log").fetchall()}


def init_db():
    DB.parent.mkdir(parents=True, exist_ok=True)
    with duckdb.connect(str(DB)) as con:
        con.execute((ROOT / "host" / "infra" / "duckdb" / "01_setup.sql").read_text(encoding="utf-8"))


def load_pending(through, allow_future=False, overlay=None, skip=(), verbose=False):
    """Load the snapshot (once) and every daily folder from Day 0 to `through`, oldest first.
    Returns (loaded_dates, error). Stops at the first folder that fails."""
    c = cfg()
    today = datetime.now(timezone.utc).date()
    if through > today and not allow_future:
        print(f"note: {through} is after today ({today}); loading only through today")
        through = today
    con = connect_ready(DB)
    done, error = [], None
    try:
        have = loaded_batch_dates(con)
        snap = date.fromisoformat(c["snapshot_batch_date"])
        if snap not in have:
            load_folder(con, PREPARED / "initial", snap, verbose=verbose)
            done.append(snap)
        d = date.fromisoformat(c["day0"])
        while d <= through:
            if d not in have and str(d) not in skip:
                folder = day_folder(d, overlay)
                if not folder.exists():
                    raise LoadError(f"no prepared batch for {d}")
                load_folder(con, folder, d, verbose=verbose)
                done.append(d)
            d += timedelta(days=1)
    except LoadError as e:
        error = str(e)
    finally:
        con.close()
    return done, error


def run_dbt_archived(pipeline, *dbt_args, project=None, load_error=None, target=None):
    """Run dbt through the archiver; returns (exit_code, archive_name). A load error is recorded
    in the archive and makes the run FAIL even if dbt itself passes on the stale data.
    target=None/'local' builds DuckDB; target='dev' builds Snowflake (needs the harness settings)."""
    env = dict(os.environ, SR_DUCKDB_PATH=str(DB))
    env.pop("SR_LOAD_ERROR", None)
    if project:
        env["SR_DBT_PROJECT"] = str(project)
    if load_error:
        env["SR_LOAD_ERROR"] = load_error
    target_args = ["--dbt-target", target] if target else []
    res = subprocess.run([sys.executable, str(ROOT / "host" / "archive_run.py"), "run", "--pipeline", pipeline,
                          *target_args, *dbt_args], cwd=ROOT, env=env, capture_output=True, text=True)
    name = next((ln.split()[1] for ln in res.stdout.splitlines() if ln.startswith("archived ")), None)
    if name is None:
        print(res.stdout[-3000:], res.stderr[-3000:])
    return res.returncode, name


def checksums(db=None):
    """{schema.table: [rows, hash]} over every column except load times; `db` defaults to the host database.
    Opened read-only, so taking a checksum never changes what it measures."""
    with duckdb.connect(str(db or DB), read_only=True) as con:
        tables = con.execute(f"""select table_schema, table_name from information_schema.tables
            where table_type = 'BASE TABLE' and table_schema in {CHECKSUM_SCHEMAS} order by 1, 2""").fetchall()
        out = {}
        for schema, table in tables:
            cols = [r[0] for r in con.execute(f"""select column_name from information_schema.columns
                where table_schema = '{schema}' and table_name = '{table}' order by ordinal_position""").fetchall()]
            keep = ", ".join(f'"{c}"' for c in cols if c not in VOLATILE)
            n, h = con.execute(f'select count(*), coalesce(sum(hash(s)), 0) from (select {keep} from "{schema}"."{table}") s').fetchone()
            out[f"{schema}.{table}"] = [n, str(h)]
        return out


def cmd_status():
    c = cfg()
    today = datetime.now(timezone.utc).date()
    print(f"Day 0 {c['day0']} | snapshot batch {c['snapshot_batch_date']} | database {DB}")
    if not DB.exists():
        print("no database yet: run `baseline`")
        return 0
    with duckdb.connect(str(DB), read_only=True) as con:
        have = sorted(d for d in loaded_batch_dates(con) if str(d) >= c["day0"])
    last = have[-1] if have else None
    pending = (today - (last or date.fromisoformat(c["day0"]) - timedelta(days=1))).days
    print(f"daily batches loaded: {len(have)} (last {last}); pending through today: {max(pending, 0)}")
    print(f"baseline: {'present' if BASELINE_DB.exists() else 'missing'}")
    return 0


def cmd_baseline(force):
    if BASELINE_DB.exists() and not force:
        raise SystemExit(f"{BASELINE_DB} exists; use --force to rebuild it")
    if DB.exists():
        aside = DB.with_name(f"{DB.stem}_before_baseline_{datetime.now():%Y%m%d%H%M%S}.duckdb")
        DB.rename(aside)
        print(f"moved the existing database aside to {aside.name}")
    init_db()
    c = cfg()
    _, err = load_pending(date.fromisoformat(c["snapshot_batch_date"]))
    if err:
        raise SystemExit(err)
    code, name = run_dbt_archived("OLIST_BASELINE", "build", "--full-refresh")
    print(f"baseline build: {name} (exit {code})")
    if code != 0:
        raise SystemExit("the baseline build must pass before it can be the baseline")
    sums = checksums()
    BASELINE_JSON.parent.mkdir(parents=True, exist_ok=True)
    BASELINE_JSON.write_text(json.dumps({"day0": c["day0"], "built_from": "snapshot only",
                                         "archive": name, "tables": sums}, indent=1))
    BASELINE_DB.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(DB, BASELINE_DB)
    print(f"baseline-v1 saved: {len(sums)} tables checksummed -> {BASELINE_JSON.relative_to(ROOT)}")
    return 0


def cmd_reset(verify=True):
    if not BASELINE_DB.exists():
        raise SystemExit("no baseline: run `baseline` first")
    wal = DB.with_suffix(DB.suffix + ".wal")
    for attempt in range(6):    # a lock holder that just exited, or a virus scan, can keep the file busy briefly
        try:
            if wal.exists():
                wal.unlink()
            shutil.copyfile(BASELINE_DB, DB)
            break
        except PermissionError:
            if attempt == 5:
                raise
            import time
            time.sleep(2 * (attempt + 1))
    if verify:
        expected = json.loads(BASELINE_JSON.read_text())["tables"]
        if checksums() != expected:
            raise SystemExit("reset FAILED: checksums differ from baseline-v1")
        print("reset to baseline-v1: checksums match")
    return 0


def cmd_daily(through, allow_future=False):
    loaded, err = load_pending(through, allow_future)
    print(f"loaded {len(loaded)} batch(es): {', '.join(map(str, loaded)) or 'none'}")
    if err:
        print(f"LOAD FAILED: {err}")
    code, name = run_dbt_archived("OLIST_DAILY", "build", load_error=err)
    print(f"build: {name} (exit {code})")
    return code or (1 if err else 0)


def cmd_replay(through, build_each_day=True):
    cmd_reset()
    c = cfg()
    d, worst = date.fromisoformat(c["day0"]), 0
    while d <= through:
        loaded, err = load_pending(d, allow_future=True)
        if err:
            print(f"{d}: LOAD FAILED: {err}")
            return 1
        if build_each_day:
            code, name = run_dbt_archived("OLIST_DAILY", "build")
            print(f"{d}: loaded {len(loaded)} batch, build {name} (exit {code})")
            worst = max(worst, code)
        d += timedelta(days=1)
    if not build_each_day:
        worst, name = run_dbt_archived("OLIST_DAILY", "build")
        print(f"build after replay: {name} (exit {worst})")
    return worst


def cmd_checksum(compare):
    sums = checksums()
    if not compare:
        print(json.dumps(sums, indent=1))
        return 0
    base = json.loads(BASELINE_JSON.read_text())["tables"]
    diff = sorted(k for k in set(sums) | set(base) if sums.get(k) != base.get(k))
    print("matches baseline-v1" if not diff else "differs from baseline-v1 in: " + ", ".join(diff))
    return 0 if not diff else 1


# --- Snowflake host --------------------------------------------------------------------------

def sf_host():
    from hosts import SnowflakeHost
    return SnowflakeHost()


def cmd_status_sf():
    c = cfg()
    sf = sf_host()
    try:
        have = sorted(d for d in sf.loaded_batch_dates())
        rows = sf.q("select count(*) from SR_PROD.RAW.OLIST_ORDERS")[0][0]
    finally:
        sf.close()
    daily = [d for d in have if str(d) >= c["day0"]]
    print(f"Snowflake host | Day 0 {c['day0']} | snapshot {'loaded' if any(str(d) == c['snapshot_batch_date'] for d in have) else 'not loaded'}")
    print(f"daily batches loaded: {len(daily)} (last {daily[-1] if daily else None}) | RAW orders rows: {rows}")
    return 0


def cmd_daily_sf(through, allow_future=False):
    """Load every pending day up to `through` into SR_PROD.RAW, then one archived dbt build (--target dev)."""
    sf = sf_host()
    try:
        loaded, err = sf.load_pending(cfg(), through, allow_future)
    finally:
        sf.close()
    print(f"loaded {len(loaded)} batch(es): {', '.join(map(str, loaded)) or 'none'}")
    if err:
        print(f"LOAD FAILED: {err}")
    code, name = run_dbt_archived("OLIST_SF_DAILY", "build", load_error=err, target="dev")
    print(f"build: {name} (exit {code})")
    return code or (1 if err else 0)


BASELINE_JSON_SF = ROOT / "host" / "baseline" / "baseline-v1-snowflake.json"


def cmd_baseline_sf(force):
    """Snapshot-only build on Snowflake, checksums, then SR_BASELINE = clone of SR_PROD."""
    c = cfg()
    snap = date.fromisoformat(c["snapshot_batch_date"])
    sf = sf_host()
    try:
        exists = bool(sf.q("show databases like 'SR_BASELINE'"))
        if exists and not force:
            raise SystemExit("SR_BASELINE exists; use --force to rebuild it")
        days = sf.loaded_batch_dates()
        if days - {snap}:
            if not force:
                raise SystemExit("SR_PROD.RAW holds daily batches; use --force to empty RAW and rebuild from the snapshot")
            sf.truncate_raw()
            print("RAW emptied (baseline --force)")
        _, err = sf.load_pending(c, snap)
        if err:
            raise SystemExit(err)
    finally:
        sf.close()
    code, name = run_dbt_archived("OLIST_SF_BASELINE", "build", "--full-refresh", target="dev")
    print(f"baseline build: {name} (exit {code})")
    if code != 0:
        raise SystemExit("the baseline build must pass before it can be the baseline")
    sf = sf_host()
    try:
        sums = sf.checksums()
        sf.make_baseline_clone()
        sf.regrant_read()
    finally:
        sf.close()
    BASELINE_JSON_SF.write_text(json.dumps({"day0": c["day0"], "platform": "snowflake", "built_from": "snapshot only",
                                            "archive": name, "tables": sums}, indent=1))
    print(f"baseline-v1 (Snowflake) saved: {len(sums)} tables checksummed -> {BASELINE_JSON_SF.relative_to(ROOT)}; "
          "SR_BASELINE = clone of SR_PROD")
    return 0


def cmd_reset_sf(verify=True):
    sf = sf_host()
    try:
        sf.reset()
        if verify:
            expected = json.loads(BASELINE_JSON_SF.read_text())["tables"]
            got = sf.checksums()
            diff = sorted(k for k in set(got) | set(expected) if got.get(k) != expected.get(k))
            if diff:
                raise SystemExit("reset FAILED: checksums differ from baseline-v1 (Snowflake) in: " + ", ".join(diff))
            print("reset to baseline-v1 (Snowflake): checksums match")
        if not sf.future_grants_ok():
            print("WARNING: SR_READ_ROLE lost its future grants in SR_PROD after the clone (check V-4); "
                  "run host/infra/snowflake/04_reset_grants.sql as your admin login")
    finally:
        sf.close()
    return 0


def cmd_checksum_sf(compare):
    sf = sf_host()
    try:
        sums = sf.checksums()
    finally:
        sf.close()
    if not compare:
        print(json.dumps(sums, indent=1))
        return 0
    base = json.loads(BASELINE_JSON_SF.read_text())["tables"]
    diff = sorted(k for k in set(sums) | set(base) if sums.get(k) != base.get(k))
    print("matches baseline-v1 (Snowflake)" if not diff else "differs from baseline-v1 (Snowflake) in: " + ", ".join(diff))
    return 0 if not diff else 1


def cmd_replay_sf(through, build_each_day=True):
    cmd_reset_sf()
    c = cfg()
    d, worst = date.fromisoformat(c["day0"]), 0
    while d <= through:
        sf = sf_host()
        try:
            loaded, err = sf.load_pending(c, d, allow_future=True)
        finally:
            sf.close()
        if err:
            print(f"{d}: LOAD FAILED: {err}")
            return 1
        if build_each_day:
            code, name = run_dbt_archived("OLIST_SF_DAILY", "build", target="dev")
            print(f"{d}: loaded {len(loaded)} batch, build {name} (exit {code})")
            worst = max(worst, code)
        d += timedelta(days=1)
    if not build_each_day:
        worst, name = run_dbt_archived("OLIST_SF_DAILY", "build", target="dev")
        print(f"build after replay: {name} (exit {worst})")
    return worst


def cmd_parity(through):
    """Build a Local reference for the same days (a throwaway DuckDB copy of baseline-v1),
    then compare row counts and numeric sums of RAW, CORE and MARTS with Snowflake."""
    import tempfile
    from hosts import compare_metrics, duckdb_metrics
    from load_raw_duckdb import connect_ready as _connect
    work = Path(tempfile.mkdtemp(prefix="sr_parity_"))
    ref = work / "reference.duckdb"
    shutil.copyfile(BASELINE_DB, ref)
    c = cfg()
    con = _connect(ref)
    try:
        d = date.fromisoformat(c["day0"])
        while d <= through:
            load_folder(con, day_folder(d), d, verbose=False)
            d += timedelta(days=1)
    finally:
        con.close()
    env = dict(os.environ, SR_DUCKDB_PATH=str(ref))
    res = subprocess.run([sys.executable, str(ROOT / "host" / "dbt_run.py"), "build", "--target", "local",
                          "--target-path", str(work / "target"), "--log-path", str(work / "logs")],
                         cwd=ROOT / "host" / "olist_dbt", env=env, capture_output=True, text=True)
    if res.returncode not in (0, 1):
        print(res.stdout[-2000:], res.stderr[-2000:])
        raise SystemExit("local reference build failed")
    local = duckdb_metrics(ref)
    sf = sf_host()
    try:
        snow = sf.table_metrics()
    finally:
        sf.close()
    diffs = compare_metrics(local, snow)
    shutil.rmtree(work, ignore_errors=True)
    print(f"compared {len(local)} Local tables with {len(snow)} Snowflake tables (RAW, CORE, MARTS) through {through}")
    if diffs:
        print(f"PARITY FAILED: {len(diffs)} differences")
        for line in diffs[:40]:
            print("  " + line)
        return 1
    print("PARITY OK: row counts and numeric sums match (tolerance 0.01)")
    return 0


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--host", choices=("local", "snowflake"), default=os.environ.get("SR_HOST", "local"),
                    help="which platform the command works on (default: local, or SR_HOST)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("parity", help="compare Snowflake with a Local reference build through a date")
    p.add_argument("--through", type=date.fromisoformat, required=True)
    sub.add_parser("status")
    b = sub.add_parser("baseline")
    b.add_argument("--force", action="store_true")
    sub.add_parser("reset")
    d = sub.add_parser("daily")
    d.add_argument("--through", type=date.fromisoformat, default=datetime.now(timezone.utc).date())
    d.add_argument("--allow-future", action="store_true")
    r = sub.add_parser("replay")
    r.add_argument("--through", type=date.fromisoformat, required=True)
    r.add_argument("--build-at-end", action="store_true", help="one build after loading all days")
    c = sub.add_parser("checksum")
    c.add_argument("--compare", action="store_true")
    a = ap.parse_args()
    if a.cmd == "parity":
        sys.exit(cmd_parity(a.through))
    if a.host == "snowflake":
        if a.cmd == "status":
            sys.exit(cmd_status_sf())
        if a.cmd == "daily":
            sys.exit(cmd_daily_sf(a.through, a.allow_future))
        if a.cmd == "baseline":
            sys.exit(cmd_baseline_sf(a.force))
        if a.cmd == "reset":
            sys.exit(cmd_reset_sf())
        if a.cmd == "checksum":
            sys.exit(cmd_checksum_sf(a.compare))
        sys.exit(cmd_replay_sf(a.through, not a.build_at_end))
    if a.cmd == "status":
        sys.exit(cmd_status())
    if a.cmd == "baseline":
        sys.exit(cmd_baseline(a.force))
    if a.cmd == "reset":
        sys.exit(cmd_reset())
    if a.cmd == "daily":
        sys.exit(cmd_daily(a.through, a.allow_future))
    if a.cmd == "replay":
        sys.exit(cmd_replay(a.through, not a.build_at_end))
    sys.exit(cmd_checksum(a.compare))


if __name__ == "__main__":
    main()
