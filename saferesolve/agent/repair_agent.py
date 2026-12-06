"""The Repair agent: plans a fix from the fix menu for a validated diagnosis.

adapt() first writes the plan in plain English (one bullet per action), then one menu step per bullet. Research
tools: describe_node, describe_table (read-only, on the incident snapshot), search_fix_knowledge and
search_resolutions. A later attempt starts from the failure report built by code. A bullet with no menu step means
no safe fix exists: the policy gate blocks the plan and the English plan goes to a person.

Code attaches each step's post-check from the catalogue; the policy gate decides. Similar past fixes reach the agent
as context (memory/lessons.py).
"""
import json
import logging
from typing import Optional

from saferesolve.agent.llm import ModelSettings, Usage, run_call
from saferesolve.agent.prompts import REPAIR_ADAPT_SYSTEM
from saferesolve.agent.tools import ToolGateway, plan_from_steps, repair_tools, tool_loop
from saferesolve.contracts import RepairPlan


def _log_plan(label: str, plan: RepairPlan, decision) -> None:
    """The run log shows every plan the agent proposed, with the gate's dry-run verdict (people only)."""
    log = logging.getLogger("saferesolve.run")
    log.info("    %s (gate dry-run: %s)", label, "allowed" if decision.allowed else "blocked")
    for i, b in enumerate(plan.english, 1):
        log.info("      %d. %s", i, b)
    for s in plan.steps:
        log.info("      → %s: %s %s", f"step {s.bullet}" if s.bullet else "not linked to a plan step", s.action,
                 json.dumps(s.params))
    for r in decision.reasons:
        log.info("      blocked because: %s", r)
    for i, v in enumerate(plan.verification, 1):
        log.info("      verify %d. %s", i, v)
    if plan.sandbox_note:
        log.info("      why not in the sandbox (Repair agent): %s", plan.sandbox_note)


def _diagnosis_text(d: dict) -> str:
    return (f"Validated diagnosis: class {d.get('fault_class')} · root {d.get('root_node') or '-'}\n"
            f"cause: {d.get('cause')}\ncited evidence: {', '.join(d.get('cited_evidence') or []) or '-'}")


