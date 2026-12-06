"""Host adapter: the same host operations on Local (DuckDB) and Snowflake.

The local functions are in olist_host.py and load_raw_duckdb.py; this module adds the Snowflake side with the same
loader rules, so callers can say `--host snowflake` and get the same behaviour:

    * a folder (one batch day) loads ALL OR NOTHING, in one transaction;
    * every one of the 8 files must be there, or nothing loads (MISSING FILE);
    * a file whose header has a column RAW does not declare is refused (SCHEMA DRIFT);
    * every source column lands as text, plus _SOURCE_FILE, _BATCH_DATE, _LOADED_AT (UTC);
    * RAW.OLIST_LOAD_LOG makes reloading the same file a no-op.

The header check runs on the PC, on the very files that were uploaded to the stage
(data/prepared, or a fault folder), so a drifted file is refused before Snowflake reads it.
The rows then come from the stage with COPY INTO ... FROM (SELECT $1, $2, ... FROM @stage).

Snowflake connection (harness user, the same settings dbt's `dev` target uses):
    SNOWFLAKE_ACCOUNT, SR_HARNESS_KEY_PATH, SR_HARNESS_KEY_PASSPHRASE
"""
import csv
import gzip
import io
import os
import shutil
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from load_raw_duckdb import TABLES, LoadError, find_file

ROOT = Path(__file__).resolve().parent.parent
PREPARED = ROOT / "data" / "prepared"
FEED_STAGE = "SR_ADMIN.LANDING.OLIST_STAGE"
FAULT_STAGE = "SR_ADMIN.LANDING.FAULT_STAGE"
VOLATILE = {"_LOADED_AT", "LAST_CHANGE_AT", "LOADED_AT", "_SOURCE_FILE"}   # differ between platforms by design

# Inline CSV options for COPY with a transformation (positional $1..$n), same reading rules as CSV_GZ.
COPY_FORMAT = ("TYPE = CSV COMPRESSION = GZIP SKIP_HEADER = 1 FIELD_DELIMITER = ',' "
               "FIELD_OPTIONALLY_ENCLOSED_BY = '\"' EMPTY_FIELD_AS_NULL = TRUE "
               "ERROR_ON_COLUMN_COUNT_MISMATCH = TRUE ENCODING = 'UTF8'")


def read_header(path):
    """Column names of a .csv or .csv.gz file, read on the PC (first line only)."""
    opener = gzip.open if str(path).endswith(".gz") else open
    with opener(path, "rt", encoding="utf-8", newline="") as f:
        first = f.readline()
    return [c.strip() for c in next(csv.reader(io.StringIO(first)))]


def stage_folder(day, snapshot_date, overlay=None):
    """(local folder, stage path) for one batch day; overlay = {'YYYY-MM-DD': (local, stage path)}."""
    if overlay and str(day) in overlay:
        local, stage = overlay[str(day)]
        return Path(local), stage
    if str(day) == str(snapshot_date):
        return PREPARED / "initial", f"{FEED_STAGE}/initial"
    return PREPARED / "daily" / str(day), f"{FEED_STAGE}/daily/{day}"


