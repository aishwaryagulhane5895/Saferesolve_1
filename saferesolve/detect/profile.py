"""Data profile for a silent error: read-only facts from the incident's frozen snapshot that locate where wrong values
start along the lineage of the vital's model. Added to the evidence (citable) after Detect, with two
code-built facts from root_facts(): the full upstream path, and the first model that reads data that differs.

For the model each flagged vital is read from and its nearest ancestors (at most `max_tables`, nearest first):

    rows        total rows of the table
    batch day   rows and the mean of up to two measure columns on the run's batch day, compared with the median of
                the previous batch days (only for tables with a _BATCH_DATE column); ratios outside 0.67–1.5 are
                marked "differs"
    duplicates  rows minus distinct values of the grain key (unique_key, or a column with a dbt `unique` test), on
                the batch day when the table has _BATCH_DATE

Views are skipped (a snapshot's views may still read another database, so their counts would not describe this
incident). Every query is a fixed SELECT on validated identifiers, run through the caller's read-only `query`
function; nothing here connects to Snowflake itself. A query that fails is reported, never guessed.
"""
import re
import statistics
from typing import Callable, Optional

_IDENT = re.compile(r"^[A-Za-z0-9_$]{1,255}$")
_NUMERIC = ("NUMBER", "FLOAT", "DECIMAL", "DOUBLE", "REAL", "INT", "NUMERIC")
_MEASURE = re.compile(r"price|value|amount|payment|freight|gmv|total", re.I)
_NOT_MEASURE = re.compile(r"(_id|_key|_count|installments|_sequential|_qty)$", re.I)


def _ancestors(index: dict, start: str, limit: int = 60) -> list:
    """Every model and source upstream of start (start included), nearest first."""
    out, todo = [], [start]
    while todo and len(out) < limit:
        u = todo.pop(0)
        if u in out or u not in index:
            continue
        out.append(u)
        todo += [p for p in (index[u].get("parents") or []) if p.startswith(("model.", "source."))]
    return out


def _path(index: dict, start: str, target: str) -> list:
    """[target, ..., start]: the chain of nodes from an upstream target down to start, or [] if none."""
    prev, todo = {start: None}, [start]
    while todo and target not in prev:
        u = todo.pop(0)
        for p in (index.get(u) or {}).get("parents") or []:
            if p not in prev:
                prev[p] = u
                todo.append(p)
    if target not in prev:
        return []
    out, n = [], target
    while n is not None:
        out.append(n)
        n = prev[n]
    return out


def root_facts(index: dict, starts: list, differing: dict) -> list:
    """Code-built lineage facts for a silent error: [(kind, source, content)].

    - the full upstream path of each flagged vital's model, nearest first (the lineage item shows parents only);
    - for each table whose batch-day values differ from earlier days (`differing`: unique_id -> detail lines),
      the first model that reads it and its path down to the flagged vital. For a data anomaly that first reader is
      where the wrong values enter the project, so it is the root to name."""
    def name(u):
        return (index.get(u) or {}).get("name") or u.split(".")[-1]

    out = []
    for s in starts:
        up = _ancestors(index, s)
        if len(up) > 1:
            out.append(("lineage", f"manifest:{s} (upstream path)",
                        f"every node upstream of {name(s)}, nearest first: " + ", ".join(name(u) for u in up[1:])))
    for uid, detail in differing.items():
        n = index.get(uid) or {}
        if uid.startswith("model."):
            first = [uid]
        else:
            first = sorted(u for u, m in index.items() if u.startswith("model.") and uid in (m.get("parents") or []))
        for s in starts:
            paths = [p for p in (_path(index, s, f) for f in first) if p]
            if not paths:
                continue
            path = min(paths, key=len)                     # [first reader, ..., the vital's model]
            label = f"{(n.get('schema') or '').lower()}.{(n.get('table') or name(uid)).lower()}"
            lead = [] if uid.startswith("model.") else [label]
            out.append(("data_origin", f"manifest:{uid} (code: where the differing data enters)",
                        f"DATA THAT DIFFERS from earlier days: {label} ({uid})\n" + "\n".join(detail) + "\n"
                        f"FIRST MODEL READING IT: {name(path[0])} ({path[0]})\n"
                        f"PATH TO THE FLAGGED VITAL: " + " -> ".join(lead + [name(u) for u in path]) + "\n"
                        "For a data anomaly, the root is the first model that reads the differing data."))
            break
    return out


def _ratio(x, base) -> str:
    if x is None or not base:
        return ""
    r = float(x) / float(base)
    return f" ({r:.2f}× the previous days{' ← differs' if r > 1.5 or r < 0.67 else ''})"


