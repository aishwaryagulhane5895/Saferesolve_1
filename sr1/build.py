"""The SafeResolve graph with two models and the investigation step.

Same construction as saferesolve.services.build_core_graph (memory, docs, context layer, sandbox, budgets) with three
differences: the Repair agent uses the repair model (config/sr1.yml), an Investigator uses the same repair model, and
the services are Sr1Services. The Diagnosis agent and every other call keep SafeResolve's model.
"""
import os
from pathlib import Path
from typing import Optional


def build_graph_sr1(host: str = "snowflake", root: Optional[str | Path] = None, checkpointer=None,
                    use_sandbox: Optional[bool] = None, trace=None, incident_root=None, sr1_cfg: dict = None):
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
    from sr1.investigate import Investigator
    from sr1.models import build_models, load_config
    from sr1.services import InvestigationProvider, Sr1Services, context_config

    cfg = sr1_cfg or load_config()
    harness = load_yaml("harness.yml") or {}
    budgets = Budgets.from_config(harness)
    gate = PolicyGate.load()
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
    diag_agent = DiagnosisAgent(main, main_s, RulesDiagnoser.load(), memory, n, docs=docs, context_builder=diag_builder)
    repair_agent = RepairAgent(rep, rep_s, gate, FixKnowledge.load(), memory, n, docs=docs, context_builder=rep_builder)
    if use_sandbox is None:
        use_sandbox = bool(os.environ.get("SR_SANDBOX_KEY_PATH") or os.environ.get("SR_SANDBOX_CONNECTION"))
    stage = None
    if use_sandbox:
        from saferesolve.sandbox.stage import SandboxStage
        from saferesolve.sandbox.trial import clones_awaiting_review
        stage = SandboxStage.connect()
        keep = clones_awaiting_review(IncidentStore(incident_root or STATE_DIR / "incidents").cards())
        stage.trial.cleanup_leftovers(keep)
    investigator = Investigator(rep, rep_s, cfg) if (cfg.get("investigation") or {}).get("enabled", True) else None
    services = Sr1Services(build_source(host, root), IncidentStore(incident_root or STATE_DIR / "incidents"),
                           diagnosis_agent=diag_agent, repair_agent=repair_agent, memory_store=memory, gate=gate,
                           sandbox_stage=stage, evidence_tokens=budgets.evidence_tokens,
                           min_agreement=int((harness.get("confidence") or {}).get("min_agreement", 1)),
                           investigator=investigator, sr1_cfg=cfg, reviewer_model=(rep, rep_s))
    return build_graph(services, max_attempts=budgets.repair_attempts, checkpointer=checkpointer, trace=trace), services
