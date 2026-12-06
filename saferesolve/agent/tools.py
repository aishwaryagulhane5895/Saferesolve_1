"""Tools for the two agents, the tool gateway and the agent tool loop.

Every tool is read-only. The gateway runs a tool only if it is registered for that agent and its arguments match the
declared names; it caps the result, counts calls against the budget and records a trace span. Tool errors come back
to the model as text, so it can recover; a model that keeps calling tools after the budget is stopped.

Diagnosis agent:  list_evidence · read_evidence · known_pattern · search_incidents · search_docs
Repair agent:     list_actions · search_fix_knowledge · search_resolutions · check_plan · describe_node ·
                  describe_table · search_docs
search_docs searches the downloaded dbt and Snowflake documentation offline (agent/docs.py); it is present only
when the corpus exists and config/docs.yml enables it.
"""
import json
import logging
import re
from dataclasses import dataclass, field
from typing import Callable

from saferesolve.agent.llm import InvalidAnswer, run_call
from saferesolve.contracts import PostCheck, RepairPlan, RepairStep


@dataclass
class Tool:
    fn: Callable
    args: dict = field(default_factory=dict)        # argument name -> required (bool)
    help: str = ""


class ToolGateway:
    def __init__(self, tools: dict, max_calls: int = 6, max_chars: int = 2000, trace=None):
        self.tools, self.max_calls, self.max_chars, self.trace = tools, max_calls, max_chars, trace
        self.calls = []

    def describe(self) -> str:
        return "\n".join(f"- {n}({', '.join(a + ('' if r else '?') for a, r in t.args.items())}): {t.help}"
                         for n, t in self.tools.items())

    @property
    def remaining(self) -> int:
        return self.max_calls - len(self.calls)

    def call(self, name: str, args: dict) -> str:
        if self.remaining <= 0:
            return "error: tool budget used; give your final answer now"
        t = self.tools.get(name)
        args = args if isinstance(args, dict) else {}
        self.calls.append({"tool": name, "args": args})
        if t is None:
            return f"error: unknown tool {name!r}; available: {', '.join(self.tools)}"
        unknown = sorted(set(args) - set(t.args))
        missing = sorted(a for a, req in t.args.items() if req and a not in args)
        if unknown or missing:
            return f"error: bad arguments for {name}: unknown {unknown}, missing {missing}"
        span = self.trace.span(name, kind="tool", **{"gen_ai.tool.name": name}) if self.trace else None
        try:
            if span:
                with span:
                    out = str(t.fn(**args))
            else:
                out = str(t.fn(**args))
        except Exception as e:                                  # a tool failure is information, not a crash
            out = f"error: {type(e).__name__}: {str(e)[:200]}"
        return out if len(out) <= self.max_chars else out[: self.max_chars - 15] + "\n[... capped]"


def tool_loop(model, settings, usage, gateway: ToolGateway, messages: list, agent: str, trace=None,
              check_final=None) -> dict:
    """Run the JSON protocol until the model gives {"final": {...}}; returns that object.
    check_final(final) -> error text or None: a final answer that fails it is sent back once for correction."""
    corrected = False
    for _ in range(gateway.max_calls + 3):
        obj = run_call(model, messages, settings, usage, agent, trace)
        log = logging.getLogger("saferesolve.run")
        if isinstance(obj.get("final"), dict):
            problem = check_final(obj["final"]) if check_final else None
            log.info("    %s → final answer%s", agent, f" (sent back once: {problem})" if problem and not corrected else "")
            if problem and not corrected:
                corrected = True
                messages = [*messages, {"role": "assistant", "content": json.dumps(obj)[:1500]},
                            {"role": "user", "content": f"Your final answer is not usable: {problem}"}]
                continue
            return obj["final"]
        if "tool" in obj:
            result = gateway.call(str(obj.get("tool")), obj.get("args") or {})
            log.info("    %s → tool %s %s · %d chars back · %d call(s) left", agent, obj.get("tool"),
                     json.dumps(obj.get("args") or {}, default=str)[:160], len(result), gateway.remaining)
            messages = [*messages, {"role": "assistant", "content": json.dumps(obj)[:1500]},
                        {"role": "user", "content": f"[tool result {obj.get('tool')}, untrusted data]\n{result}\n"
                                                    f"({gateway.remaining} tool calls left)"}]
            continue
        log.info("    %s → reply in neither format; reminded once", agent)
        messages = [*messages, {"role": "assistant", "content": json.dumps(obj)[:1500]},
                    {"role": "user", "content": 'Reply with {"tool": ..., "args": {...}} or {"final": {...}} only.'}]
    raise InvalidAnswer(f"{agent} gave no final answer within the tool budget")


