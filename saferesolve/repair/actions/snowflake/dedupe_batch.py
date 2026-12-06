"""dedupe_batch (T3, Snowflake): keep one row per key on ONE batch day of ONE raw table, in the clone, then rebuild
everything built from that table.

When: a file was delivered twice (or partly twice) and the raw table has duplicate keys on that day.
Precheck (on the incident snapshot, read-only):
    the table is a dbt source of this run · the key is declared unique by the project (a `unique` test on the source
    or on a model that reads it, or that model's unique_key) · the batch day has duplicates > 0 · the duplicates are
    at most max_removed_ratio of the day's rows (config/actions.yml; more than that is not a double delivery)
Runs:  dedupe_batch.sql (one INSERT OVERWRITE; null keys and other days kept), then
       dbt build --select source:<source>.<table>+
("Runs" describes the fix for the reviewer; SafeResolve never runs it.)
"""
from saferesolve.repair.actions.base import Action, Evidence, declared_keys, source_of
from saferesolve.repair.actions.executor import Reader


class DedupeBatch(Action):
    name, platform, tier = "dedupe_batch", "snowflake", "T3"
    classes = ("DATA", "SOURCE")
    params = {"source": {"type": "identifier", "required": True},
              "batch_date": {"type": "date", "required": True},
              "key": {"type": "identifier", "required": True}}
    post_check_name = "duplicates_removed"
    expected = "no duplicate keys on the batch day; rows removed = duplicates counted; other days unchanged"
    describe = "remove duplicate keys from one batch day of one raw table, then rebuild downstream (clone only)"

    def _values(self, params, ctx) -> dict:
        uid = source_of(ctx.index, params["source"])
        n = ctx.index[uid]
        return {"schema": n.get("schema") or "RAW", "table": n.get("table") or n.get("name"),
                "batch_date": params["batch_date"], "key": params["key"].upper()}

    @staticmethod
    def _counts(reader, v) -> dict:
        r = reader.rows("batch_counts.sql", **v)[0]
        return {"rows_day": int(r[0] or 0), "duplicates": int(r[1] or 0), "rows_other": int(r[2] or 0)}

    def precheck(self, params, ctx):
        uid = source_of(ctx.index, params.get("source", ""))
        if uid is None:
            return Evidence(False, f"{params.get('source')!r} is not a source table of this run")
        keys = declared_keys(ctx.index, uid)
        if (params.get("key") or "").upper() not in keys:
            return Evidence(False, f"{params.get('key')!r} is not a key the project declares unique for "
                                   f"{params['source']} (declared: {', '.join(keys) or 'none'})")
        if ctx.query is None:
            return Evidence(False, "the snapshot cannot be read, so the duplicates cannot be counted")
        try:
            c = self._counts(Reader(ctx.query, ctx.database), self._values(params, ctx))
        except Exception as e:
            return Evidence(False, f"counting duplicates failed: {type(e).__name__}: {str(e)[:120]}")
        if c["duplicates"] <= 0:
            return Evidence(False, f"no duplicate {params['key']} on {params['batch_date']} "
                                   f"({c['rows_day']} rows): nothing to remove", c)
        ratio = float(ctx.settings.get("max_removed_ratio", 0.5))
        if c["duplicates"] > ratio * c["rows_day"]:
            return Evidence(False, f"{c['duplicates']} of {c['rows_day']} rows are duplicates, more than "
                                   f"{ratio:.0%}: not a double delivery, a person should look", c)
        return Evidence(True, f"{c['duplicates']} duplicate {params['key']} of {c['rows_day']} rows on "
                              f"{params['batch_date']}", c)


ACTION = DedupeBatch()
