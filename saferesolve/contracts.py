"""Data contracts passed between the parts of SafeResolve.

Plain dataclasses with no live connections or model objects, and no imports from the rest of the package.
Fields may be added with a default; existing fields are never renamed or removed.

    RunRecord                         one archived pipeline run (Detect)
    RootCause, HealthRecord, Incident what Detect concludes about a run
    EvidenceItem, EvidenceBundle      the evidence given to the agents (always untrusted data)
    Diagnosis                         the Diagnosis agent's answer and its confidence
    RepairStep, RepairPlan            the repair plan, built from the fix menu
    PolicyDecision                    the policy gate's decision on a plan
    StepResult, TrialResult           a trial of a plan in a sandbox clone
    IncidentCard                      the card a person reads (built only from recorded facts)
    Episode, Procedure                long-term memory records
"""
from dataclasses import asdict, dataclass, field
from typing import Optional
import hashlib
import json


SCHEMA_VERSION = 1


@dataclass
class FailingNode:
    unique_id: str
    status: str                       # error | fail | runtime error
    message: str = ""                 # first 2,000 characters


@dataclass
class RunRecord:
    """One archived pipeline run, as read from its sealed archive folder."""
    archive: str                      # folder name: <PIPELINE>__<UTC>__PASS|FAIL
    path: str                         # absolute path of the folder
    source: str                       # "pc" (archive_run.py) | "native" (Snowflake ARCHIVE_RUN, copied locally)
    platform: str                     # "local" | "snowflake"
    pipeline: str
    status: str                       # PASS | FAIL
    status_reason: str
    started_at: Optional[str]
    finished_at: Optional[str]
    exit_code: Optional[int]
    counts: dict = field(default_factory=dict)
    failing_nodes: list = field(default_factory=list)      # [FailingNode]
    load_error: Optional[str] = None
    has_run_results: bool = False                         # False = dbt crashed before writing results
    has_manifest: bool = False
    has_vitals: bool = False                              # vitals.json is in the archive
    verified: Optional[bool] = None                       # True = all hashes match; False = changed or missing; None = no hash list
    verify_errors: list = field(default_factory=list)
    files_checked: int = 0

    def to_dict(self):
        return asdict(self)


SCHEMA_VERSION = 1


@dataclass
class RootCause:
    """Where a failed run started. The same archive always gives the same answer."""
    archive: str
    root_type: Optional[str]          # LOADER | PLATFORM | MODEL | TEST | SNAPSHOT | SEED; None for a PASS run
    root_node: Optional[str] = None   # dbt unique_id (MODEL / TEST); None for LOADER / PLATFORM
    test_kind: Optional[str] = None   # accepted_values | not_null | … | singular (tests only)
    error_text: str = ""              # raw error, first 2,000 characters
    signature: str = ""               # "<type>:<kind>|<normalised error>"
    signature_id: str = ""            # first 12 hex characters of SHA-256(signature)
    reason: str = ""                  # the rule that decided
    other_roots: list = field(default_factory=list)   # other independent failing nodes
    symptoms: list = field(default_factory=list)      # failed or skipped nodes downstream of a root

    def to_dict(self):
        return asdict(self)


@dataclass
class HealthRecord:
    """Detect's verdict for one run."""
    archive: str
    health: str                       # HEALTHY | UNHEALTHY | UNKNOWN (not verified or no data)
    symptoms: list = field(default_factory=list)   # e.g. "test failed: …", "vital gmv z=7.2"
    kind: str = ""                    # FAILURE | ANOMALY when UNHEALTHY; "" otherwise
    reason: str = ""                  # one line: why this verdict
    checks: list = field(default_factory=list)     # vital checks as dicts (metric, value, median, z, status)

    def to_dict(self):
        return asdict(self)


@dataclass
class Incident:
    """Opened by Detect for an unhealthy, verified run."""
    incident_id: str                  # INC-<archive hash>, the same for the same archive
    archive: str
    kind: str                         # FAILURE (a node failed) | ANOMALY (vitals only) | NO_RUN
    snapshot: str = ""                # Snowflake database with this incident's data (SR_BENCH_nn / SR_PROD)
    root: Optional[RootCause] = None
    signature_id: str = ""
    symptoms: list = field(default_factory=list)

    def to_dict(self):
        return asdict(self)


