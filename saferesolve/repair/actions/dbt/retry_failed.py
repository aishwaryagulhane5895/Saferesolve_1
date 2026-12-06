"""retry_failed (T1, dbt): re-run the node that failed in the incident run and everything skipped after it.

dbt retry semantics: the clone has no run_results.json of its own, so code takes the failed node from the incident
(its root node; for a failed test, the model the test checks). Narrower than rerun_build (everything).
When: a platform problem (lock, timeout, warehouse) stopped the run; the code and data are fine.
Runs:  dbt build --select <failed node>+
"""
from saferesolve.sandbox import dbt as D
from saferesolve.repair.actions.base import Action, Evidence


def failed_node(ctx) -> str:
    inc = ctx.incident or {}
    node = inc.get("root_node") or ""
    n = (ctx.index or {}).get(node) or {}
    if n.get("kind") == "test" and n.get("attached"):
        return n["attached"]
    return node if node.split(".")[0] in ("model", "seed", "snapshot") else ""


class RetryFailed(Action):
    name, platform, tier = "retry_failed", "dbt", "T1"
    classes = ("SYSTEM",)
    params = {}
    post_check_name, expected = "dbt_build_passes", "the failed node and everything after it build in the sandbox"
    describe = "re-run the node that failed and everything skipped after it (dbt retry; clone only)"

    def precheck(self, params, ctx):
        inc = ctx.incident or {}
        if inc.get("incident_kind") and inc.get("incident_kind") != "FAILURE":
            return Evidence(False, f"the incident is {inc.get('incident_kind')}: no node failed, nothing to retry")
        node = failed_node(ctx)
        if not node:
            return Evidence(False, "the incident names no failed model, seed or snapshot to retry")
        return Evidence(True, f"failed node {D.node_name(node)}", {"node": node})


ACTION = RetryFailed()
