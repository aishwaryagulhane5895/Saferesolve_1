"""The core services plus the investigation step before repair planning, the action-module gate facts, the
reviewer steps and the runbook.

    plan_repair (first attempt, valid diagnosis):
        Investigator.run -> investigation.json -> the result goes into the repair context (InvestigationProvider).
        If a check ran on the data and no cause held, the incident escalates with the checks on the card.
        Otherwise the Repair agent plans and the policy gate checks the plan.
    build_card: the card plus the investigation, the reviewer steps and runbook.md.
"""
import json
import logging

from saferesolve.context import providers as P
from saferesolve.services import CoreServices

log = logging.getLogger("saferesolve.run")


class InvestigationProvider:
    """The investigation result as reference context for repair planning (data from the clone: untrusted)."""
    name, section, agents = "investigation", "investigation", ("repair",)

    def provide(self, req):
        text = req.incident.get("investigation") or ""
        if not text:
            return []
        return [P.item(self, 1, "investigation on a clone (causes checked by code)", text,
                       "investigation.json (sandbox clone, read-only checks)", req.run_time, untrusted=True)]


def context_config(base: dict, tokens: int = 700) -> dict:
    """context.yml with an investigation section added to the repair context, right after the menu."""
    cfg = json.loads(json.dumps(base))
    rep = cfg.setdefault("repair", {})
    secs = rep.get("sections") or {}
    order = list(secs)
    at = order.index("menu") + 1 if "menu" in order else len(order)
    order.insert(at, "investigation")
    rep["sections"] = {k: (tokens if k == "investigation" else secs[k]) for k in order}
    rep["total_tokens"] = int(rep.get("total_tokens", 4000)) + tokens
    return cfg


