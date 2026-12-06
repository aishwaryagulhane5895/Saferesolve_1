"""Run archiver: run dbt and save every artifact of that run.

Each dbt invocation writes into its own fresh target and log folder, so the archive holds
exactly that run's files, never leftovers from an earlier run. The run is then saved,
write-once, to

    data/archive/<PIPELINE>__<UTC start, YYYYMMDDTHHMMSS.mmmZ>__<PASS|FAIL>/
        archive.json        run id, command, times, status, counts, failing nodes, file hashes
        target/             run_results.json, manifest.json, sources.json, catalog.json,
                            semantic_manifest.json, graph_summary.json, compiled/, run/, ...
        logs/dbt.log
        audit_rows/<test>.csv   up to 100 failing rows per failed or warned test (local target)
        vitals.json         business metrics of the newest batch, captured before sealing (host/vitals.py)

and one line is appended to data/archive/index.jsonl (the local stand-in for RUN_LOG).
PASS and FAIL runs are both archived: diagnosis compares a failure with the last success.
Timestamps are UTC and come from dbt itself (invocation_started_at / generated_at).

Usage (from the project folder; arguments after "run" go straight to dbt):
    python host/archive_run.py run build
    python host/archive_run.py run build --full-refresh --select tag:core
    python host/archive_run.py run source freshness
    python host/archive_run.py list
    python host/archive_run.py verify <folder name>     # re-hash, detect tampering

The exit code of "run" is dbt's own exit code, so callers and schedulers still see failures.
On Snowflake, the same layout is published to RUN_ARCHIVE and RUN_LOG.
"""
import argparse
import csv
import hashlib
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

import duckdb

sys.path.insert(0, str(Path(__file__).resolve().parent))
import vitals  # noqa: E402  (host/vitals.py)

ROOT = Path(__file__).resolve().parent.parent
PROJECT = Path(os.environ.get("SR_DBT_PROJECT", ROOT / "host" / "olist_dbt"))   # the fault injector points this at a faulted copy
ARCHIVE = Path(os.environ.get("SR_ARCHIVE_DIR", ROOT / "data" / "archive"))
# dbt through Python (host/dbt_run.py), not the dbt.exe launcher that Windows Defender blocks
DBT = [sys.executable, str(Path(__file__).resolve().parent / "dbt_run.py")]
FAILED = {"error", "fail", "runtime error"}
SKIP_FILES = {"partial_parse.msgpack"}   # dbt's parse cache, not an artifact
AUDIT_ROW_CAP = 100


def long_path(p):
    """On Windows, use the \\\\?\\ form so paths longer than 260 characters still work
    (dbt's compiled test files have long names)."""
    p = Path(p).resolve()
    return Path("\\\\?\\" + str(p)) if os.name == "nt" and not str(p).startswith("\\\\?\\") else p


def utc_stamp(iso):
    """'2026-11-26T13:45:14.441122Z' -> '20261126T134514.441Z' (sortable, filename-safe)."""
    dt = datetime.fromisoformat(iso.replace("Z", "+00:00")).astimezone(timezone.utc)
    return dt.strftime("%Y%m%dT%H%M%S.") + f"{dt.microsecond // 1000:03d}Z"


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def git_commit():
    try:
        out = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True)
        return out.stdout.strip() or None
    except OSError:
        return None


def summarise(run_dir, exit_code, started_fallback):
    """Read run_results.json (or sources.json for `dbt source freshness`) into the summary."""
    candidates = [run_dir / "target" / n for n in ("run_results.json", "sources.json")]
    rr_path = next((p for p in candidates if p.exists()), None)
    if rr_path is None:   # dbt stopped before running anything (e.g. a compile error)
        failed = exit_code != 0
        return {"started_at": started_fallback,
                "finished_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ"),
                "invocation_id": None, "dbt_version": None, "command": None,
                "status": "FAIL" if failed else "PASS",
                "status_reason": (f"dbt exited with code {exit_code} and wrote no results file"
                                  if failed else "command produces no results file"),
                "counts": {}, "failing_nodes": [], "elapsed_seconds": None}, []
    rr = json.loads(rr_path.read_text(encoding="utf-8"))
    results = rr["results"]
    counts = {}
    for r in results:
        counts[r["status"]] = counts.get(r["status"], 0) + 1
    failing = [{"unique_id": r["unique_id"], "status": r["status"], "failures": r.get("failures"),
                "message": (r.get("message") or r.get("error") or "")[:2000]}
               for r in results if r["status"] in FAILED]
    failed = bool(failing) or exit_code != 0
    meta = rr["metadata"]
    return {"started_at": meta.get("invocation_started_at") or started_fallback,
            "finished_at": meta["generated_at"], "invocation_id": meta["invocation_id"],
            "dbt_version": meta["dbt_version"], "command": rr.get("args", {}).get("invocation_command"),
            "status": "FAIL" if failed else "PASS",
            "status_reason": "failing nodes" if failing else (f"dbt exit code {exit_code}" if failed else "ok"),
            "counts": counts, "failing_nodes": failing,
            "elapsed_seconds": round(rr.get("elapsed_time", 0), 3)}, results


