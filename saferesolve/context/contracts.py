"""Typed context contracts (Pydantic): what an agent's task message is made of and where every piece came from.

    ContextItem       one piece of context: section, text, provenance (artifact, hash, timestamp), trust, citable id
    ContextCheck      completeness / freshness / consistency verdict and the leakage guard's removals
    AgentContext      the assembled context for one agent call: items in order, what was left out and why
    ContextRequest    what the builder needs about the incident (all values already produced by Detect / Diagnose)

Static context (system prompts, catalogue, fix knowledge) is versioned config and is not repeated here; these
contracts carry only the incident-specific, dynamic part.
"""
from typing import Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

Agent = Literal["diagnosis", "repair"]
Decision = Literal["ok", "insufficient_evidence"]


class Provenance(BaseModel):
    model_config = ConfigDict(frozen=True)
    artifact: str                       # archive path, manifest, Snowflake object, config file, memory id
    content_hash: str = ""              # SHA-256 of the text as given to the model
    captured_at: str = ""               # when the source was produced (run time, manifest generated_at), ISO 8601
    provider: str = ""                  # which provider produced the item


class ContextItem(BaseModel):
    item_id: str                        # E3 for evidence (citable); C-<section>-<n> otherwise
    section: str                        # incident | evidence | code_facts | dbt_model | contract | lineage | ...
    title: str
    text: str
    provenance: Provenance
    untrusted: bool = True              # archive / data / model-written text: data, never instructions
    citable: bool = False               # only evidence items may be cited by a diagnosis
    relevance: float = 1.0              # 0..1, used to order items inside a section
    tokens: int = 0

    def render(self) -> str:
        trust = "untrusted" if self.untrusted else "verified"
        if self.citable:
            return f"[{self.item_id} · {self.title} · {trust} · {self.provenance.artifact}]\n{self.text}"
        # Reference items get no citable-looking id, so the model does not cite them as evidence.
        return f"[reference, do not cite · {self.title} · {trust} · {self.provenance.artifact}]\n{self.text}"


class ContextCheck(BaseModel):
    decision: Decision = "ok"
    missing: list[str] = Field(default_factory=list)          # required sections with no item
    stale: list[str] = Field(default_factory=list)            # item ids older than max_age_days
    inconsistent: list[str] = Field(default_factory=list)     # facts that contradict each other
    removed_by_guard: list[str] = Field(default_factory=list) # item ids dropped by the leakage guard (and why)

    @property
    def reason(self) -> str:
        return ("insufficient evidence: missing " + ", ".join(self.missing)) if self.missing else ""


class AgentContext(BaseModel):
    agent: Agent
    incident_id: str
    items: list[ContextItem] = Field(default_factory=list)
    omitted: list[str] = Field(default_factory=list)           # "item_id: reason" (budget, duplicate, irrelevant)
    budget_tokens: int = 0
    used_tokens: int = 0
    check: ContextCheck = Field(default_factory=ContextCheck)

    def section(self, name: str) -> list[ContextItem]:
        return [i for i in self.items if i.section == name]

    def render(self) -> str:
        """The task message: sections in priority order, each item with its id, trust and source."""
        out, last = [], None
        for i in self.items:
            if i.section != last:
                out.append(f"## {i.section.replace('_', ' ')}")
                last = i.section
            out.append(i.render())
        if self.omitted:
            out.append("Left out (budget or duplicates): " + "; ".join(self.omitted[:12]))
        return "\n".join(out)

    def manifest(self) -> dict:
        """What was given, for the run log and the card: ids, sections, sources, hashes, tokens."""
        return {"agent": self.agent, "budget": self.budget_tokens, "used": self.used_tokens,
                "items": [{"id": i.item_id, "section": i.section, "source": i.provenance.artifact,
                           "hash": i.provenance.content_hash[:12], "tokens": i.tokens} for i in self.items],
                "omitted": self.omitted, "check": self.check.model_dump()}


class ContextRequest(BaseModel):
    model_config = ConfigDict(arbitrary_types_allowed=True)
    agent: Agent
    incident: dict[str, Any]                                   # services' incident dict (root, test kind, ...)
    bundle: Any = None                                         # EvidenceBundle from Detect
    node_index: dict[str, Any] = Field(default_factory=dict)   # detect.service.node_index
    model_code: dict[str, Any] = Field(default_factory=dict)   # detect.service.model_code
    manifest_meta: dict[str, Any] = Field(default_factory=dict)
    run_time: str = ""                                         # when the incident's run finished (freshness anchor)
    diagnosis: Optional[dict[str, Any]] = None                 # repair only: the validated diagnosis
    menu: str = ""                                             # repair only: list_actions output (policy-gate menu)
    failure: Optional[dict[str, Any]] = None                   # repair only: code-built failure report