class SnowflakeHost:
    name = "snowflake"

    def __init__(self, verbose=True):
        self.verbose = verbose
        self._con = None
        self._declared = None

    # -- connection ---------------------------------------------------------------------
    def connect(self):
        if self._con is None:
            missing = [v for v in ("SNOWFLAKE_ACCOUNT", "SR_HARNESS_KEY_PATH", "SR_HARNESS_KEY_PASSPHRASE")
                       if not os.environ.get(v)]
            if missing:
                raise SystemExit("set " + ", ".join(missing) + " first (docs/snowflake/CLI.md, section 1)")
            import snowflake.connector   # installed with dbt-snowflake
            self._con = snowflake.connector.connect(
                account=os.environ["SNOWFLAKE_ACCOUNT"], user="SR_HARNESS_USER", role="SR_HARNESS_ROLE",
                warehouse="SR_XS_WH", database="SR_PROD", schema="RAW", authenticator="SNOWFLAKE_JWT",
                private_key_file=os.environ["SR_HARNESS_KEY_PATH"],
                private_key_file_pwd=os.environ["SR_HARNESS_KEY_PASSPHRASE"],
                session_parameters={"QUERY_TAG": "sr_host", "TIMEZONE": "UTC"})
        return self._con

    def close(self):
        if self._con is not None:
            self._con.close()
            self._con = None

    def q(self, sql, params=None):
        return self.connect().cursor().execute(sql, params).fetchall()

    # -- RAW contract ---------------------------------------------------------------------
    def declared_columns(self):
        """{table: set of source columns declared in SR_PROD.RAW} (metadata columns excluded)."""
        if self._declared is None:
            rows = self.q("select table_name, column_name from SR_PROD.INFORMATION_SCHEMA.COLUMNS "
                          "where table_schema = 'RAW'")
            got = {}
            for t, c in rows:
                if not c.startswith("_"):
                    got.setdefault(t.lower(), set()).add(c.lower())
            missing = sorted(set(TABLES) - set(got))
            if missing:
                raise SystemExit(f"RAW tables not declared on Snowflake: {', '.join(missing)}; "
                                 "run host/infra/snowflake/03_raw.sql")
            self._declared = got
        return self._declared

    def loaded_batch_dates(self):
        return {r[0] for r in self.q("select distinct batch_date from SR_PROD.RAW.OLIST_LOAD_LOG")}

    # -- loading -------------------------------------------------------------------------
    def check_folder(self, local):
        """The local half of the loader rules: all 8 files present, no undeclared header column.
        Returns {table: (file path, header)}; raises LoadError exactly like the local loader."""
        local = Path(local)
        missing = [f for f in TABLES.values() if find_file(local, f) is None]
        if missing:
            raise LoadError(f"MISSING FILE in {local}: {', '.join(missing)}. Nothing from this folder was loaded.")
        declared = self.declared_columns()
        plan = {}
        for table, fname in TABLES.items():
            path = find_file(local, fname)
            header = read_header(path)
            extra = [c for c in header if c.lower() not in declared[table]]
            if extra:
                raise LoadError(f"SCHEMA DRIFT in {path.name}: a column is not declared in raw.{table} "
                                f"(host/infra/snowflake/03_raw.sql): {', '.join(extra)}. "
                                "Nothing from this folder was loaded.")
            plan[table] = (path, header)
        return plan

    def copy_sql(self, table, stage_file, header, batch_date):
        cols = ", ".join([c.upper() for c in header] + ["_SOURCE_FILE", "_BATCH_DATE", "_LOADED_AT"])
        sel = ", ".join(f"${i}" for i in range(1, len(header) + 1))
        return (f"COPY INTO SR_PROD.RAW.{table.upper()} ({cols}) FROM (SELECT {sel}, '@{stage_file}', "
                f"'{batch_date}'::DATE, SYSDATE() FROM @{stage_file}) FILE_FORMAT = ({COPY_FORMAT}) "
                f"FORCE = TRUE ON_ERROR = ABORT_STATEMENT")

    def load_folder(self, local, stage_path, batch_date):
        """Load one batch day in a single transaction. Returns {table: rows}; raises LoadError."""
        plan = self.check_folder(local)
        cur = self.connect().cursor()
        loaded = {}
        cur.execute("BEGIN")
        try:
            for table, (path, header) in plan.items():
                stage_file = f"{stage_path}/{path.name}"
                if cur.execute("select 1 from SR_PROD.RAW.OLIST_LOAD_LOG where table_name = %s and file = %s",
                               (table, f"@{stage_file}")).fetchone():
                    if self.verbose:
                        print(f"skip  {table:28} already loaded from {path.name}")
                    continue
                try:
                    res = cur.execute(self.copy_sql(table, stage_file, header, batch_date)).fetchall()
                except Exception as e:   # file not on the stage, unreadable file, ...
                    raise LoadError(f"COPY FAILED for @{stage_file}: {e}. Is the day uploaded "
                                    "(host/upload_stage.py)? Nothing from this folder was loaded.") from e
                cols = [c[0].lower() for c in cur.description]
                rows = sum(int(r[cols.index("rows_loaded")]) for r in res) if "rows_loaded" in cols else 0
                cur.execute("insert into SR_PROD.RAW.OLIST_LOAD_LOG values (%s, %s, %s, %s, SYSDATE())",
                            (str(batch_date), table, f"@{stage_file}", rows))
                loaded[table] = rows
                if self.verbose:
                    print(f"load  {table:28} {rows:>8} rows")
            cur.execute("COMMIT")
        except BaseException:
            cur.execute("ROLLBACK")
            raise
        return loaded

    def load_pending(self, cfg, through, allow_future=False, overlay=None, skip=()):
        """Snapshot (once) and every daily batch from Day 0 to `through`, oldest first.
        Same contract as olist_host.load_pending: returns (loaded_dates, error), stops at the first error."""
        today = datetime.now(timezone.utc).date()
        if through > today and not allow_future:
            print(f"note: {through} is after today ({today}); loading only through today")
            through = today
        done, error = [], None
        try:
            have = self.loaded_batch_dates()
            snap = date.fromisoformat(cfg["snapshot_batch_date"])
            if snap not in have:
                local, stage = stage_folder(snap, snap, overlay)
                self.load_folder(local, stage, snap)
                done.append(snap)
            d = date.fromisoformat(cfg["day0"])
            while d <= through:
                if d not in have and str(d) not in skip:
                    local, stage = stage_folder(d, snap, overlay)
                    if not local.exists():
                        raise LoadError(f"no prepared batch for {d}")
                    self.load_folder(local, stage, d)
                    done.append(d)
                d += timedelta(days=1)
            if done:
                last = max(self.loaded_batch_dates())
                self.q("merge into SR_ADMIN.OPS.HOST_STATE s using (select 'snowflake' p) n on s.platform = n.p "
                       "when matched then update set last_loaded = %s, updated_at = SYSDATE() "
                       "when not matched then insert (platform, last_loaded, updated_at) "
                       "values ('snowflake', %s, SYSDATE())", (str(last), str(last)))
        except LoadError as e:
            error = str(e)
        return done, error

    # -- metrics for the parity check ------------------------------------------------------
    def table_metrics(self, schemas=("RAW", "CORE", "MARTS")):
        return snowflake_metrics(self, schemas)

    # -- checksums, baseline, reset, sandboxes ----------------------------------------------
    def checksums(self, schemas=("RAW", "CORE", "MARTS")):
        """{schema.table: [rows, HASH_AGG]} over every column except load times (same idea as Local)."""
        cols = self.q("select table_schema, table_name, column_name from SR_PROD.INFORMATION_SCHEMA.COLUMNS c "
                      "where table_schema in (" + ", ".join(repr(s) for s in schemas) + ") and exists ("
                      "select 1 from SR_PROD.INFORMATION_SCHEMA.TABLES t where t.table_schema = c.table_schema "
                      "and t.table_name = c.table_name and t.table_type = 'BASE TABLE') order by 1, 2, ordinal_position")
        by_table = {}
        for s, t, c in cols:
            if c not in CHECKSUM_VOLATILE:
                by_table.setdefault((s, t), []).append(f'"{c}"')
        out = {}
        for (s, t), cs in sorted(by_table.items()):
            n, h = self.q(f'select count(*), hash_agg({", ".join(cs)}) from SR_PROD."{s}"."{t}"')[0]
            out[f"{s.lower()}.{t.lower()}"] = [int(n), str(h)]
        return out

    def truncate_raw(self):
        """Empty RAW and the load log (used only by `baseline --force` to rebuild from the snapshot)."""
        for table in list(TABLES) + ["olist_load_log"]:
            self.q(f"truncate table SR_PROD.RAW.{table.upper()}")

    def make_baseline_clone(self):
        self.q("create or replace database SR_BASELINE clone SR_PROD")

    def reset(self):
        """Replace SR_PROD with a clone of SR_BASELINE, then give the read role its access back.
        Grants on the database itself are not cloned; grants on child objects are."""
        if not self.q("show databases like 'SR_BASELINE'"):
            raise SystemExit("no SR_BASELINE yet: run `olist_host.py --host snowflake baseline` first")
        self.q("create or replace database SR_PROD clone SR_BASELINE")
        self.regrant_read()
        self.q("merge into SR_ADMIN.OPS.HOST_STATE s using (select 'snowflake' p) n on s.platform = n.p "
               "when matched then update set last_loaded = (select max(batch_date) from SR_PROD.RAW.OLIST_LOAD_LOG), "
               "updated_at = SYSDATE()")

    def regrant_read(self):
        self.q("grant usage on database SR_PROD to role SR_READ_ROLE")
        self.q("grant usage on all schemas in database SR_PROD to role SR_READ_ROLE")
        for s in ("RAW", "STAGING", "INTERMEDIATE", "CORE", "MARTS", "AUDIT"):
            self.q(f"grant select on all tables in schema SR_PROD.{s} to role SR_READ_ROLE")
            self.q(f"grant select on all views in schema SR_PROD.{s} to role SR_READ_ROLE")

    def future_grants_ok(self):
        """True if the read role still has its future SELECT grant in MARTS (trial check V-4)."""
        rows = self.q("show future grants in schema SR_PROD.MARTS")
        return any("SR_READ_ROLE" in [str(x) for x in r] for r in rows)

    def make_sandbox(self, run_id):
        name = sandbox_name(run_id)
        self.q(f"create or replace database {name} clone SR_PROD")
        return name

    def drop_sandbox(self, run_id):
        self.q(f"drop database if exists {sandbox_name(run_id)}")

    def list_sandboxes(self):
        return [r[1] for r in self.q("show databases like 'SR_SBX_%'")]


