"""Fills action SQL templates and runs read-only queries (the gate's prechecks). Nothing here writes.

    render_sql(template, values)   fills a template from repair/actions/templates/ with validated values only
                                   ({db} {table} {key} {batch_date}); returns the statements
    Reader(query, database)        read-only SQL on one database (the incident snapshot at the gate)
"""
import re
from pathlib import Path

from saferesolve.repair.actions.base import DB, check_values

TEMPLATES = Path(__file__).resolve().parent / "templates"
_PLACEHOLDER = re.compile(r"\{([a-z_]+)\}")
_READ_ONLY = re.compile(r"^\s*(select|with)\b", re.I)


def render_sql(template: str, values: dict) -> list:
    """Statements of a template with every {placeholder} filled; a missing value or a bad one raises."""
    check_values(values.items())
    text = (TEMPLATES / template).read_text(encoding="utf-8")
    text = "\n".join(ln for ln in text.splitlines() if not ln.strip().startswith("--"))

    def fill(m):
        k = m.group(1)
        if k not in values:
            raise ValueError(f"template {template}: no value for {{{k}}}")
        return str(values[k])
    filled = _PLACEHOLDER.sub(fill, text)
    return [s.strip() for s in filled.split(";") if s.strip()]


class Reader:
    """SELECT-only queries on one database."""

    def __init__(self, query, database: str):
        if not DB.match(database or ""):
            raise ValueError(f"not a database name: {database!r}")
        self.query, self.database = query, database

    def rows(self, template: str, **values) -> list:
        out = []
        for sql in render_sql(template, {"db": self.database, **values}):
            if not _READ_ONLY.match(sql):
                raise ValueError(f"read-only template {template} has a statement that is not a SELECT")
            out = self.query(sql)
        return out