SCHEMA_VERSION = 1


@dataclass
class EvidenceItem:
    evidence_id: str                  # e.g. "E3"; cited by diagnoses and cards
    kind: str                         # root | failing_node | log_line | vital | load_error | model_sql | rows | profile | code_change
    source: str                       # where it came from: archive path, Snowflake object, query id
    content: str                      # masked, length-capped text
    content_hash: str = ""            # SHA-256 of content
    untrusted: bool = True            # archive and data content is never an instruction


@dataclass
class EvidenceBundle:
    incident_id: str
    items: list = field(default_factory=list)     # [EvidenceItem]
    size_tokens: int = 0                          # estimated; capped by the evidence budget
    bundle_hash: str = ""
    omitted: list = field(default_factory=list)   # ids of items left out to stay within the budget

    def ids(self) -> set:
        return {i.evidence_id for i in self.items}

    def to_dict(self):
        return asdict(self)


SCHEMA_VERSION = 1

FAULT_CLASSES = ("SOURCE", "DATA", "CODE", "SYSTEM", "UNKNOWN")


@dataclass
class Diagnosis:
    incident_id: str
    fault_class: str                  # one of FAULT_CLASSES
    root_node: Optional[str]          # dbt unique_id or table; None if not located
    cause: str                        # one-sentence cause
    cited_evidence: list = field(default_factory=list)   # evidence ids that support the cause
    mode: str = "RULES"               # RULES | AGENT | ONE_CALL
    rule_id: Optional[str] = None     # playbook rule that matched
    agreement: int = 1                # samples that agree with this answer
    samples: int = 1                  # samples drawn (rules: 1)
    runner_up: Optional[str] = None   # the most frequent other cause, if any
    valid: Optional[bool] = None      # set by the validator
    invalid_reason: str = ""
    invalid_samples: int = 0          # samples discarded (cut off, bad JSON, timeout)
    model: str = ""                   # e.g. "qwen3:8b"; "" for rules
    retrieved: list = field(default_factory=list)   # memory ids the agent looked at (never cited as evidence)

    @property
    def confidence(self) -> float:
        return self.agreement / self.samples if self.samples else 0.0


    def to_dict(self):
        d = asdict(self)
        d["confidence"] = self.confidence
        return d


SCHEMA_VERSION = 1


@dataclass
class PostCheck:
    check: str                        # catalogue check name, e.g. "row_count_equals"
    params: dict = field(default_factory=dict)
    expected: str = ""                # expected result in plain words, shown on the card


@dataclass
class RepairStep:
    action: str                       # fix-menu action name (never SQL)
    params: dict = field(default_factory=dict)
    purpose: str = ""
    post_check: Optional[PostCheck] = None
    bullet: int = 0                   # the English plan bullet this step carries out (0 = none)


@dataclass
class RepairPlan:
    incident_id: str
    attempt: int
    steps: list = field(default_factory=list)      # [RepairStep]
    cited: list = field(default_factory=list)      # evidence and doc ids the plan relies on
    made_by: str = "TEMPLATE"                      # TEMPLATE | LLM | MEMORY | PROCEDURE
    model: str = ""                                # model that planned it; "" for TEMPLATE
    episode_id: str = ""                           # source episode of a reused plan (MEMORY)
    procedure_id: str = ""                         # learned procedure the plan follows (PROCEDURE)
    english: list = field(default_factory=list)    # the plan in plain English, one bullet per action
    sandbox_note: str = ""                         # the agent's reason why part of the plan cannot run in a sandbox
    verification: list = field(default_factory=list)   # the agent's own checks for the fix, shown to people

    @property
    def repair_hash(self) -> str:
        body = json.dumps([asdict(s) for s in self.steps], sort_keys=True, default=str)
        return hashlib.sha256(body.encode()).hexdigest()[:16]

    def to_dict(self):
        d = asdict(self)
        d["repair_hash"] = self.repair_hash
        return d