CHECKSUM_VOLATILE = {"_LOADED_AT", "LAST_CHANGE_AT", "LOADED_AT"}   # wall-clock load times differ between replays
SANDBOX_DIR = Path(os.environ.get("SR_SANDBOX_DIR", ROOT / "data" / "sandboxes"))


class LocalSandboxes:
    """Local sandboxes: a consistent file copy of the DuckDB host per run, named like the Snowflake
    clones (SR_SBX_<id>.duckdb), kept under data/sandboxes/. Repairs run on the copy; the host file is never
    opened for writing here."""

    def __init__(self, host_db, root=None):
        self.host_db = Path(host_db).resolve()
        self.root = Path(root or SANDBOX_DIR)

    def path(self, run_id):
        p = (self.root / f"{sandbox_name(run_id)}.duckdb").resolve()
        if p == self.host_db or p.parent != self.root.resolve():
            raise ValueError(f"sandbox path {p} is not a separate file under {self.root}")
        return p

    def make_sandbox(self, run_id):
        """Copy the host database; refused while a write-ahead log shows an unfinished write (not consistent)."""
        if not self.host_db.exists():
            raise FileNotFoundError(self.host_db)
        if self.host_db.with_suffix(self.host_db.suffix + ".wal").exists():
            raise RuntimeError("host database has a pending write-ahead log: copy would not be consistent")
        dest = self.path(run_id)
        self.root.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(self.host_db, dest)
        return dest

    def drop_sandbox(self, run_id):
        p = self.path(run_id)
        for f in (p, p.with_suffix(p.suffix + ".wal")):
            if f.exists():
                f.unlink()

    def list_sandboxes(self):
        return sorted(p.stem for p in self.root.glob("SR_SBX_*.duckdb")) if self.root.exists() else []