def save_audit_rows(results, dest, db_path):
    """Copy up to AUDIT_ROW_CAP stored failing rows of each failed or warned test (DuckDB only)."""
    wanted = [r for r in results if r["unique_id"].startswith("test.")
              and r["status"] in FAILED | {"warn"} and r.get("relation_name")]
    if not wanted or not Path(db_path).exists():
        return []
    saved = []
    dest.mkdir()
    with duckdb.connect(str(db_path), read_only=True) as con:
        for r in wanted:
            name = r["relation_name"].split(".")[-1].strip('"')   # the audit table's own name
            try:
                cur = con.execute(f"select * from {r['relation_name']} limit {AUDIT_ROW_CAP}")
            except duckdb.Error:
                continue
            with open(dest / f"{name}.csv", "w", newline="", encoding="utf-8") as f:
                w = csv.writer(f)
                w.writerow([c[0] for c in cur.description])
                w.writerows(cur.fetchall())
            saved.append(name)
    return saved


def save_audit_rows_snowflake(results, dest):
    """Same as save_audit_rows, reading SR_PROD.AUDIT on Snowflake right after the run (the next run
    overwrites those tables). Uses SR_READ_USER when its key is set, else the harness user dbt ran as."""
    wanted = [r for r in results if r["unique_id"].startswith("test.")
              and r["status"] in FAILED | {"warn"} and r.get("relation_name")]
    if not wanted:
        return []
    who = "READ" if os.environ.get("SR_READ_KEY_PATH") else "HARNESS"
    user, role = f"SR_{who}_USER", f"SR_{who}_ROLE"
    dest.mkdir()
    try:
        import snowflake.connector
        con = snowflake.connector.connect(
            account=os.environ["SNOWFLAKE_ACCOUNT"], user=user, role=role, warehouse="SR_XS_WH",
            authenticator="SNOWFLAKE_JWT", private_key_file=os.environ[f"SR_{who}_KEY_PATH"],
            private_key_file_pwd=os.environ[f"SR_{who}_KEY_PASSPHRASE"],
            session_parameters={"QUERY_TAG": "sr_archive"})
    except Exception as e:   # the run is still archived; only the failing rows are missing
        (dest / "_not_saved.txt").write_text(f"could not connect as {user}: {type(e).__name__}", encoding="utf-8")
        return []
    saved = []
    with con:
        for r in wanted:
            name = r["relation_name"].split(".")[-1].strip('"').lower()
            try:
                cur = con.cursor().execute(f"select * from {r['relation_name']} limit {AUDIT_ROW_CAP}")
            except Exception:
                continue
            with open(dest / f"{name}.csv", "w", newline="", encoding="utf-8") as f:
                w = csv.writer(f)
                w.writerow([c[0] for c in cur.description])
                w.writerows(cur.fetchall())
            saved.append(name)
    return saved


