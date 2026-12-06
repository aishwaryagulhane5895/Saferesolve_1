"""profile_batch (T0, Snowflake, read-only): rows per batch day and duplicate keys on one raw table.

A check step: it changes nothing. Its result is shown on the card and in the run log.
Reads: batch_days.sql (the batch day and the 7 before it) and, when the project declares a unique key for the table,
batch_counts.sql (duplicates on the batch day).
"""
from saferesolve.repair.actions.base import Action, Evidence, source_of


class ProfileBatch(Action):
    name, platform, tier = "profile_batch", "snowflake", "T0"
    classes = ("SOURCE", "DATA", "CODE", "SYSTEM")
    params = {"source": {"type": "identifier", "required": True},
              "batch_date": {"type": "date", "required": False}}
    read_only, impact = True, "read_only"
    post_check_name, expected = "profile_ran", "the batch profile was read from the clone"
    describe = "read-only: rows per batch day and duplicate keys of one raw table"


    def precheck(self, params, ctx):
        if source_of(ctx.index, params.get("source", "")) is None:
            return Evidence(False, f"{params.get('source')!r} is not a source table of this run")
        if not (params.get("batch_date") or ctx.batch_date):
            return Evidence(False, "no batch date: give batch_date")
        return Evidence(True)


ACTION = ProfileBatch()
