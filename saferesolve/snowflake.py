"""Snowflake access: the read connection and the sandbox client. The only module that imports the Snowflake SDK.

- connect(): key-pair login per identity (read-only SR_READ_USER by default), with a query tag and timeouts.
  Network errors are retried with backoff; login and permission errors are not.
- SnowflakeSandbox: connected as SR_SANDBOX_USER, which cannot see SR_PROD or create databases. It creates and
  drops clones only through owner's-rights procedures (CREATE_SANDBOX, DROP_SANDBOX). Names are checked here
  before any SQL is sent.
"""
import logging
import time
from saferesolve.config import SnowflakeSettings
from saferesolve.errors import SourceError
import json
import re


log = logging.getLogger(__name__)


def connect(settings=None, attempts=None):
    s = settings or SnowflakeSettings.from_env()
    import snowflake.connector
    from snowflake.connector.errors import DatabaseError, OperationalError

    tries = attempts or s.connect_retries
    for i in range(1, tries + 1):
        try:
            # A named CLI connection supplies account, user and key. Role, query tag and UTC are still set here,
            # so least privilege does not depend on that file.
            if s.connection_name:
                extra = {"private_key_file_pwd": s.key_passphrase} if s.key_passphrase else {}
                return snowflake.connector.connect(
                    connection_name=s.connection_name, role=s.role, warehouse=s.warehouse,
                    login_timeout=s.login_timeout_s, network_timeout=s.network_timeout_s,
                    session_parameters={"QUERY_TAG": s.query_tag, "TIMEZONE": "UTC"}, **extra)
            return snowflake.connector.connect(
                account=s.account, user=s.user, role=s.role, warehouse=s.warehouse,
                authenticator="SNOWFLAKE_JWT", private_key_file=str(s.key_path),
                private_key_file_pwd=s.key_passphrase,
                login_timeout=s.login_timeout_s, network_timeout=s.network_timeout_s,
                session_parameters={"QUERY_TAG": s.query_tag, "TIMEZONE": "UTC"})
        except OperationalError as e:                               # network / temporary
            if i == tries:
                raise SourceError(f"Snowflake unreachable after {tries} attempts: {e.msg}") from e
            log.warning("Snowflake connect attempt %d/%d failed: %s; retrying", i, tries, e.msg)
            time.sleep(2 ** i)
        except DatabaseError as e:                                  # auth / permission: retrying will not help
            raise SourceError(f"Snowflake login failed: {e.msg}") from e


SOURCE_OK = re.compile(r"^(SR_PROD|SR_BENCH_[0-9]{2})$")
INCIDENT_OK = re.compile(r"^[A-Z0-9_]{1,40}$")
SANDBOX_OK = re.compile(r"^SR_SBX_[A-Z0-9_]{1,60}$")


def incident_token(incident_id: str) -> str:
    """INC-SFB_01 → INC_SFB_01 (the form allowed in a sandbox name)."""
    tok = re.sub(r"[^A-Z0-9_]", "_", (incident_id or "").upper())[:40]
    if not INCIDENT_OK.match(tok):
        raise ValueError(f"cannot make a sandbox token from {incident_id!r}")
    return tok


def _variant(value):
    return json.loads(value) if isinstance(value, str) else value


class SnowflakeSandbox:
    def __init__(self, con):
        self.con = con

    @classmethod
    def connect(cls, settings: SnowflakeSettings = None):
        return cls(connect(settings or SnowflakeSettings.from_env(identity="SANDBOX")))

    def create(self, source_db: str, incident_id: str, attempt: int) -> dict:
        source_db = source_db.upper()
        if not SOURCE_OK.match(source_db):
            raise ValueError(f"sandbox source {source_db!r} not allowed")
        if not 1 <= int(attempt) <= 9:
            raise ValueError("attempt must be 1-9")
        cur = self.con.cursor()
        row = cur.execute("call SR_ADMIN.OPS.CREATE_SANDBOX(%s, %s, %s)",
                          (source_db, incident_token(incident_id), int(attempt))).fetchone()
        out = _variant(row[0])
        out["query_id"] = cur.sfqid
        return out

    def drop(self, name: str) -> dict:
        name = name.upper()
        if not SANDBOX_OK.match(name):
            raise ValueError(f"{name!r} is not a sandbox name")
        cur = self.con.cursor()
        out = _variant(cur.execute("call SR_ADMIN.OPS.DROP_SANDBOX(%s)", (name,)).fetchone()[0])
        out["query_id"] = cur.sfqid
        return out

    def list_open(self) -> list:
        """Sandboxes created but not dropped (for clean-up after a crash)."""
        rows = self.con.cursor().execute(
            "select NAME from SR_ADMIN.OPS.SANDBOX_REGISTRY where DROPPED_AT is null order by CREATED_AT").fetchall()
        return [r[0] for r in rows]

    def close(self):
        try:
            self.con.close()
        except Exception:                                          # noqa: BLE001
            pass