def _grain(index: dict, uid: str) -> str:
    n = index.get(uid) or {}
    key = n.get("unique_key")
    if isinstance(key, str) and _IDENT.match(key):
        return key
    return next((t.get("column") for t in sorted(index.values(), key=lambda t: t.get("column") or "")
                 if t.get("kind") == "test" and t.get("attached") == uid and t.get("test") == "unique"
                 and _IDENT.match(t.get("column") or "")), "")


def profile(query: Callable, index: dict, starts: list, snapshot: str, batch_date: str = "",
            max_models: int = 4, max_sources: int = 6) -> list:
    """[(kind, source, content)] evidence candidates; empty without a query function or a snapshot.

    Walks the whole upstream lineage (through views, which cannot be profiled), then profiles the nearest
    `max_models` table models and every raw source up to `max_sources`: the raw sources carry _BATCH_DATE, so the
    batch-day comparison is possible there even when the marts and facts above have no batch column."""
    if query is None or not snapshot or not _IDENT.match(snapshot):
        return []
    upstream = []
    for s in starts:
        upstream += [u for u in _ancestors(index, s) if u not in upstream]
    views = [u for u in upstream if (index.get(u) or {}).get("materialized") == "view"]
    models = [u for u in upstream if u.startswith("model.") and u not in views][:max_models]
    sources = [u for u in upstream if u.startswith("source.")][:max_sources]
    batch = batch_date[:10] if re.match(r"^\d{4}-\d{2}-\d{2}", batch_date or "") else ""
    out, differing = [], {}
    if views:
        out.append(("profile", f"{snapshot} (read-only profile)",
                    "views on the path, not profiled (a snapshot view may read another database): "
                    + ", ".join((index.get(v) or {}).get("name", v) for v in views)))
    for uid in models + sources:
        n = index.get(uid) or {}
        name, kind = n.get("name", uid), n.get("kind", "?")
        schema, table = (n.get("schema") or "").upper(), (n.get("table") or "").upper()
        src = f"{snapshot}.{schema}.{table} (read-only profile)"
        if not (_IDENT.match(schema) and _IDENT.match(table)):
            continue
        rel = f'{snapshot}."{schema}"."{table}"'
        lines = [f"{name} ({kind}{', ' + n['materialized'] if n.get('materialized') else ''}) · {schema}.{table}"]
        try:
            cols = [(c.upper(), str(t).upper()) for c, t in query(
                f"select column_name, data_type from {snapshot}.INFORMATION_SCHEMA.COLUMNS where table_schema = "
                f"'{schema}' and table_name = '{table}' order by ordinal_position")]
            if not cols:
                out.append(("profile", src, lines[0] + "\ntable not found in the snapshot"))
                continue
            names = {c for c, _ in cols}
            lines.append(f"rows: {query(f'select count(*) from {rel}')[0][0]}")
            # raw tables keep values as text: those are averaged through try_cast (never a failing cast)
            measures = [(c, t.startswith(_NUMERIC)) for c, t in cols if _MEASURE.search(c)
                        and not _NOT_MEASURE.search(c) and (t.startswith(_NUMERIC) or t.startswith(("TEXT", "VARCHAR",
                                                                                                    "STRING")))][:2]
            where = ""
            if "_BATCH_DATE" in names and batch:
                avg = "".join(f', avg("{m}")' if num else f', avg(try_cast("{m}" as double))' for m, num in measures)
                rows = query(f'select "_BATCH_DATE", count(*){avg} from {rel} where "_BATCH_DATE" <= '
                             f"'{batch}' group by 1 order by 1 desc limit 8")
                cur = [r for r in rows if str(r[0])[:10] == batch]
                prev = [r for r in rows if str(r[0])[:10] != batch]
                if cur:
                    c = cur[0]
                    lines.append(f"batch day {batch}: {c[1]} rows" + _ratio(c[1], statistics.median(
                        [r[1] for r in prev]) if prev else None))
                    for j, (m, _) in enumerate(measures, start=2):
                        base = [float(r[j]) for r in prev if r[j] is not None]
                        lines.append(f"  mean {m}: {None if c[j] is None else round(float(c[j]), 4)}"
                                     + _ratio(c[j], statistics.median(base) if base else None))
                else:
                    lines.append(f"batch day {batch}: no rows")
                where = f" where \"_BATCH_DATE\" = '{batch}'"
            key = _grain(index, uid)
            if key and key.upper() in names:
                dup = query(f'select count(*) - count(distinct "{key.upper()}") from {rel}{where}')[0][0]
                lines.append(f"duplicate {key}{' on the batch day' if where else ''}: {dup}")
        except Exception as e:                                  # reported, never guessed
            lines.append(f"profile query failed: {type(e).__name__}")
        out.append(("profile", src, "\n".join(lines)))
        bad = [ln.strip() for ln in lines if "← differs" in ln]
        if bad:
            differing[uid] = bad
    return out + root_facts(index, starts, differing)