class Sr1Services(CoreServices):
    def __init__(self, *args, investigator=None, sr1_cfg=None, reviewer_model=None,
                 investigation_client=None, **kw):
        super().__init__(*args, **kw)
        self.investigator, self.sr1_cfg = investigator, sr1_cfg or {}
        # The investigation's own client: it creates and drops clone SR_SBX_<incident>_9 for read-only checks.
        # The repair plan is never run in a clone (self.sandbox stays None, so an allowed plan is PROPOSED).
        self.investigation_client = investigation_client
        self.reviewer_model = reviewer_model     # (client, settings) that writes the reviewer's steps; None = template
        from saferesolve.logblocks import DraftCapture
        self.drafts = DraftCapture()             # the Repair agent's draft lines, shown in the REPAIR AGENT block
        log.addFilter(self.drafts)

    def _gate_context(self, s) -> dict:
        """The core gate facts plus what the action modules' prechecks read: the run's manifest, read-only queries
        on the incident snapshot, the incident and its batch day."""
        from saferesolve.repair.actions.base import ActionContext
        ctx = super()._gate_context(s)
        sc, c = self._schema(s), self._c(s)
        ctx["actions"] = ActionContext(sc.index or {}, sc.snapshot or "", sc.query, c["incident"],
                                       getattr(c["inspection"], "batch_date", "") or "")
        return ctx

    def describe(self, name, s, out):
        """Run-log lines after each node, with summary blocks for the Repair agent (after the policy gate) and for
        the reviewer steps and technical fix (after the card)."""
        lines = super().describe(name, s, out)
        try:
            from saferesolve import logblocks as B
            c = self._c(s)
            if name == "plan_repair":                       # the details move into the REPAIR AGENT block
                return [ln for ln in lines if ln.startswith(("path", "snowflake:", "plan: made_by"))]
            if name == "policy_gate":
                st = {**s, **(out or {})}
                drafts = self.drafts.take() if getattr(self, "drafts", None) else []
                return [B.repair_block(
                    attempt=s.get("attempt", 1),
                    model_name=getattr(getattr(self.repair_agent, "settings", None), "model", "-"),
                    usage=c.get("usage"), diagnosis=st.get("diagnosis"),
                    context=getattr(self.repair_agent, "last_context", None), investigation=c.get("investigation"),
                    drafts=drafts, plan=st.get("repair"), policy=st.get("policy"), status=st.get("status"),
                    reason=st.get("reason"))]
            if name == "build_card":
                extra = []
                if c.get("reviewer_steps"):
                    extra.append(B.steps_block(*c["reviewer_steps"]))
                return lines + extra
        except Exception as e:                              # the log never changes the run
            return lines + [f"(summary block unavailable: {type(e).__name__})"]
        return lines

    def plan_repair(self, s):
        c = self._c(s)
        d = c.get("diagnosis")
        client = getattr(self, "investigation_client", None)
        # Runs without a sandbox client too: a CODE cause can be confirmed by the code diff alone. Checks that need
        # the clone then report "no sandbox client".
        if (self.investigator is not None and d is not None and d.valid and "investigation" not in c):
            ins = c["inspection"]
            snapshot = s.get("snapshot") or getattr(c["incident"].get("incident_obj"), "snapshot", "")
            inv = self.investigator.run(
                sandbox_client=client, snapshot=snapshot, incident_id=s["incident_id"],
                diagnosis=d.to_dict(), incident=c["incident"], index=ins.node_index or {},
                vital_nodes=getattr(ins, "vital_nodes", []) or [], batch_date=getattr(ins, "batch_date", ""),
                usage=c["usage"], model_code=getattr(ins, "model_code", None) or {})
            c["investigation"] = inv
            self.store.save(s["incident_id"], "investigation.json", inv.to_dict())
            c["incident"]["investigation"] = inv.context_text()
            none = inv.confirmed is None
            log.info("    investigation: %s", (f"cause {inv.confirmed.rank} confirmed"
                                               + (" by code" if inv.confirmed.method == "code" else "")) if not none else
                     ("none confirmed" + (f" ({inv.error})" if inv.error else "")
                      + ("" if inv.refuted else "; no check ran on the data, so planning goes ahead")))
            # Escalate only when a check ran on the data and did not hold. Rejected or failed checks prove nothing,
            # so they do not block a valid diagnosis.
            if none and inv.refuted and (self.sr1_cfg.get("investigation") or {}).get(
                    "escalate_when_none_confirmed", True):
                return {"status": "escalated", "repair": {},
                        "reason": f"investigation: none of the {len(inv.hypotheses)} proposed causes was confirmed "
                                  "on a clone of the incident data; see the checks on the card"}
        return super().plan_repair(s)

    def _exact_facts(self, s, c) -> str:
        """Facts the reviewer steps must state exactly (reviewer.exact_facts): the run's error, the file and line
        before -> after for each planned change, and the dbt and decision commands. "" when unavailable."""
        try:
            from saferesolve.config import ROOT, load_yaml
            from saferesolve.agent import reviewer
            ins = c.get("inspection")
            repo = ROOT / ((load_yaml("sandbox.yml") or {}).get("dbt") or {}).get("project_dir", "host/olist_dbt")
            d = c.get("diagnosis")
            return reviewer.exact_facts(s.get("repair") or {}, getattr(ins, "model_code", None) or {},
                                        getattr(getattr(ins, "evidence", None), "items", None) or [], repo,
                                        s.get("incident_id", ""),
                                        (d.root_node if d is not None else None) or c["incident"].get("root_node") or "",
                                        c["incident"].get("macro_changes") or {})
        except Exception as e:                            # the steps still come, just less specific
            log.info("    reviewer steps: exact facts unavailable (%s)", type(e).__name__)
            return ""

    def _memory_text(self, s, c) -> str:
        """Decisions recorded on similar incidents' cards (reviewer.memory_text): approved steps to follow, rejected
        ones not to repeat. "" when there are none."""
        try:
            from saferesolve.agent import reviewer
            d = c.get("diagnosis")
            root = self.store.path(s["incident_id"], "card.json").parent.parent
            return reviewer.memory_text(root, getattr(d, "fault_class", "") or "",
                                        getattr(d, "root_node", "") or "", s.get("incident_id", ""))
        except Exception as e:                            # memory is reference; never stops the card
            log.info("    reviewer steps: memory unavailable (%s)", type(e).__name__)
            return ""

    def build_card(self, s):
        """The card with the investigation and the reviewer steps appended (card.md and card.json). The steps are
        written before the card is built, so their model call counts in the card's usage."""
        from saferesolve.agent import reviewer
        c = self._c(s)
        inv = c.get("investigation")
        steps, source, exact, memory = [], "", "", ""
        if c.get("diagnosis") is not None:                 # healthy runs close without a card worth reviewing
            exact, memory = self._exact_facts(s, c), self._memory_text(s, c)
            if self.reviewer_model is not None:
                client, settings = self.reviewer_model
                steps, source = reviewer.write_steps(client, settings, {**s, "status": s.get("status")},
                                                     inv.context_text() if inv else "", c["usage"],
                                                     exact=exact, memory=memory)
            else:
                steps, source = reviewer.template((c["diagnosis"].fault_class or "")), "template (no model)"
        card_state = s
        c["reviewer_steps"] = (steps, source) if steps else None
        out = super().build_card(card_state)
        extra, add = [], {}
        if inv is not None:
            extra.append(inv.markdown())
            add["investigation"] = inv.to_dict()
        if steps:
            extra.append(reviewer.markdown(steps, source))
            add["reviewer_steps"] = {"source": source, "steps": steps}
            self.store.save(s["incident_id"], "reviewer_steps.json", add["reviewer_steps"])
            # runbook.md: the same steps as the technical runbook for the engineer (nothing executed)
            self.store.save_text(s["incident_id"], "runbook.md", reviewer.runbook_markdown(
                steps, source, {**card_state, **out, "incident_id": s["incident_id"]}, exact, memory))
            extra.append("Technical runbook: runbook.md (next to this card).")
        if extra:
            md = self.store.path(s["incident_id"], "card.md")
            md.write_text(md.read_text(encoding="utf-8") + "\n\n" + "\n\n".join(extra) + "\n", encoding="utf-8")
            card = self.store.load(s["incident_id"], "card.json") or {}
            self.store.save(s["incident_id"], "card.json", {**card, **add})
        return out