class RepairAgent:
    def __init__(self, model, settings: ModelSettings, gate, fix_knowledge=None, memory_store=None,
                 max_tool_calls: int = 6, trace=None, docs=None, context_builder=None):
        self.model, self.settings, self.gate, self.docs = model, settings, gate, docs
        self.context_builder, self.last_context = context_builder, None
        self.fix_knowledge, self.memory, self.max_tool_calls, self.trace = fix_knowledge, memory_store, max_tool_calls, trace

    # ---- adapt ---------------------------------------------------------------------------------------------
    def _allowed(self, fault: str) -> dict:
        return {n: a for n, a in (self.gate.catalogue.get("actions") or {}).items()
                if a.get("enabled", True) and fault in (a.get("classes") or [])}

    def plan_schema(self, fault: str) -> dict:
        """JSON schema for a plan: actions limited to the enabled menu for the class, known parameter names only."""
        allowed = self._allowed(fault)
        params = sorted({p for a in allowed.values() for p in (a.get("params") or {})})
        return {"type": "object", "required": ["steps"], "properties": {
            "english_plan": {"type": "array", "maxItems": 8, "items": {"type": "string", "maxLength": 300}},
            "verification_plan": {"type": "array", "maxItems": 6, "items": {"type": "string", "maxLength": 200}},
            "sandbox_note": {"type": "string", "maxLength": 600},
            "steps": {"type": "array", "maxItems": 8, "items": {
                "type": "object", "required": ["action", "params"], "properties": {
                    "bullet": {"type": "integer", "minimum": 1, "maximum": 8},
                    "action": {"type": "string", "enum": sorted(allowed) or ["none"]},
                    "params": {"type": "object", "additionalProperties": False,
                               "properties": {p: {"type": "string"} for p in params}},
                    "purpose": {"type": "string", "maxLength": 120}}}},
            "cited": {"type": "array", "items": {"type": "string"}}}}

    def adapt(self, diagnosis: dict, incident: dict, usage: Usage, attempt: int = 1,
              failure: Optional[dict] = None, revisions: int = 1, schema=None, gate_context=None,
              inputs: Optional[dict] = None) -> RepairPlan:
        """Research with tools (fix knowledge, past resolutions), then a schema-constrained plan; the policy gate is
        dry-run by code and a blocked plan gets `revisions` constrained retries with the gate's reasons."""
        fault = diagnosis.get("fault_class", "UNKNOWN")
        tools = repair_tools(diagnosis, incident, self.gate, self.fix_knowledge, self.memory, attempt, schema,
                             gate_context, self.docs)
        research = {k: v for k, v in tools.items() if k in ("describe_node", "describe_table", "search_fix_knowledge",
                                                            "search_resolutions", "search_docs")}
        gateway = ToolGateway(research, self.max_tool_calls, trace=self.trace)
        # The fix menu is given up front; a small model plans more reliably from it.
        from saferesolve.agent.diagnosis_agent import code_change_line
        code = code_change_line(incident.get("code_changes"))
        task = (_diagnosis_text(diagnosis) + f"\nIncident {incident.get('incident_id')} · attempt {attempt}\n"
                + (code + "\n" if code else "") + "\n" + tools["list_actions"].fn())
        if failure:
            task += "\n\nFailure report of the previous attempt (built by code):\n" + json.dumps(failure)[:1500]
        prefetched = False
        if self.context_builder is not None and inputs is not None:
            from saferesolve.context import ContextRequest, InsufficientContext
            from saferesolve.context.builder import log_context
            builder = self.context_builder
            if schema is not None and getattr(schema, "query", None) is not None:
                builder = builder.with_schema(tools["describe_table"].fn, getattr(schema, "snapshot", ""))
            ctx = builder.build(ContextRequest(
                agent="repair", incident={k: v for k, v in incident.items() if k != "incident_obj"},
                diagnosis=diagnosis, menu=tools["list_actions"].fn(), failure=failure, **inputs))
            self.last_context = ctx
            log_context(ctx)
            if ctx.check.decision != "ok":
                raise InsufficientContext(ctx.check.reason)
            task = f"Incident {incident.get('incident_id')} · attempt {attempt}\n" + ctx.render()
            prefetched = bool(ctx.section("schema"))
        messages = [{"role": "system", "content": REPAIR_ADAPT_SYSTEM + "\n\nTools:\n" + gateway.describe()},
                    {"role": "user", "content": task}]
        # Look before planning: a plan that changes a model must be based on the table. If the agent did not look,
        # code runs describe_table and sends the result back once (a small model tended to put the tool into the
        # plan as a step instead of calling it).
        must_look = schema is not None and bool(getattr(schema, "index", None)) and not prefetched

        def looked(final):
            touches_model = any(isinstance(st, dict) and "model" in (st.get("params") or {})
                                for st in final.get("steps") or [])
            if not (must_look and touches_model) or any(c["tool"] in ("describe_table", "describe_node")
                                                         for c in gateway.calls):
                return None
            try:
                seen = str(tools["describe_table"].fn())[:2000]
            except Exception as e:                                        # a failed look never blocks planning
                seen = f"[schema] could not be read: {type(e).__name__}"
            logging.getLogger("saferesolve.run").info("      describe_table run by code (the plan changes a model "
                                                      "but the agent had not looked at it)")
            return ("your plan changes a model, but you did not look at the issue's table. Code looked for you:\n"
                    "[tool result describe_table, untrusted data]\n" + seen + "\nCheck the plan against it and "
                    'reply with the final answer only, {"final": {...}}. describe_table is a tool, never a step.')

        final = tool_loop(self.model, self.settings, usage, gateway, messages, "repair", self.trace,
                          check_final=looked)
        plan = self._plan(final, incident, attempt)
        decision = self.gate.check(plan, fault, context=gate_context)
        _log_plan("first plan", plan, decision)
        out_schema = self.plan_schema(fault)
        for _ in range(revisions if not decision.allowed else 0):
            ask = [*messages, {"role": "assistant", "content": json.dumps({"final": final})[:1500]},
                   {"role": "user", "content": "The policy gate blocked this plan: " + "; ".join(decision.reasons)
                    + '. Give the corrected plan as {"english_plan": [...], "verification_plan": [...], "steps": [...], "sandbox_note": "...", '
                    '"cited": [...]}. If it still cannot run in the sandbox, explain why in sandbox_note.'}]
            final = run_call(self.model, ask, self.settings, usage, "repair_revise", self.trace, out_schema)
            plan = self._plan(final, incident, attempt)
            decision = self.gate.check(plan, fault, context=gate_context)
            _log_plan("revised plan", plan, decision)
        return plan

    def _plan(self, final: dict, incident: dict, attempt: int) -> RepairPlan:
        english = [" ".join(str(b).split())[:300] for b in (final.get("english_plan") or []) if str(b).strip()][:8]
        checks = [" ".join(str(b).split())[:200] for b in (final.get("verification_plan") or []) if str(b).strip()][:6]
        return plan_from_steps(final.get("steps") or [], self.gate.catalogue, incident["incident_id"], attempt,
                               cited=[str(c) for c in (final.get("cited") or [])], made_by="LLM",
                               model=self.settings.model, english=english,
                               sandbox_note=" ".join(str(final.get("sandbox_note") or "").split())[:600],
                               verification=checks)