def publish_to_snowflake(dest, record):
    """Copy a sealed Snowflake run (dbt --target dev from the PC) into Snowflake, next to the native
    runs: files to @SR_ADMIN.ARTIFACTS.RUN_ARCHIVE/<archive>/, one ARTIFACT_INDEX row per file
    (incl. archive.json), one RUN_LOG row. Snowflake then holds every Snowflake run, and Detect reads
    them there (saferesolve/detect/snowflake_runs.py). Uses the harness user dbt ran as. A failure is
    reported but never undoes the local archive."""
    name = record["archive"]
    try:
        import snowflake.connector
        con = snowflake.connector.connect(
            account=os.environ["SNOWFLAKE_ACCOUNT"], user="SR_HARNESS_USER", role="SR_HARNESS_ROLE",
            warehouse="SR_XS_WH", authenticator="SNOWFLAKE_JWT",
            private_key_file=os.environ["SR_HARNESS_KEY_PATH"],
            private_key_file_pwd=os.environ["SR_HARNESS_KEY_PASSPHRASE"],
            session_parameters={"QUERY_TAG": "sr_archive_publish", "TIMEZONE": "UTC"})
    except Exception as e:
        print(f"publish to Snowflake skipped: {type(e).__name__}: {e}")
        return False
    stage = "@SR_ADMIN.ARTIFACTS.RUN_ARCHIVE"
    entries = list(record["files"]) + [{"path": "archive.json", "bytes": (dest / "archive.json").stat().st_size,
                                        "sha256": sha256(dest / "archive.json")}]
    try:
        with con:
            cur = con.cursor()
            if cur.execute("select 1 from SR_ADMIN.OPS.RUN_LOG where archive = %s", (name,)).fetchone():
                print(f"publish: {name} already in RUN_LOG")
                return True
            for e in entries:
                src = str(dest / e["path"])
                if src.startswith("\\\\?\\"):          # PUT needs the plain path, not the long-path form
                    src = src[4:]
                sub = Path(e["path"]).parent.as_posix()
                to = f"{stage}/{name}/" + ("" if sub == "." else sub + "/")
                cur.execute(f"PUT 'file://{src.replace(chr(92), '/')}' '{to}' AUTO_COMPRESS = FALSE OVERWRITE = FALSE")
            for e in entries:
                cur.execute("insert into SR_ADMIN.ARTIFACTS.ARTIFACT_INDEX values (%s, %s, %s, %s, SYSDATE())",
                            (name, e["path"], e["bytes"], e["sha256"]))
            load = {"error": record.get("load_error")}
            cur.execute("insert into SR_ADMIN.OPS.RUN_LOG (archive, pipeline, status, status_reason, started_at, "
                        "finished_at, dbt_query_id, graph_run_id, load_result, artifacts_note, archived_at) "
                        "select %s, %s, %s, %s, %s::timestamp_ntz, %s::timestamp_ntz, NULL, NULL, parse_json(%s), "
                        "'published from the PC (archive_run.py, dbt --target dev)', SYSDATE()",
                        (name, record["pipeline"], record["status"], record.get("status_reason", ""),
                         (record.get("started_at") or "").rstrip("Z") or None,
                         (record.get("finished_at") or "").rstrip("Z") or None, json.dumps(load)))
        print(f"published {name} to Snowflake ({len(entries)} files, RUN_LOG + ARTIFACT_INDEX)")
        return True
    except Exception as e:
        print(f"publish to Snowflake FAILED for {name}: {type(e).__name__}: {str(e)[:300]}")
        return False


def file_inventory(folder):
    files = []
    for p in sorted(folder.rglob("*")):
        if p.is_file() and p.name != "archive.json":
            files.append({"path": p.relative_to(folder).as_posix(), "bytes": p.stat().st_size,
                          "sha256": sha256(p)})
    return files


def make_read_only(folder):
    for p in folder.rglob("*"):
        if p.is_file():
            p.chmod(stat.S_IREAD | stat.S_IRGRP | stat.S_IROTH)


