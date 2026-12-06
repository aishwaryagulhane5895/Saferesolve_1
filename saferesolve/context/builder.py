"""ContextBuilder: deterministic assembly of one agent's task context from independent providers.

    build(request) -> AgentContext
      1 collect      every provider registered for this agent and a section configured for it (config/context.yml)
      2 guard        LeakageGuard drops items carrying fault ids, evaluator-only labels or credentials
      3 dedupe       identical text (same SHA-256) is kept once
      4 order        sections in configured priority, items by relevance (stable, so the same input gives the same
                     context)
      5 budget       per-section and total token caps (chars / 3); citable evidence is never cut (left out whole
                     and listed), other text is cut at the cap with a marker
      6 validate     required sections present (else insufficient_evidence), freshness against the run time,
                     consistency of root node, code facts and diagnosis with the manifest
      7 final check  the rendered text is checked by the guard again (ContextLeak if anything slipped through)

No model is called here and nothing is ranked by a model: the same incident always yields the same context.
"""
import math
from datetime import datetime, timedelta

from saferesolve.context.contracts import AgentContext, ContextCheck, ContextRequest
from saferesolve.context.guard import LeakageGuard
from saferesolve.context import providers as P


def tokens(text: str) -> int:
    return math.ceil(len(text or "") / 3)


def _time(v):
    try:
        return datetime.fromisoformat(str(v).replace("Z", "+00:00")).replace(tzinfo=None)
    except (TypeError, ValueError):
        return None


class InsufficientContext(Exception):
    """Required context is missing: the agent is not called and the incident escalates."""


class ContextBuilder:
    def __init__(self, providers: list, cfg: dict, guard: LeakageGuard = None):
        self.providers, self.cfg, self.guard = list(providers), cfg or {}, guard or LeakageGuard()

    @classmethod
    def default(cls, cfg: dict, *, memory_store=None, owner_rules: dict = None, schema_describe=None,
                snapshot: str = "") -> "ContextBuilder":
        return cls([P.IncidentProvider(), P.DiagnosisProvider(), P.VitalsProvider(), P.CodeFactProvider(),
                    P.MenuProvider(),
                    P.EvidenceProvider(), P.DbtModelProvider(), P.ContractProvider(owner_rules), P.LineageProvider(),
                    P.SchemaProvider(schema_describe, snapshot), P.MemoryProvider(memory_store),
                    P.FailureProvider()], cfg)

    def with_schema(self, describe, snapshot: str = "") -> "ContextBuilder":
        """A copy whose SchemaProvider reads this incident's snapshot (the describe function is per incident)."""
        provs = [P.SchemaProvider(describe, snapshot) if isinstance(p, P.SchemaProvider) else p
                 for p in self.providers]
        return ContextBuilder(provs, self.cfg, self.guard)

    def build(self, req: ContextRequest) -> AgentContext:
        acfg = self.cfg.get(req.agent) or {}
        caps = acfg.get("sections") or {}
        order = list(caps)
        items = []
        for p in self.providers:
            if req.agent in p.agents and p.section in caps:
                items += p.provide(req)
        items, removed = self.guard.filter(items)
        seen, unique, omitted = set(), [], []
        for i in items:
            if i.provenance.content_hash in seen:
                omitted.append(f"{i.item_id}: duplicate")
                continue
            seen.add(i.provenance.content_hash)
            unique.append(i)
        unique.sort(key=lambda i: (order.index(i.section), -i.relevance))
        total, used, used_by, kept = int(acfg.get("total_tokens", 4000)), 0, {}, []
        for i in unique:
            cap = int(caps.get(i.section, 0))
            room = min(cap - used_by.get(i.section, 0), total - used)
            need = tokens(i.render())
            if need > room:
                if i.citable or room < 60:
                    omitted.append(f"{i.item_id}: over the {i.section} budget")
                    continue
                cut = max(0, len(i.text) - (need - room) * 3 - 40)
                i = i.model_copy(update={"text": i.text[:cut] + "\n[... cut to the context budget]"})
                need = tokens(i.render())
            i = i.model_copy(update={"tokens": need})
            used_by[i.section] = used_by.get(i.section, 0) + need
            used += need
            kept.append(i)
        ctx = AgentContext(agent=req.agent, incident_id=str(req.incident.get("incident_id", "")), items=kept,
                           omitted=omitted, budget_tokens=total, used_tokens=used,
                           check=self.validate(req, kept, removed))
        self.guard.assert_clean(ctx.render())
        return ctx

    def validate(self, req: ContextRequest, items: list, removed: list) -> ContextCheck:
        acfg = self.cfg.get(req.agent) or {}
        present = {i.section for i in items}
        missing = [s for s in acfg.get("required") or [] if s not in present]
        if req.agent == "diagnosis" and "evidence" in present and not any(
                i.section == "evidence" and i.title.split()[-1] in ("root", "load_error", "vital", "failing_node")
                for i in items):
            missing.append("evidence (no root, load error or vital item)")
        stale, anchor = [], _time(req.run_time)
        limit = timedelta(days=float(self.cfg.get("max_age_days", 3)))
        for i in items:
            t = _time(i.provenance.captured_at)
            if anchor and t and anchor - t > limit:
                stale.append(f"{i.item_id} ({i.provenance.captured_at})")
        bad, idx = [], req.node_index
        root = req.incident.get("root_node")
        if idx and root and root not in idx:
            bad.append(f"root node {root} is not in the run's manifest")
        for m in req.incident.get("code_changes") or []:
            if req.model_code and m not in req.model_code:
                bad.append(f"code fact names {m}, which is not a model of this run")
        d = req.diagnosis or {}
        if idx and d.get("root_node") and d["root_node"] not in idx:
            bad.append(f"diagnosed root {d['root_node']} is not in the run's manifest")
        return ContextCheck(decision="insufficient_evidence" if missing else "ok", missing=missing, stale=stale,
                            inconsistent=bad, removed_by_guard=removed)


def log_context(ctx) -> None:
    """One run-log line per built context, plus any validation finding."""
    import logging
    from collections import Counter
    log = logging.getLogger("saferesolve.run")
    secs = Counter(i.section for i in ctx.items)
    log.info("    context · %s · %d/%d tokens · %s · omitted %d · guard removed %d", ctx.agent, ctx.used_tokens,
             ctx.budget_tokens, ", ".join(f"{k} {v}" for k, v in secs.items()), len(ctx.omitted),
             len(ctx.check.removed_by_guard))
    for label, vals in (("missing", ctx.check.missing), ("stale", ctx.check.stale),
                        ("inconsistent", ctx.check.inconsistent), ("removed by the leakage guard",
                                                                   ctx.check.removed_by_guard)):
        if vals:
            log.info("      context %s: %s", label, "; ".join(vals)[:400])
