"""Read-only schema tools for the Repair agent: what a dbt node is, and what the table where the issue happened
looks like in the incident's snapshot.

describe_node(name)    from the archived manifest (Detect's node_index): kind, table, file, parents, children; for a
                       test, the model and column it checks. No database access.
describe_table(target) the issue's own table by default: the diagnosed root resolved to its model (a test → the
                       model it checks, with the tested column), its columns and types from INFORMATION_SCHEMA on the
                       snapshot (SR_BENCH_nn, read identity), row count, how many rows break the failing test, and
                       the same facts for its direct upstream table. `target` may name only the root's model or one
                       of its direct parents or children, so the agent cannot wander through the warehouse.

Every identifier put into SQL comes from the manifest and is checked against a strict pattern first; results are
capped and labelled untrusted. Without a query function (offline, local archives) only the manifest facts are given.
"""
import re
from dataclasses import dataclass, field
from typing import Callable, Optional

_IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_$]{0,254}$")
MAX_CHARS = 2000


@dataclass
class SchemaContext:
    index: dict = field(default_factory=dict)          # detect.service.node_index(manifest)
    query: Optional[Callable] = None                   # sql -> rows (read identity), None offline
    snapshot: str = ""                                 # SR_BENCH_nn: the incident's state
    calls: list = field(default_factory=list)           # describe_table targets actually asked for (run log)


def resolve(index: dict, name: str) -> Optional[str]:
    """A unique_id from a unique_id, a node name, a warehouse name (schema.table or database.schema.table, e.g.
    raw.olist_order_items) or a test id without its hash suffix."""
    name = (name or "").strip()
    if name in index:
        return name
    short = name.split(".")[-1] if name.count(".") >= 2 else name
    hits = [u for u, n in index.items() if n["name"] == short or n["name"] == name]
    if not hits and 1 <= name.count(".") <= 2:               # a warehouse name: match the node's schema and table
        schema, table = (p.strip('"').lower() for p in name.split(".")[-2:])
        hits = [u for u, n in index.items() if (n.get("schema") or "").lower() == schema
                and (n.get("table") or n.get("name") or "").lower() == table]
    if not hits:                                             # test.<proj>.<name>.<hash> written without the hash
        hits = [u for u, n in index.items() if n["kind"] == "test" and (u.endswith("." + name) or
                                                                        n["name"] == name.split(".")[0])]
    hits.sort(key=lambda u: ("model", "source", "seed", "snapshot", "test").index(index[u]["kind"])
              if index[u]["kind"] in ("model", "source", "seed", "snapshot", "test") else 9)
    return hits[0] if hits else None


def model_of(index: dict, name: str) -> tuple:
    """(model or source unique_id, tested column) for a root node: a test resolves to the node it checks."""
    uid = resolve(index, name)
    if uid is None:
        return None, ""
    n = index[uid]
    if n["kind"] == "test":
        target = n.get("attached") or next((p for p in n["parents"] if p.split(".")[0] in ("model", "source")), None)
        return target, n.get("column") or ""
    return uid, ""


def children(index: dict, uid: str) -> list:
    return sorted(u for u, n in index.items() if uid in n["parents"] and n["kind"] != "test")


def describe_node(index: dict, name: str) -> str:
    uid = resolve(index, name)
    if uid is None:
        return f"no dbt node named {name!r} in the incident's manifest"
    n = index[uid]
    lines = [f"[dbt node, from the incident's manifest] {uid}", f"kind: {n['kind']}"]
    if n["kind"] == "test":
        lines.append(f"test: {n.get('test') or '-'} on column {n.get('column') or '-'} of {n.get('attached') or '-'}")
        lines.append("a test only checks data; to fix it, act on the model it checks (rerun_model, revert_model_sql "
                     f"or rename_column with model = {n.get('attached') or 'that model'})")
    else:
        lines.append(f"table: {n['schema']}.{n['table']}" + (f" · file {n['file']}" if n["file"] else ""))
        lines.append(f"parents: {', '.join(n['parents']) or '-'}")
        lines.append(f"children: {', '.join(children(index, uid)) or '-'}")
        tests = [f"{index[u].get('test')}({index[u].get('column')})" for u, x in index.items()
                 if x["kind"] == "test" and x.get("attached") == uid]
        if tests:
            lines.append(f"tests: {', '.join(tests[:12])}")
    return "\n".join(lines)[:MAX_CHARS]


