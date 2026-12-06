"""Detect's Snowflake source: read run archives from Snowflake (connection in saferesolve/snowflake.py).

Snowflake holds every Snowflake run:
    SR_ADMIN.OPS.RUN_LOG              one row per run
    SR_ADMIN.ARTIFACTS.ARTIFACT_INDEX one row per file: path, bytes, SHA-256
    @SR_ADMIN.ARTIFACTS.RUN_ARCHIVE   the files, <archive>/<path>

`open_run(con, name)` downloads one run's files into a short-lived temp folder, checks every file against
ARTIFACT_INDEX (via the `_mirror_index.json` the reader already knows) and deletes the folder on exit.

Hardening:
* run names and file paths come from table rows, so they are validated before they are put into a
  GET command (no quotes, no `..`, no absolute paths): a bad row is rejected, never executed;
* every value in SQL is a bind parameter; GET cannot take binds, hence the validation above;
* connect retries temporary failures with backoff; login and network timeouts are set;
* connects as SR_READ_USER (read-only) with a QUERY_TAG, so every query is traceable in QUERY_HISTORY.
"""
import json
import logging
import re
import shutil
import tempfile
from contextlib import contextmanager
from pathlib import Path, PurePosixPath
from saferesolve.store import sha256
from saferesolve.errors import RunNotFound, UnsafeInput
from saferesolve.snowflake import connect
from saferesolve.detect.archive import FolderArtifacts, read_archive
from saferesolve.detect.archive import OpenedRun, RunRef


log = logging.getLogger(__name__)

STAGE = "@SR_ADMIN.ARTIFACTS.RUN_ARCHIVE"
_NAME = re.compile(r"^[A-Za-z0-9_.\-]{1,200}$")
_REL_PART = re.compile(r"^[A-Za-z0-9_.\-=]{1,255}$")


def safe_name(name):
    if not isinstance(name, str) or not _NAME.match(name) or name in (".", ".."):
        raise UnsafeInput(f"invalid archive name: {name!r}")
    return name


def safe_rel(rel):
    p = PurePosixPath(str(rel).replace("\\", "/"))
    if p.is_absolute() or not p.parts or any(part in ("", ".", "..") or not _REL_PART.match(part) for part in p.parts):
        raise UnsafeInput(f"invalid file path in ARTIFACT_INDEX: {rel!r}")
    return p.as_posix()


def list_runs(con, limit=50):
    """Newest first: (archive, status, archived_at) from RUN_LOG."""
    return con.cursor().execute(
        "select archive, status, archived_at from SR_ADMIN.OPS.RUN_LOG order by archived_at desc limit %s",
        (int(limit),)).fetchall()


def fetch(con, name, into):
    """Download one archive's files into `into/<name>` and write the hash list next to them."""
    name = safe_name(name)
    cur = con.cursor()
    rows = cur.execute("select path, sha256 from SR_ADMIN.ARTIFACTS.ARTIFACT_INDEX where archive = %s",
                       (name,)).fetchall()
    if not rows:
        raise RunNotFound(f"{name}: no rows in ARTIFACT_INDEX (not archived in Snowflake)")
    files = [(safe_rel(rel), digest) for rel, digest in rows]     # validate all before downloading any
    folder = Path(into) / name
    for rel, _ in files:
        target_dir = folder / PurePosixPath(rel).parent
        target_dir.mkdir(parents=True, exist_ok=True)
        cur.execute(f"GET '{STAGE}/{name}/{rel}' 'file://{target_dir.resolve().as_posix()}/'")
    (folder / "_mirror_index.json").write_text(json.dumps(
        {"archive": name, "from": "snowflake ARTIFACT_INDEX", "files": [{"path": r, "sha256": d} for r, d in files]}),
        encoding="utf-8")
    log.debug("fetched %s: %d files", name, len(files))
    return folder


def copy_dir():
    """Where local copies of fetched runs go (SR_ARCHIVE_COPY_DIR, default <state>/archives); None = off
    (SR_KEEP_ARCHIVES=0)."""
    import os
    if os.environ.get("SR_KEEP_ARCHIVES", "1") == "0":
        return None
    from saferesolve.config import STATE_DIR
    return Path(os.environ.get("SR_ARCHIVE_COPY_DIR") or STATE_DIR / "archives")