def cmd_run(dbt_args, pipeline, target):
    ARCHIVE.mkdir(parents=True, exist_ok=True)
    started_fallback = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    work = Path(tempfile.mkdtemp(prefix="sr_run_"))
    try:
        cmd = [*DBT, *dbt_args, "--target-path", str(work / "target"), "--log-path", str(work / "logs")]
        if target:
            cmd += ["--target", target]
        # Keep dbt's console output: when dbt crashes early (lock, connection, bad profile) it
        # writes no log file, and the console text is the only evidence of the cause.
        proc = subprocess.run(cmd, cwd=PROJECT, capture_output=True, text=True, encoding="utf-8", errors="replace")
        sys.stdout.write(proc.stdout)
        sys.stderr.write(proc.stderr)
        exit_code = proc.returncode
        (work / "logs").mkdir(parents=True, exist_ok=True)
        (work / "logs" / "console.txt").write_text(proc.stdout + proc.stderr, encoding="utf-8")

        summary, results = summarise(work, exit_code, started_fallback)
        load_error = os.environ.get("SR_LOAD_ERROR")   # set by the host when the batch load failed
        if load_error:
            summary["status"] = "FAIL"
            summary["status_reason"] = "load failed: " + load_error.splitlines()[0][:300]
        name = f"{pipeline}__{utc_stamp(summary['started_at'])}__{summary['status']}"
        dest = long_path(ARCHIVE / name)
        if dest.exists():
            raise SystemExit(f"{name} is already archived; an archived run is never overwritten")
        # Build in a hidden folder and rename only when complete, so a crash never leaves
        # a half-written archive that looks like a real run.
        staging = long_path(ARCHIVE / f".partial__{name}")
        try:
            staging.mkdir()
            for sub in ("target", "logs"):
                src = work / sub
                if src.exists():
                    shutil.copytree(long_path(src), staging / sub,
                                    ignore=lambda d, names: [n for n in names if n in SKIP_FILES])
            if load_error:
                (staging / "logs").mkdir(exist_ok=True)
                (staging / "logs" / "load_error.txt").write_text(load_error, encoding="utf-8")
            db_path = os.environ.get("SR_DUCKDB_PATH", str(ROOT / "data" / "olist.duckdb"))
            if target in (None, "local"):
                audit = save_audit_rows(results, staging / "audit_rows", db_path)
            elif target == "dev":   # Snowflake
                audit = save_audit_rows_snowflake(results, staging / "audit_rows")
            else:
                audit = []
            # Capture this run's business metrics now; the marts change on the next run.
            has_results = (work / "target" / "run_results.json").exists()
            vit = vitals.capture(target, results if has_results else None, db_path)
            (staging / "vitals.json").write_text(vitals.dumps(vit), encoding="utf-8")

            files = file_inventory(staging)
            summary["command"] = " ".join(["dbt", *dbt_args] + (["--target", target] if target else []))
            record = {"archive": name, "pipeline": pipeline, "target": target or "local",
                      "dbt_args": dbt_args, "exit_code": exit_code, **summary,
                      "archived_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ"),
                      "git_commit": git_commit(), "audit_tables_saved": audit, "load_error": load_error,
                      "vitals": {"batch_date": vit["batch_date"], "errors": len(vit["errors"])},
                      "manifest_sha256": next((f["sha256"] for f in files
                                               if f["path"] == "target/manifest.json"), None),
                      "files": files}
            (staging / "archive.json").write_text(json.dumps(record, indent=2), encoding="utf-8")
            make_read_only(staging)
            os.rename(staging, dest)   # fails if dest appeared meanwhile: still write-once
        except BaseException:
            shutil.rmtree(staging, onerror=lambda f, p, e: (os.chmod(p, stat.S_IWRITE), f(p)))
            raise
        index_line = {k: record[k] for k in ("archive", "pipeline", "invocation_id", "status", "started_at",
                                             "finished_at", "command", "counts", "exit_code")}
        index_line["archive_sha256"] = sha256(dest / "archive.json")
        with open(ARCHIVE / "index.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps(index_line) + "\n")
        print(f"\narchived {name}  ({len(files)} files, {sum(f['bytes'] for f in files) / 1e6:.1f} MB)")
        if target == "dev" and os.environ.get("SR_PUBLISH_SNOWFLAKE", "1") != "0":
            publish_to_snowflake(dest, record)
        return exit_code
    finally:
        shutil.rmtree(work, ignore_errors=True)


def cmd_list():
    index = ARCHIVE / "index.jsonl"
    if not index.exists():
        print("no runs archived yet")
        return 0
    for line in index.read_text(encoding="utf-8").splitlines():
        r = json.loads(line)
        print(f"{r['archive']:58} {r['command'] or ''}")
    return 0


def cmd_verify(name):
    folder = long_path(ARCHIVE / name)
    record = json.loads((folder / "archive.json").read_text(encoding="utf-8"))
    bad = [f["path"] for f in record["files"]
           if not (folder / f["path"]).exists() or sha256(folder / f["path"]) != f["sha256"]]
    extra = {p["path"] for p in file_inventory(folder)} - {f["path"] for f in record["files"]}
    for p in bad:
        print(f"CHANGED OR MISSING  {p}")
    for p in sorted(extra):
        print(f"UNEXPECTED FILE     {p}")
    ok = not bad and not extra
    print(f"{'OK' if ok else 'TAMPERED'}: {name} ({len(record['files'])} files checked)")
    return 0 if ok else 1


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    run = sub.add_parser("run", help="run dbt with the given arguments, then archive the run")
    run.add_argument("--pipeline", default="OLIST_LOCAL", help="name prefix of the archive folder")
    run.add_argument("--dbt-target", default=None, help="profiles.yml target (default: local)")
    run.add_argument("dbt_args", nargs=argparse.REMAINDER, help="dbt command and options, e.g. build --select x")
    sub.add_parser("list", help="list archived runs, oldest first")
    pub = sub.add_parser("publish", help="copy a Snowflake run (--target dev) into RUN_ARCHIVE / RUN_LOG; "
                                         "'all-snowflake' = every such archive in this folder")
    pub.add_argument("name")
    ver = sub.add_parser("verify", help="re-hash an archived run and report any change")
    ver.add_argument("name")
    args = ap.parse_args()
    if args.cmd == "run":
        if not args.dbt_args:
            ap.error("give a dbt command, e.g.: run build")
        sys.exit(cmd_run(args.dbt_args, args.pipeline, args.dbt_target))
    if args.cmd == "publish":
        names = [p.name for p in sorted(ARCHIVE.iterdir())
                 if (p / "archive.json").is_file() and json.loads((p / "archive.json").read_text(
                     encoding="utf-8")).get("target") == "dev"] if args.name == "all-snowflake" else [args.name]
        ok = True
        for n in names:
            record = json.loads((ARCHIVE / n / "archive.json").read_text(encoding="utf-8"))
            ok = publish_to_snowflake(long_path(ARCHIVE / n), record) and ok
        sys.exit(0 if ok else 1)
    sys.exit(cmd_list() if args.cmd == "list" else cmd_verify(args.name))


if __name__ == "__main__":
    main()
