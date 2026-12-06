"""full_refresh (T1, dbt): rebuild an incremental model and everything built from it from scratch, in the clone.

When: an incremental model kept rows built wrong earlier (old code or old data); a normal run only appends, so the
bad history stays. Precheck: the model is in this run's manifest and it, or a model built from it, is incremental.
Runs:  dbt build --select <model>+ --full-refresh
"""
from saferesolve.sandbox import dbt as D
from saferesolve.sandbox.plan import descendants
from saferesolve.repair.actions.base import Action, Evidence


class FullRefresh(Action):
    name, platform, tier = "full_refresh", "dbt", "T1"
    classes = ("CODE", "DATA")
    params = {"model": {"type": "dbt_model", "required": True}}
    post_check_name, expected = "tests_pass_for_node", "the model and everything built from it rebuild and their tests pass"
    describe = "rebuild an incremental model and everything built from it from scratch (clone only)"

    def _incremental(self, uid, index):
        return [u for u in [uid, *descendants(index, uid)] if (index.get(u) or {}).get("materialized") == "incremental"]

    def precheck(self, params, ctx):
        uid = params.get("model", "")
        node = (ctx.index or {}).get(uid)
        if not node or node.get("kind") != "model":
            return Evidence(False, f"{uid} is not a model of this run")
        inc = self._incremental(uid, ctx.index)
        if not inc:
            return Evidence(False, f"neither {D.node_name(uid)} nor any model built from it is incremental, so a full "
                                   "refresh rebuilds nothing that a normal run would not")
        return Evidence(True, "incremental: " + ", ".join(D.node_name(u) for u in inc[:5]), {"incremental": inc})


ACTION = FullRefresh()