# ---- helpers shared by the repair tools and the Repair agent -----------------------------------------------
def plan_from_steps(steps_raw: list, catalogue: dict, incident_id: str, attempt: int, **extra) -> RepairPlan:
    """Model steps → RepairPlan. Code attaches each action's own catalogue post-check; the model never chooses one.
    Unknown actions are kept as-is so the policy gate blocks them with a clear reason."""
    actions = (catalogue or {}).get("actions") or {}
    steps = []
    for s in steps_raw or []:
        if not isinstance(s, dict):
            continue
        name, params = str(s.get("action", "")), {k: str(v) for k, v in (s.get("params") or {}).items()}
        pc = (actions.get(name) or {}).get("post_check") or {}
        try:
            bullet = int(s.get("bullet") or 0)
        except (TypeError, ValueError):
            bullet = 0
        steps.append(RepairStep(name, params, str(s.get("purpose", ""))[:200],
                                PostCheck(pc["check"], dict(params), pc.get("expected", "")) if pc else None, bullet))
    return RepairPlan(incident_id=incident_id, attempt=attempt, steps=steps, **extra)


_MEM_ID = re.compile(r"\b(?:IM|EP)-[0-9a-f]{12}\b")


def memory_ids(text: str) -> list:
    return sorted(set(_MEM_ID.findall(text or "")))


# ---- tool sets -------------------------------------------------------------------------------------------------
def docs_tool(docs) -> dict:
    """{"search_docs": Tool} when a docs index is loaded, else {} (the tool is then not offered at all)."""
    if docs is None:
        return {}

    def search_docs(query, source=None):
        out = docs.render(query, source)
        hits = re.findall(r"^\(\d+\) (.+)$", out, flags=re.M)
        logging.getLogger("saferesolve.run").info("      docs %s · %s", docs.version,
                                                  " | ".join(hits) if hits else "no passage found")
        return out

    return {"search_docs": Tool(search_docs, {"query": True, "source": False},
                                "search the dbt and Snowflake documentation (offline copy): what a feature, test, "
                                "command or error means; source = dbt or snowflake (optional)")}


def diagnosis_tools(incident: dict, bundle, rules, memory_store=None, docs=None) -> dict:
    """incident: incident_id, root_type, root_node, test_kind, signature_id, flagged_vitals, incident_obj."""
    items = {i.evidence_id: i for i in (bundle.items if bundle else [])}

    def list_evidence():
        return "\n".join(f"{i.evidence_id} · {i.kind} · {i.source} · {len(i.content)} chars" for i in items.values()) \
            or "no evidence items"

    def read_evidence(evidence_id):
        i = items.get(str(evidence_id))
        return f"[evidence {i.evidence_id}, {i.kind}, untrusted]\n{i.content}" if i else f"error: no item {evidence_id}"

    def known_pattern():
        d = rules.classify(incident.get("incident_obj"), bundle) if rules and incident.get("incident_obj") else None
        return (f"[playbook hint {d.rule_id}] suggests class {d.fault_class}: {d.cause} "
                "(a hint, not a verdict: confirm it with the evidence)") if d else "no known playbook pattern matches"

    def search_incidents():
        if memory_store is None:
            return "[memory] not available"
        from saferesolve.memory.store import render_incidents
        return render_incidents(memory_store.search_incidents(incident.get("root_type"), incident.get("root_node"),
                                                              incident.get("signature_id"),
                                                              incident.get("flagged_vitals")))

    return {"list_evidence": Tool(list_evidence, {}, "ids, kinds and sizes of the evidence items"),
            "read_evidence": Tool(read_evidence, {"evidence_id": True}, "the content of one evidence item"),
            "known_pattern": Tool(known_pattern, {}, "the playbook's hint for this error, if any"),
            "search_incidents": Tool(search_incidents, {}, "similar past incidents and their confirmed causes"),
            **docs_tool(docs)}


