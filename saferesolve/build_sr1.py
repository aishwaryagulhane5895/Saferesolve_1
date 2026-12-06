"""Builds the SafeResolve graph: two models, the context builders, memory, the policy gate and the investigation.

The Diagnosis agent uses the main model (harness.yml). The Repair agent, the investigation and the reviewer steps
use the repair model (sr1.yml). The services are Sr1Services.
"""
import os
from pathlib import Path
from typing import Optional


def build_graph_sr1(host: str = "snowflake", root: Optional[str | Path] = None, checkpointer=None,
                    trace=None, incident_root=None, sr1_cfg: dict = None):
    from saferesolve.agent.diagnosis_agent import DiagnosisAgent
    from saferesolve.agent.docs import DocsIndex
    from saferesolve.agent.repair_agent import RepairAgent
    from saferesolve.agent.rules import RulesDiagnoser
    from saferesolve.config import STATE_DIR, load_yaml
    from saferesolve.context import ContextBuilder
    from saferesolve.graph import build_graph
    from saferesolve.guardrails import Budgets
    from saferesolve.memory.semantic import FixKnowledge
    from saferesolve.memory.store import MemoryStore
    from saferesolve.repair.policy import PolicyGate
    from saferesolve.services import build_source
    from saferesolve.store import IncidentStore
    from saferesolve.agent.investigate import Investigator
    from saferesolve.agent.models import build_models, load_config
    from saferesolve.services_sr1 import InvestigationProvider, Sr1Services, context_config

    cfg = sr1_cfg or load_config()
    harness = load_yaml("harness.yml") or {}
    budgets = Budgets.from_config(harness)
    from saferesolve.repair.actions.gate import Sr1Gate
    from saferesolve.repair.actions.registry import Registry
    registry = Registry.load()                       # config/actions.yml: the enabled action modules
    gate = Sr1Gate(PolicyGate.load(), registry)      # fix menu + action modules: the menu and the gate
    memory = MemoryStore.default()
    models = build_models(harness, cfg)
    (main, main_s), (rep, rep_s) = models["main"], models["repair"]
    n = budgets.tool_calls_per_agent_run
    docs = DocsIndex.from_config()
    owner = load_yaml("business_contracts.yml")
    diag_builder = ContextBuilder.default(load_yaml("context.yml"), memory_store=memory, owner_rules=owner)
    rep_builder = ContextBuilder.default(context_config(load_yaml("context.yml")), memory_store=memory,
                                         owner_rules=owner)
    rep_builder.providers.append(InvestigationProvider())
    # Shared lesson memory: approved fixes of similar past incidents, for both agents (memory/lessons.py)
    from saferesolve.memory.lessons import LessonProvider
    diag_builder.providers.append(LessonProvider(memory))
    rep_builder.providers.append(LessonProvider(memory))
    diag_agent = DiagnosisAgent(main, main_s, RulesDiagnoser.load(), memory, n, docs=docs, context_builder=diag_builder)
    repair_agent = RepairAgent(rep, rep_s, gate, FixKnowledge.load(), memory, n, docs=docs, context_builder=rep_builder)
    # The repair plan is never run. The plan the policy gate allows goes to the card as PROPOSED and a person
    # approves or rejects it.
    investigator = Investigator(rep, rep_s, cfg) if (cfg.get("investigation") or {}).get("enabled", True) else None
    # The investigation's own clone client, connected only when the investigation is on and the sandbox key is set.
    # Clones left open by a crashed run are dropped first.
    investigation_client = None
    if investigator is not None and (os.environ.get("SR_SANDBOX_KEY_PATH") or os.environ.get("SR_SANDBOX_CONNECTION")):
        from saferesolve.snowflake import SnowflakeSandbox
        investigation_client = SnowflakeSandbox.connect()
        for name in investigation_client.list_open():
            try:
                investigation_client.drop(name)
            except Exception:                        # left for the next start
                pass
    services = Sr1Services(build_source(host, root), IncidentStore(incident_root or STATE_DIR / "incidents"),
                           diagnosis_agent=diag_agent, repair_agent=repair_agent, memory_store=memory, gate=gate,
                           evidence_tokens=budgets.evidence_tokens, repair_tokens=budgets.repair_tokens,
                           min_agreement=int((harness.get("confidence") or {}).get("min_agreement", 1)),
                           investigator=investigator, sr1_cfg=cfg, reviewer_model=(rep, rep_s),
                           investigation_client=investigation_client)
    return build_graph(services, max_attempts=budgets.repair_attempts, checkpointer=checkpointer, trace=trace), services
