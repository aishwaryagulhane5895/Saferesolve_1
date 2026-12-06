"""SQL guard: the only gate between a model-written check and the clone. Pure (no I/O).

A check is accepted only if, checked by code:
    1  it is one statement, and that statement is a SELECT (a WITH ... SELECT counts)
    2  it contains no write, DDL, session, stage, procedure or metadata keyword (insert, update, delete, merge, create,
       alter, drop, truncate, grant, revoke, copy, call, put, get, use, set, execute, undrop, show, describe,
       information_schema, system$, identifier(, table(, @stage)
    3  every table it reads is one of the allowed relations (schema.table of the incident's lineage); a CTE name may
       be read too. Database prefixes are removed and every table is rewritten to the clone database, so the query can
       only ever read the disposable clone
    4  a row cap is added around it (select * from (...) limit N)

The result is a Checked(sql, tables) or a Rejected(reason); nothing is ever "fixed up" beyond the rewrite in 3.
"""
import re
from dataclasses import dataclass, field

import sqlparse

_FORBIDDEN = re.compile(
    r"(?is)\b(insert|update|delete|merge|create|alter|drop|truncate|grant|revoke|copy|call|put|get|use|set|unset|"
    r"execute|undrop|show|describe|comment|commit|rollback|begin|list|remove)\b"
    r"|information_schema|account_usage|\bsystem\$|\bidentifier\s*\(|\btable\s*\(|@\w|\$\$|--|/\*")
_CLONE = re.compile(r"^SR_SBX_[A-Z0-9_]{1,60}$")
_REF = re.compile(r'(?is)\b(from|join)\s+((?:"[^"]+"|[A-Za-z_][\w$]*)(?:\s*\.\s*(?:"[^"]+"|[A-Za-z_][\w$]*)){0,2})')
_CTE = re.compile(r'(?is)(?:\bwith|,)\s*("?[A-Za-z_][\w$]*"?)\s+as\s*\(')


@dataclass
class Checked:
    sql: str                                   # the rewritten, capped SQL that may run on the clone
    tables: list = field(default_factory=list)  # SCHEMA.TABLE read


@dataclass
class Rejected:
    reason: str


def _parts(ref: str) -> list:
    return [p.strip().strip('"').upper() for p in ref.split(".")]


def check(sql: str, allowed: set, clone: str, row_cap: int = 50):
    """allowed: {"SCHEMA.TABLE", ...} (upper case). clone: the SR_SBX_* database the check will run in."""
    if not _CLONE.match((clone or "").upper()):
        return Rejected(f"not a sandbox clone: {clone!r}")
    text = (sql or "").strip().rstrip(";").strip()
    if not text:
        return Rejected("empty SQL")
    if len(text) > 4000:
        return Rejected("SQL longer than 4,000 characters")
    statements = [s for s in sqlparse.parse(text) if str(s).strip()]
    if len(statements) != 1:
        return Rejected("exactly one statement is allowed")
    if ";" in text:
        return Rejected("';' is not allowed inside a check")
    if statements[0].get_type() != "SELECT":
        return Rejected(f"only SELECT is allowed (got {statements[0].get_type()})")
    bad = _FORBIDDEN.search(text)
    if bad:
        return Rejected(f"forbidden keyword or construct: {bad.group(0).strip()!r}")
    ctes = {c.strip('"').upper() for c in _CTE.findall(text)}
    allowed = {a.upper() for a in allowed}
    out, read, pos = [], [], 0
    for m in _REF.finditer(text):
        parts = _parts(m.group(2))
        if len(parts) == 1 and parts[0] in ctes:
            continue
        if len(parts) == 1:
            matches = [a for a in allowed if a.split(".")[1] == parts[0]]
            if len(matches) != 1:
                return Rejected(f"table {parts[0]} is not allowed (or ambiguous); use SCHEMA.TABLE from the list")
            schema, table = matches[0].split(".")
        else:
            schema, table = parts[-2], parts[-1]
            if f"{schema}.{table}" not in allowed:
                return Rejected(f"table {schema}.{table} is not one of the allowed tables")
        out.append(text[pos:m.start(2)])
        out.append(f'{clone.upper()}."{schema}"."{table}"')
        pos = m.end(2)
        read.append(f"{schema}.{table}")
    if not read:
        return Rejected("the check reads no allowed table")
    out.append(text[pos:])
    rewritten = "".join(out)
    return Checked(f"select * from ({rewritten}) limit {int(row_cap)}", sorted(set(read)))