@dataclass
class PolicyDecision:
    allowed: bool
    reasons: list = field(default_factory=list)    # why it was blocked (empty when allowed)
    repair_hash: str = ""

    def to_dict(self):
        return asdict(self)


SCHEMA_VERSION = 1


@dataclass
class StepResult:
    index: int
    action: str
    rendered: str                     # the exact SQL or dbt command run in the clone
    query_ids: list = field(default_factory=list)   # Snowflake query ids
    rows_affected: Optional[int] = None
    ok: bool = False
    error: str = ""
    check: str = ""                   # post-check name
    expected: str = ""
    observed: str = ""
    check_passed: Optional[bool] = None


@dataclass
class FailureReport:
    """Built by code, never by the model. Passed to the next repair attempt."""
    attempt: int
    failed_at: str                    # "step 2 post-check" | "verify: original failure still present" | ...
    check: str
    expected: str
    observed: str
    category: str = ""                # only plan-related failures go back to the Repair agent


@dataclass
class TrialResult:
    incident_id: str
    attempt: int
    sandbox: str                      # SR_SBX_<incident>_<attempt>
    source_snapshot: str              # SR_BENCH_nn or SR_PROD
    created_at: Optional[str] = None
    dropped_at: Optional[str] = None
    steps: list = field(default_factory=list)       # [StepResult]
    verdict: str = "PENDING"          # VERIFIED | REJECTED | INCONCLUSIVE | PENDING
    checks: dict = field(default_factory=dict)      # verifier observations: before / after, tests, checksums
    failure: Optional[FailureReport] = None
    credits_used: Optional[float] = None

    def to_dict(self):
        return asdict(self)


SCHEMA_VERSION = 1


@dataclass
class IncidentCard:
    incident_id: str
    status: str                       # awaiting_human | escalated
    archive: str
    signature_id: str = ""
    root_node: Optional[str] = None
    reason: str = ""                  # why it was escalated, or what awaits a decision
    diagnosis: Optional[dict] = None
    repair: Optional[dict] = None
    policy: Optional[dict] = None
    trials: list = field(default_factory=list)      # TrialResult dicts, one per attempt
    path: str = ""                                   # where the Markdown card was written
    path_taken: str = ""                             # adapt | escalate
    memory_used: list = field(default_factory=list)  # memory ids shown to the agents

    def to_dict(self):
        return asdict(self)


SCHEMA_VERSION = 1

EPISODE_OUTCOMES = ("verified", "failed", "rejected")
MEMORY_STATUSES = ("active", "revoked", "needs_review")


@dataclass
class Episode:
    """One decided repair, written by the memory writer only after a person's decision."""
    episode_id: str
    incident_id: str
    signature_id: str
    fault_class: str
    incident_kind: str                # FAILURE | ANOMALY
    cause: str
    plan: dict                        # RepairPlan.to_dict()
    repair_hash: str
    outcome: str                      # verified | failed | rejected
    root_type: Optional[str] = None
    root_node: Optional[str] = None
    diagnosis: dict = field(default_factory=dict)
    attempts: int = 1
    sandbox_checks: dict = field(default_factory=dict)
    decision: str = ""                # approved | rejected | "" (no decision)
    approver: str = ""
    decision_reason: str = ""
    status: str = "active"            # active | revoked
    reuse_count: int = 0
    reuse_failures: int = 0

    def to_dict(self):
        return asdict(self)


@dataclass
class Procedure:
    """A verified plan turned into a step skeleton with {slot} placeholders. Kept for old records; the current run
    does not create or use procedures."""
    procedure_id: str
    fault_class: str
    incident_kind: str
    steps: list                       # [{"action", "params", "purpose", "post_check"}] with {slots}
    slots: dict                       # slot name -> diagnosis or incident field
    root_type: Optional[str] = None
    test_kind: Optional[str] = None
    rule_id: Optional[str] = None
    source_episodes: list = field(default_factory=list)
    uses: int = 0
    verified: int = 1
    failures: int = 0
    status: str = "active"            # active | needs_review | revoked

    def skeleton(self) -> list:
        """The action sequence a plan built from this procedure must keep."""
        return [s["action"] for s in self.steps]

    def to_dict(self):
        return asdict(self)