def sandbox_name(run_id):
    """SR_SBX_<id>, with the id limited to letters, digits and underscores (never any other database)."""
    import re
    clean = re.sub(r"[^A-Za-z0-9_]", "_", str(run_id)).upper()[:40]
    if not clean:
        raise ValueError("empty sandbox id")
    return f"SR_SBX_{clean}"


def snowflake_metrics(sf, schemas):
    """{schema.table: {'rows': n, 'sum:<col>': x}} for numeric columns (volatile columns excluded)."""
    cols = sf.q("select table_schema, table_name, column_name, data_type from SR_PROD.INFORMATION_SCHEMA.COLUMNS "
                f"where table_schema in ({', '.join(repr(s) for s in schemas)}) order by 1, 2, ordinal_position")
    by_table = {}
    for s, t, c, typ in cols:
        by_table.setdefault((s, t), []).append((c, typ))
    out = {}
    for (s, t), cs in by_table.items():
        nums = [c for c, typ in cs if typ in ("NUMBER", "FLOAT") and c not in VOLATILE]
        parts = ["count(*)"] + [f'sum("{c}")' for c in nums]
        r = sf.q(f'select {", ".join(parts)} from SR_PROD."{s}"."{t}"')[0]
        m = {"rows": int(r[0])}
        m.update({f"sum:{c.lower()}": (float(v) if v is not None else None) for c, v in zip(nums, r[1:])})
        out[f"{s.lower()}.{t.lower()}"] = m
    return out


