"""SafeResolve's services with the investigation step added before repair planning. SafeResolve is not changed.

    plan_repair (attempt 1, valid diagnosis, sandbox available):
        Investigator.run -> investigation.json in the incident folder -> the result goes into the repair context
        (InvestigationProvider). If no cause is confirmed and the config says so, the incident escalates here with
        the checks on the card. Otherwise SafeResolve's own plan_repair runs (with the repair model), followed by its
        own policy gate, sandbox and verifier, unchanged.
    build_card: SafeResolve's card, plus an "Investigation" section (card.md) and the investigation (card.json).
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
    """SafeResolve's context.yml with an investigation section added to the repair context, right after the menu."""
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
    def __init__(self, *args, investigator=None, sr1_cfg=None, reviewer_model=None, **kw):
        super().__init__(*args, **kw)
        self.investigator, self.sr1_cfg = investigator, sr1_cfg or {}
        self.reviewer_model = reviewer_model     # (client, settings) that writes the reviewer's steps; None = template

    def plan_repair(self, s):
        c = self._c(s)
        d = c.get("diagnosis")
        if (self.investigator is not None and self.sandbox is not None and d is not None and d.valid
                and "investigation" not in c):
            ins = c["inspection"]
            snapshot = s.get("snapshot") or getattr(c["incident"].get("incident_obj"), "snapshot", "")
            inv = self.investigator.run(
                sandbox_client=self.sandbox.trial.sbx, snapshot=snapshot, incident_id=s["incident_id"],
                diagnosis=d.to_dict(), incident=c["incident"], index=ins.node_index or {},
                vital_nodes=getattr(ins, "vital_nodes", []) or [], batch_date=getattr(ins, "batch_date", ""),
                usage=c["usage"])
            c["investigation"] = inv
            self.store.save(s["incident_id"], "investigation.json", inv.to_dict())
            c["incident"]["investigation"] = inv.context_text()
            none = inv.confirmed is None
            log.info("    investigation: %s", f"cause {inv.confirmed.rank} confirmed" if not none else
                     ("none confirmed" + (f" ({inv.error})" if inv.error else "")))
            if none and inv.hypotheses and (self.sr1_cfg.get("investigation") or {}).get(
                    "escalate_when_none_confirmed", True):
                return {"status": "escalated", "repair": {},
                        "reason": f"investigation: none of the {len(inv.hypotheses)} proposed causes was confirmed "
                                  "on a clone of the incident data; see the checks on the card"}
        return super().plan_repair(s)

    def build_card(self, s):
        """SafeResolve's card, then the investigation and the reviewer's steps appended (card.md and card.json).
        The steps are written before SafeResolve builds the card, so their model call is in the card's usage."""
        from sr1 import reviewer
        c = self._c(s)
        inv = c.get("investigation")
        steps, source = [], ""
        if c.get("diagnosis") is not None:                 # healthy runs close without a card worth reviewing
            if self.reviewer_model is not None:
                client, settings = self.reviewer_model
                steps, source = reviewer.write_steps(client, settings, {**s, "status": s.get("status")},
                                                     inv.context_text() if inv else "", c["usage"])
            else:
                steps, source = reviewer.template((c["diagnosis"].fault_class or "")), "template (no model)"
        out = super().build_card(s)
        extra, add = [], {}
        if inv is not None:
            extra.append(inv.markdown())
            add["investigation"] = inv.to_dict()
        if steps:
            extra.append(reviewer.markdown(steps, source))
            add["reviewer_steps"] = {"source": source, "steps": steps}
            self.store.save(s["incident_id"], "reviewer_steps.json", add["reviewer_steps"])
        if extra:
            md = self.store.path(s["incident_id"], "card.md")
            md.write_text(md.read_text(encoding="utf-8") + "\n\n" + "\n\n".join(extra) + "\n", encoding="utf-8")
            card = self.store.load(s["incident_id"], "card.json") or {}
            self.store.save(s["incident_id"], "card.json", {**card, **add})
        return out