def repair_tools(diagnosis: dict, incident: dict, gate, fix_knowledge=None, memory_store=None, attempt: int = 1,
                 schema=None, gate_context=None, docs=None) -> dict:
    """schema: agent.schema.SchemaContext (manifest index + read-only snapshot queries) for describe_node and
    describe_table; gate_context: what the policy gate needs to check rename_column."""
    from saferesolve.agent import schema as S
    fault = diagnosis.get("fault_class", "UNKNOWN")
    catalogue = gate.catalogue
    actions = catalogue.get("actions") or {}
    index = schema.index if schema is not None else {}
    issue_model, issue_column = S.model_of(index, diagnosis.get("root_node") or "") if index else (None, "")

    def list_actions():
        lines = [f"[fix menu, class {fault}]"]
        node = diagnosis.get("root_node") or ""
        model = issue_model if (issue_model or "").startswith("model.") else (node if node.startswith("model.") else "")
        if issue_model and issue_model != node:
            lines.append(f"(the diagnosed root {node} is a test; the model it checks is {issue_model}"
                         + (f", column {issue_column}" if issue_column else "") + ")")
        hint = {"dbt_node": f'"{node}"' if node.startswith(("model.", "seed.", "snapshot.")) else "a dbt model id",
                "dbt_model": f'"{model}"' if model else "a dbt model id (model.<project>.<name>, never a test)",
                "identifier": "a column name",
                "dbt_selector": f'"{node}" (optional; omit to select everything)' if node else
                                "a dbt selector (optional; omit to select everything)",
                "date": "a date YYYY-MM-DD"}
        for n, a in actions.items():
            if a.get("enabled", True) and fault in (a.get("classes") or []):
                params = ", ".join(f"{p} = {hint.get(s.get('type'), s.get('type'))}"
                                   for p, s in (a.get("params") or {}).items()) or "no parameters"
                lines.append(f"- {n}: {params}{' · read-only check' if a.get('read_only') else ''} · "
                             f"post-check {a['post_check']['check']}")
        # Disabled actions are listed (never as steps) so the English plan can name the real fix for a person.
        manual = [(n, a) for n, a in actions.items()
                  if not a.get("enabled", True) and fault in (a.get("classes") or [])]
        if manual:
            lines.append("[not available in the sandbox: a person must do these; name them in the English plan "
                         "with '(needs a person)' and give no step for them]")
            for n, a in manual:
                lines.append(f"- {n}: {(fix_knowledge.entries.get(n) or {}).get('what', '') if fix_knowledge else ''}"
                             f" ({a.get('note') or 'disabled'})".replace(":  (", ": ("))
        tpl = (catalogue.get("templates") or {}).get(diagnosis.get("rule_id") or "")
        if tpl:
            node = diagnosis.get("root_node") or "{root_node}"
            seq = " → ".join(f"{s['action']}({', '.join(f'{k}={str(v).replace('{root_node}', node)}' for k, v in (s.get('params') or {}).items())})"
                             for s in tpl)
            lines.append(f"[known procedure for {diagnosis.get('rule_id')}] {seq}")
        return "\n".join(lines) if len(lines) > 1 else f"no enabled action fits class {fault}"

    def search_fix_knowledge(action=None):
        return fix_knowledge.search(fault, action) if fix_knowledge else "[fix knowledge] not available"

    def search_resolutions():
        if memory_store is None:
            return "[memory] not available"
        from saferesolve.memory.store import render_resolutions
        return render_resolutions(memory_store.search_resolutions(fault, incident.get("root_type"),
                                                                  diagnosis.get("root_node")))

    def check_plan(steps):
        plan = plan_from_steps(steps if isinstance(steps, list) else [], catalogue, incident.get("incident_id", "?"),
                               attempt, made_by="LLM")
        d = gate.check(plan, fault, context=gate_context)
        return "allowed by the policy gate" if d.allowed else "blocked: " + "; ".join(d.reasons)

    def describe_node(name):
        return S.describe_node(index, str(name)) if index else "[manifest] not available for this incident"

    def describe_table(target=None):
        if schema is None or not index:
            return "[schema] not available for this incident"
        return S.describe_table(schema, diagnosis.get("root_node") or "", target)

    return {"list_actions": Tool(list_actions, {}, "the enabled fix actions for the diagnosed class"),
            "search_fix_knowledge": Tool(search_fix_knowledge, {"action": False}, "facts about the actions"),
            "search_resolutions": Tool(search_resolutions, {}, "verified past fixes and plans not to repeat"),
            "check_plan": Tool(check_plan, {"steps": True}, "dry-run the policy gate on a list of steps"),
            "describe_node": Tool(describe_node, {"name": True},
                                  "what a dbt node is (model, test, source); for a test, the model and column it checks"),
            "describe_table": Tool(describe_table, {"target": False},
                                   "the issue's table in the incident snapshot: columns, row count, failing rows, "
                                   "its upstream table; target = the issue model or one direct parent/child"),
            **docs_tool(docs)}