def duckdb_metrics(db_path, schemas=("raw", "core", "marts")):
    """Same metrics from a DuckDB file (read-only)."""
    import duckdb
    numeric = ("DECIMAL", "INTEGER", "BIGINT", "DOUBLE", "HUGEINT", "SMALLINT", "FLOAT", "REAL", "TINYINT")
    out = {}
    with duckdb.connect(str(db_path), read_only=True) as con:
        cols = con.execute("select table_schema, table_name, column_name, data_type from information_schema.columns "
                           f"where table_schema in ({', '.join(repr(s) for s in schemas)}) "
                           "order by 1, 2, ordinal_position").fetchall()
        kinds = dict(((s, t), k) for s, t, k in con.execute(
            "select table_schema, table_name, table_type from information_schema.tables").fetchall())
        by_table = {}
        for s, t, c, typ in cols:
            if kinds.get((s, t)) == "BASE TABLE":
                by_table.setdefault((s, t), []).append((c, typ))
        for (s, t), cs in by_table.items():
            nums = [c for c, typ in cs if typ.upper().startswith(numeric) and c.upper() not in VOLATILE]
            parts = ["count(*)"] + [f'sum("{c}")' for c in nums]
            r = con.execute(f'select {", ".join(parts)} from "{s}"."{t}"').fetchone()
            m = {"rows": int(r[0])}
            m.update({f"sum:{c.lower()}": (float(v) if v is not None else None) for c, v in zip(nums, r[1:])})
            out[f"{s}.{t}"] = m
    return out


def compare_metrics(local, snow, tol=0.01):
    """Rows that differ between Local and Snowflake. Empty list = parity."""
    diffs = []
    for key in sorted(set(local) | set(snow)):
        a, b = local.get(key), snow.get(key)
        if a is None or b is None:
            diffs.append(f"{key}: only on {'Snowflake' if a is None else 'Local'}")
            continue
        for m in sorted(set(a) | set(b)):
            x, y = a.get(m), b.get(m)
            if x is None and y is None:
                continue
            # absolute tolerance for money-like sums; tiny relative slack for large float sums
            if x is None or y is None or abs(float(x) - float(y)) > max(tol, abs(float(x)) * 1e-9):
                diffs.append(f"{key} {m}: Local {x} vs Snowflake {y}")
    return diffs
