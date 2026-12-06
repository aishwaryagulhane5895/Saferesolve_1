"""Context layer: typed, deterministic, budgeted and leak-checked context for the Diagnosis and Repair agents.

    from saferesolve.context import ContextBuilder, ContextRequest
    ctx = ContextBuilder.default(load_yaml("context.yml")).build(ContextRequest(agent="diagnosis", ...))
    ctx.check.decision      # "ok" | "insufficient_evidence"
    ctx.render()            # the task message the agent receives
"""
from saferesolve.context.builder import ContextBuilder, InsufficientContext
from saferesolve.context.contracts import AgentContext, ContextCheck, ContextItem, ContextRequest, Provenance
from saferesolve.context.guard import ContextLeak, LeakageGuard

__all__ = ["AgentContext", "ContextBuilder", "ContextCheck", "ContextItem", "ContextLeak", "ContextRequest",
           "InsufficientContext", "LeakageGuard", "Provenance"]