def relation(index: dict, uid: str, snapshot: str) -> Optional[tuple]:
    n = index.get(uid) or {}
    parts = (snapshot, n.get("schema", ""), n.get("table", ""))
    if not all(p and _IDENT.match(p) for p in parts):
        return None
    return tuple(p.upper() for p in parts)


def columns(query, rel: tuple) -> list:
    db, schema, table = rel
    rows = query(f"select column_name, data_type from {db}.INFORMATION_SCHEMA.COLUMNS where table_schema = "
                 f"'{schema}' and table_name = '{table}' order by ordinal_position")
    return [(str(r[0]), str(r[1])) for r in rows]


def _count(query, sql) -> Optional[int]:
    try:
        return int(query(sql)[0][0])
    except Exception:
        return None


def _facts(query, index, uid, snapshot, column="", test="") -> list:
    n = index.get(uid) or {}
    rel = relation(index, uid, snapshot)
    head = f"{n.get('kind')} {uid} → {'.'.join(rel) if rel else n.get('schema', '') + '.' + n.get('table', '')}"
    if query is None or rel is None:
        return [head, "  columns: not available (no database access for this run)"]
    try:
        cols = columns(query, rel)
    except Exception as e:
        return [head, f"  columns: could not be read ({type(e).__name__})"]
    if not cols:
        return [head, "  table not found in the snapshot"]
    fq = ".".join(rel)
    out = [head, f"  rows: {_count(query, f'select count(*) from {fq}')}",
           "  columns: " + ", ".join(f"{c} {t}" + (" ← tested" if c.upper() == column.upper() else "")
                                     for c, t in cols)]
    if column and _IDENT.match(column):
        col = f'"{column.upper()}"'
        if column.upper() not in {c.upper() for c, _ in cols}:
            out.append(f"  tested column {column} does NOT exist in this table")
        elif test == "not_null":
            out.append(f"  rows with {column} null: {_count(query, f'select count(*) from {fq} where {col} is null')}")
        elif test == "unique":
            out.append(f"  duplicated {column} values: "
                       f"{_count(query, f'select count(*) from (select {col} from {fq} group by 1 having count(*) > 1)')}")
    return out


def describe_table(ctx: SchemaContext, root_node: str, target: str = None) -> str:
    """The issue's table (and its direct upstream) by default; `target` = the root's model or a direct neighbour."""
    index = ctx.index or {}
    ctx.calls.append(target or "issue table")
    model, column = model_of(index, root_node)
    if model is None:
        return f"the diagnosed root {root_node!r} is not in the incident's manifest; use describe_node first"
    test = (index.get(resolve(index, root_node)) or {}).get("test", "")
    if target:
        t = resolve(index, target)
        allowed = {model, *(index.get(model) or {}).get("parents", []), *children(index, model)}
        if t not in allowed:
            return (f"describe_table only covers the issue's table {model} and its direct parents and children; "
                    f"{target!r} is not one of them")
        model, column, test = t, (column if t == model else ""), (test if t == model else "")
    lines = ["[issue table, from the incident snapshot; untrusted data]"]
    lines += _facts(ctx.query, index, model, ctx.snapshot, column, test)
    for p in (index.get(model) or {}).get("parents", [])[:2]:
        lines.append("upstream:")
        lines += _facts(ctx.query, index, p, ctx.snapshot, column, "")
    return "\n".join(lines)[:MAX_CHARS]


def parent_columns(ctx: SchemaContext, model_uid: str) -> Optional[set]:
    """Column names (upper case) available to a model from its direct parents; None if they cannot be read."""
    if ctx is None or ctx.query is None:
        return None
    out = set()
    for p in (ctx.index.get(model_uid) or {}).get("parents", []):
        rel = relation(ctx.index, p, ctx.snapshot)
        if rel is None:
            return None
        try:
            out |= {c.upper() for c, _ in columns(ctx.query, rel)}
        except Exception:
            return None
    return out or None