def keep_copy(folder, rec, name, root=None):
    """Keep a local copy of a run just fetched from Snowflake and return its path (or None).

    A verified run goes to <root>/<archive>/, an unverified one to <root>/_unverified/<archive>/ for inspection.
    The copy is written to a partial folder and renamed, its files are made read-only, and _copy.json records when
    and what was copied. An existing copy is never overwritten. A failure here never fails the run."""
    import os
    import stat
    from datetime import datetime, timezone
    root = Path(root) if root is not None else copy_dir()
    if root is None:
        return None
    try:
        name = safe_name(name)
        dest = (root if rec.verified is True else root / "_unverified") / name
        if dest.exists():
            return dest
        partial = dest.parent / f".partial__{name}"
        shutil.rmtree(partial, ignore_errors=True)
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(folder, partial)
        files = [p for p in partial.rglob("*") if p.is_file()]
        (partial / "_copy.json").write_text(json.dumps(
            {"archive": name, "from": f"{STAGE}/{name}", "copied_at": datetime.now(timezone.utc).isoformat(),
             "files": len(files), "verified": rec.verified, "verify_errors": list(rec.verify_errors or [])[:20]},
            indent=1), encoding="utf-8")
        for p in [*files, partial / "_copy.json"]:
            os.chmod(p, stat.S_IREAD | stat.S_IRGRP | stat.S_IROTH)
        partial.rename(dest)
        log.info("kept a local copy of %s (%d files, verified=%s): %s", name, len(files), rec.verified, dest)
        return dest
    except Exception as e:                                # the copy is a convenience; Detect goes on without it
        log.warning("could not keep a local copy of %s: %s: %s", name, type(e).__name__, e)
        return None


@contextmanager
def open_run(con, name):
    """Yield (folder, RunRecord) for one Snowflake-held run while its files exist in a temp folder,
    so the later Detect steps (root finder, evidence) can read them; the folder is deleted afterwards.
    A local copy is kept first (keep_copy): verified runs in <state>/archives/<archive>/."""
    work = Path(tempfile.mkdtemp(prefix="sr_"))
    try:
        folder = fetch(con, name, work)
        rec = read_archive(folder)
        rec.source = "snowflake"
        rec.platform = "snowflake"
        rec.path = f"{STAGE}/{name}"
        keep_copy(folder, rec, name)
        yield folder, rec
    finally:
        shutil.rmtree(work, ignore_errors=True)


class SnowflakeSource:
    """RunSource adapter for Snowflake (RUN_LOG → ARTIFACT_INDEX → @RUN_ARCHIVE, as SR_READ_USER)."""
    name = "snowflake"

    def __init__(self, con):
        self.con = con

    @classmethod
    def connect(cls, settings=None):
        return cls(connect(settings))

    def list_runs(self, limit=50):
        return [RunRef(*row) for row in list_runs(self.con, limit or 50)]

    @contextmanager
    def open_run(self, name):
        with open_run(self.con, name) as (folder, rec):
            yield OpenedRun(rec, FolderArtifacts(folder), folder)

    # For the vitals history: one file, checked against ARTIFACT_INDEX.
    def read_vitals(self, name):
        name = safe_name(name)
        rows = self.con.cursor().execute(
            "select sha256 from SR_ADMIN.ARTIFACTS.ARTIFACT_INDEX where archive = %s and path = 'vitals.json'",
            (name,)).fetchall()
        if not rows:
            return None
        work = Path(tempfile.mkdtemp(prefix="sr_v_"))
        try:
            self.con.cursor().execute(f"GET '{STAGE}/{name}/vitals.json' 'file://{work.resolve().as_posix()}/'")
            p = work / "vitals.json"
            if not p.is_file() or sha256(p) != rows[0][0]:
                log.warning("vitals.json of %s missing or hash mismatch; not used as history", name)
                return None
            return json.loads(p.read_text(encoding="utf-8"))
        finally:
            shutil.rmtree(work, ignore_errors=True)

    def close(self):
        try:
            self.con.close()
        except Exception:                                          # noqa: BLE001 — closing must never mask a result
            log.debug("snowflake connection close failed", exc_info=True)
