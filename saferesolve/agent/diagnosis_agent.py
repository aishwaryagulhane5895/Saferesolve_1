"""The Diagnosis agent: examines an incident with read-only tools and returns a Diagnosis (fault class, root node,
one-sentence cause, cited evidence ids). The validator checks the answer; a model failure raises LLMError and the
incident escalates.
"""
from saferesolve.agent.llm import ModelSettings, Usage
from saferesolve.agent.prompts import DIAGNOSIS_SYSTEM
from saferesolve.agent.tools import ToolGateway, diagnosis_tools, memory_ids, tool_loop
from saferesolve.contracts import FAULT_CLASSES, Diagnosis


def code_change_line(changes) -> str:
    """The code-computed fact 'which models' SQL differs from the reviewed project' (empty when unknown)."""
    if changes is None:
        return ""
    if not changes:
        return ("Model code (checked by code): every model's SQL equals the reviewed project, so no model's code "
                "was changed.")
    return ("Model code (checked by code): SQL differs from the reviewed project in "
            + ", ".join(changes[:8]) + (" ..." if len(changes) > 8 else "") + ".")


def summary(incident: dict, bundle, max_root_chars: int = 1500) -> str:
    lines = [f"Incident {incident.get('incident_id')} · kind {incident.get('incident_kind') or '-'}",
             f"Root: {incident.get('root_type') or '-'} {incident.get('test_kind') or ''} on "
             f"{incident.get('root_node') or '-'} · signature {incident.get('signature_id') or '-'}"]
    if incident.get("symptoms"):
        lines.append("Symptoms: " + "; ".join(map(str, incident["symptoms"][:8])))
    code = code_change_line(incident.get("code_changes"))
    if code:
        lines.append(code)
    if bundle and bundle.items:
        lines.append("Evidence items: " + ", ".join(f"{i.evidence_id} ({i.kind})" for i in bundle.items))
        # The key items are shown up front (root or load error, failing rows, the SQL, vitals), because a small model
        # often answers without reading the evidence. A code_change item goes first: it is added last to the bundle
        # and would otherwise fall outside the first six.
        # A data_origin item (code-built: where differing data enters the project) goes first for the same reason.
        key = sorted((i for i in bundle.items if i.kind in ("root", "load_error", "code_change", "data_origin", "rows",
                                                             "model_sql", "vital")),
                     key=lambda i: i.kind not in ("code_change", "data_origin"))[:6]
        budget = 5000
        for i in key or bundle.items[:1]:
            take = min(len(i.content), max_root_chars, budget)
            if take <= 0:
                break
            lines.append(f"Evidence {i.evidence_id} ({i.kind}, {i.source}, untrusted):\n{i.content[:take]}")
            budget -= take
    if bundle and bundle.omitted:
        lines.append(f"Left out to stay within budget: {', '.join(bundle.omitted)}")
    return "\n".join(lines)


class DiagnosisAgent:
    def __init__(self, model, settings: ModelSettings, rules=None, memory_store=None, max_tool_calls: int = 6,
                 trace=None, docs=None, context_builder=None):
        self.model, self.settings, self.rules, self.memory, self.docs = model, settings, rules, memory_store, docs
        self.context_builder, self.last_context = context_builder, None
        self.max_tool_calls, self.trace = max_tool_calls, trace

    def diagnose(self, incident: dict, bundle, usage: Usage, inputs: dict = None) -> Diagnosis:
        """inputs (optional, with a context builder): node_index, model_code, manifest_meta, run_time."""
        tools = diagnosis_tools(incident, bundle, self.rules, self.memory, self.docs)
        gateway = ToolGateway(tools, self.max_tool_calls, trace=self.trace)
        task = summary(incident, bundle)
        if self.context_builder is not None and inputs is not None:
            from saferesolve.context import ContextRequest, InsufficientContext
            from saferesolve.context.builder import log_context
            ctx = self.context_builder.build(ContextRequest(
                agent="diagnosis", incident={k: v for k, v in incident.items() if k != "incident_obj"},
                bundle=bundle, **inputs))
            self.last_context = ctx
            log_context(ctx)
            if ctx.check.decision != "ok":
                raise InsufficientContext(ctx.check.reason)
            task = ctx.render()
        messages = [{"role": "system", "content": DIAGNOSIS_SYSTEM + "\n\nTools:\n" + gateway.describe()},
                    {"role": "user", "content": task}]
        index = (inputs or {}).get("node_index") or {}

        def consistent(final):
            """Facts code can check are sent back once instead of failing validation later: CODE needs changed code,
            and a root must be a node of this run."""
            cls, root = str(final.get("fault_class") or "").upper(), final.get("root_node") or None
            if cls == "CODE" and incident.get("code_changes") == []:
                fix = ("no model's code differs from the reviewed project (checked by code), so it cannot be CODE. "
                       "Wrong values with unchanged code and files that loaded came in with the data: DATA")
                if incident.get("symptoms") and any("load" in str(x).lower() for x in incident["symptoms"]):
                    fix += " (or SOURCE if a file was missing or changed shape)"
                return fix + ". Give the corrected final answer."
            up = incident.get("code_changes_upstream") or []
            if cls == "CODE" and up and str(root or "") not in up and str(root or "").split(".")[-1] not in {
                    u.split(".")[-1] for u in up}:
                return (f"for CODE, root_node must be one of the changed models that feed the incident: "
                        f"{', '.join(up)} (code_change evidence). If none of their diffs explains the failing test, "
                        "it is not CODE. Give the corrected final answer.")
            if root and str(root).lower() != "null" and index and root not in index and not any(
                    n.get("name") == str(root).split(".")[-1] for n in index.values()):
                return (f"root_node {root!r} is not a node of this run; use a node id shown to you, or null. "
                        "Give the corrected final answer.")
            return None

        final = tool_loop(self.model, self.settings, usage, gateway, messages, "diagnosis", self.trace,
                          check_final=consistent)
        fault = str(final.get("fault_class") or "UNKNOWN").upper()
        node = final.get("root_node") or None
        cited = [str(e) for e in (final.get("cited_evidence") or []) if isinstance(e, (str, int))]
        # Context items (C-<section>-<n>) are reference, not evidence: they are dropped from the citations (and
        # logged) instead of making the diagnosis invalid. The evidence ids it cited still count.
        refs = [c for c in cited if c.startswith("C-")]
        if refs:
            import logging
            logging.getLogger("saferesolve.run").info("    citations of reference items dropped (not evidence): %s",
                                                      ", ".join(refs))
            cited = [c for c in cited if not c.startswith("C-")]
        retrieved = []                                            # memory ids the agent looked at (not citable)
        if self.memory is not None and any(c["tool"] == "search_incidents" for c in gateway.calls):
            retrieved = memory_ids(tools["search_incidents"].fn())
        # When the agent's class agrees with a playbook rule, code records that rule for the Repair agent.
        # The agent never sets rule_id itself.
        rule_id = None
        if self.rules is not None and incident.get("incident_obj") is not None:
            hint = self.rules.classify(incident["incident_obj"], bundle)
            rule_id = hint.rule_id if hint and hint.fault_class == fault else None
        return Diagnosis(incident_id=incident["incident_id"], rule_id=rule_id,
                         fault_class=fault if fault in FAULT_CLASSES else "UNKNOWN",
                         root_node=str(node) if node and str(node).lower() != "null" else None,
                         cause=str(final.get("cause") or "").strip(), cited_evidence=cited, mode="AGENT",
                         agreement=1, samples=1, model=self.settings.model, retrieved=sorted(set(retrieved)))
