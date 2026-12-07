"""Detect's public API: inspect runs and return one Inspection per run. Other modules import Detect from here.

    DetectionPhase(source).execute(DetectionRequest(...)) -> DetectionResult

Each run is read and verified, and its root is found. with_health adds the vital checks, the health verdict and,
for an unhealthy run, the incident and its evidence bundle.

Orchestration only: no SQL, credentials, thresholds or model calls. One bad run never stops the others; its error
is kept on its Inspection and becomes the exit code. An unverified run stops after reading: no root, incident or
evidence is built from it.
"""
import logging
import time
from dataclasses import dataclass, field
from typing import Iterator, Optional, Sequence
from saferesolve.contracts import EvidenceBundle
from saferesolve.contracts import HealthRecord, Incident, RootCause
from saferesolve.contracts import RunRecord
from saferesolve.errors import ExitCode, RunNotFound, SafeResolveError
from saferesolve.detect.evidence import build_bundle
from saferesolve.detect.health import make_incident
from saferesolve.detect.vitals import VitalsSettings, assess_vitals
from saferesolve.detect.root import decide_root
from saferesolve.detect.health import decide_health
from saferesolve.detect.archive import RunSource
from typing import Optional, Sequence
from saferesolve.errors import ExitCode
from saferesolve.detect.health import incident_id
from saferesolve.detect.vitals import VitalsSettings


log = logging.getLogger(__name__)


@dataclass
class Inspection:
    archive: str
    record: Optional[RunRecord] = None
    root: Optional[RootCause] = None
    health: Optional[HealthRecord] = None
    incident: Optional[Incident] = None
    evidence: Optional[EvidenceBundle] = None
    error: Optional[str] = None
    exit_code: ExitCode = ExitCode.OK
    timings_ms: dict = field(default_factory=dict)
    # The SQL of every model in the run (unique_id -> {path, raw_code}), filled only when an incident is opened.
    # A CODE fault exists only here, in the archived manifest.
    model_code: dict = field(default_factory=dict)
    macro_code: dict = field(default_factory=dict)          # project macros: unique_id -> {name, path, sql, users}
    # What each node is, its table and its parents (for the agents' schema tools).
    node_index: dict = field(default_factory=dict)
    manifest_meta: dict = field(default_factory=dict)        # generated_at, dbt_version (context provenance)
    vital_nodes: list = field(default_factory=list)          # [(flagged vital, model/source it is read from)]
    batch_date: str = ""                                     # the run's batch day (vitals.json), for the data profile

    def to_dict(self) -> dict:
        return {"archive": self.archive, "exit_code": int(self.exit_code), "error": self.error,
                "record": self.record.to_dict() if self.record else None,
                "root": self.root.to_dict() if self.root else None,
                "health": self.health.to_dict() if self.health else None,
                "incident": self.incident.to_dict() if self.incident else None,
                "evidence": self.evidence.to_dict() if self.evidence else None, "timings_ms": self.timings_ms}


def model_code(manifest: Optional[dict]) -> dict:
    """unique_id -> {path, raw_code} of every model in an archived manifest. Paths use '/' whatever system built the
    run (a manifest written on Windows uses backslashes, which are not path separators on the Linux sandbox)."""
    nodes = (manifest or {}).get("nodes") or {}
    return {uid: {"path": n.get("original_file_path").replace("\\", "/"),
                  "raw_code": n.get("raw_code") or n.get("raw_sql") or "",
                  "compiled_code": n.get("compiled_code") or n.get("compiled_sql") or ""}
            for uid, n in nodes.items() if n.get("resource_type") == "model" and n.get("original_file_path")}


def macro_code(manifest: Optional[dict]) -> dict:
    """unique_id -> {name, path, sql, users} of every macro of this project (not dbt's or a package's) in an archived
    manifest. users: the models that call it, directly or through another project macro."""
    m = manifest or {}
    nodes = m.get("nodes") or {}
    project = (m.get("metadata") or {}).get("project_name") or next(
        (n.get("package_name") for n in nodes.values() if n.get("resource_type") == "model"), "")
    macros = {uid: mc for uid, mc in (m.get("macros") or {}).items()
              if mc.get("package_name") == project and mc.get("original_file_path")}
    calls = {uid: [d for d in ((mc.get("depends_on") or {}).get("macros") or []) if d in macros]
             for uid, mc in macros.items()}

    def reach(start):                                  # the project macros a model or macro uses, transitively
        seen, todo = set(), list(start)
        while todo:
            u = todo.pop()
            if u in macros and u not in seen:
                seen.add(u)
                todo += calls.get(u, [])
        return seen
    users = {uid: [] for uid in macros}
    for uid, n in nodes.items():
        if n.get("resource_type") == "model":
            for mu in reach([d for d in ((n.get("depends_on") or {}).get("macros") or [])]):
                users[mu].append(uid)
    return {uid: {"name": mc.get("name") or uid.split(".")[-1], "path": mc["original_file_path"].replace("\\", "/"),
                  "sql": mc.get("macro_sql") or "", "users": sorted(users[uid])}
            for uid, mc in macros.items()}


def node_index(manifest: Optional[dict]) -> dict:
    """Compact map of the archived manifest for the Repair agent's describe_node / describe_table tools:
    unique_id -> {kind, name, schema, table, file, parents, column (tests), attached (tests), test (tests)}."""
    out = {}
    m = manifest or {}
    for uid, n in {**(m.get("nodes") or {}), **(m.get("sources") or {})}.items():
        kind = n.get("resource_type") or uid.split(".")[0]
        if kind not in ("model", "test", "source", "seed", "snapshot"):
            continue
        meta = n.get("test_metadata") or {}
        out[uid] = {"kind": kind, "name": n.get("name") or uid.split(".")[-1], "schema": n.get("schema") or "",
                    "table": n.get("identifier") or n.get("alias") or n.get("name") or "",
                    "file": (n.get("original_file_path") or "").replace("\\", "/"),
                    "parents": [p for p in ((n.get("depends_on") or {}).get("nodes") or [])],
                    "column": n.get("column_name") or (meta.get("kwargs") or {}).get("column_name") or "",
                    "attached": n.get("attached_node") or "", "test": meta.get("name") or "",
                    "materialized": (n.get("config") or {}).get("materialized") or "",
                    # For the context builder: descriptions and tests from the run's own manifest, never invented.
                    "description": (n.get("description") or "")[:400],
                    "columns": {c: (v or {}).get("description", "")[:200] for c, v in (n.get("columns") or {}).items()},
                    "unique_key": (n.get("config") or {}).get("unique_key") or "",
                    "incremental_strategy": (n.get("config") or {}).get("incremental_strategy") or "",
                    "test_kwargs": {k: str(v)[:120] for k, v in (meta.get("kwargs") or {}).items()
                                    if k not in ("model", "column_name")}}
    return out


def manifest_meta(manifest: Optional[dict]) -> dict:
    """Provenance of the archived manifest: when and by which dbt it was generated."""
    md = (manifest or {}).get("metadata") or {}
    return {"generated_at": md.get("generated_at") or "", "dbt_version": md.get("dbt_version") or "",
            "invocation_id": md.get("invocation_id") or ""}


def inspect_run(source: RunSource, name: str, with_root: bool = False, with_health: bool = False,
                vitals: Optional[VitalsSettings] = None, evidence_tokens: int = 12000) -> Inspection:
    t0 = time.perf_counter()
    ins = Inspection(archive=name)
    try:
        with source.open_run(name) as run:
            rec = ins.record = run.record
            ins.timings_ms["read_verify"] = round((time.perf_counter() - t0) * 1000)
            if rec.verified is not True:                 # stop here: an untrusted archive is never analysed
                ins.exit_code = ExitCode.NOT_VERIFIED
                ins.error = "archive not verified: " + "; ".join(rec.verify_errors[:3])
                log.warning("unverified run %s stopped after D1: %s", name, rec.verify_errors[:3])
            elif with_root or with_health:
                t1 = time.perf_counter()
                a = run.artifacts
                ins.root = (decide_root(rec, a.run_results(), a.manifest(), a.logs()) if rec.status == "FAIL"
                            else decide_root(rec))
                ins.timings_ms["root"] = round((time.perf_counter() - t1) * 1000)
                if with_health:
                    t2 = time.perf_counter()
                    checks = assess_vitals(source, rec, a.vitals(), vitals or VitalsSettings.load())
                    ins.health = decide_health(rec, ins.root, checks)
                    ins.incident = make_incident(rec, ins.root, ins.health)
                    if ins.incident:
                        from saferesolve.detect.vitals import vital_sources
                        manifest = a.manifest()
                        ins.model_code = model_code(manifest)
                        ins.macro_code = macro_code(manifest)
                        ins.node_index = node_index(manifest)
                        settings = vitals or VitalsSettings.load()
                        flagged = [c.get("metric") for c in ins.health.checks if c.get("status") == "ANOMALY"]
                        ins.vital_nodes = vital_sources(ins.node_index, flagged, settings.computed_by)
                        ins.batch_date = str(((a.vitals() or {}).get("batch_date")) or "")
                        ins.evidence = build_bundle(ins.incident, rec, ins.health, a, evidence_tokens,
                                                    ins.vital_nodes)
                        ins.manifest_meta = manifest_meta(manifest)
                    ins.timings_ms["health"] = round((time.perf_counter() - t2) * 1000)
    except RunNotFound as e:
        ins.error, ins.exit_code = str(e), ExitCode.NOT_FOUND
    except SafeResolveError as e:
        ins.error, ins.exit_code = str(e), e.exit_code
    log.info("inspected %s source=%s exit=%s root=%s ms=%s", name, source.name, int(ins.exit_code),
             ins.root.root_type if ins.root else "-", ins.timings_ms)
    return ins


def inspect_runs(source: RunSource, names: Optional[Sequence[str]] = None, limit: Optional[int] = 20,
                 with_root: bool = False, with_health: bool = False, vitals: Optional[VitalsSettings] = None,
                 evidence_tokens: int = 12000) -> Iterator[Inspection]:
    """One Inspection per run: the given names, or the newest `limit` runs of the source."""
    if not names:
        names = [r.archive for r in source.list_runs(limit)]
        if not names:
            log.warning("source %s holds no runs", source.name)
    for n in names:
        yield inspect_run(source, n, with_root, with_health, vitals, evidence_tokens)


def worst_exit(inspections: Sequence[Inspection]) -> ExitCode:
    """Most serious exit code (SOURCE_ERROR > CONFIG > NOT_FOUND > NOT_VERIFIED > OK)."""
    return max((i.exit_code for i in inspections), default=ExitCode.OK)


__all__ = ["DetectionRequest", "DetectionResult", "DetectionPhase", "Inspection", "VitalsSettings", "incident_id",
           "worst_exit"]


@dataclass(frozen=True)
class DetectionRequest:
    names: Optional[Sequence[str]] = None      # specific runs; None = newest `limit` runs of the source
    limit: Optional[int] = 20
    with_root: bool = True
    with_health: bool = False
    vitals: Optional[VitalsSettings] = None         # None = config/vitals.yml
    evidence_tokens: int = 12000                    # from harness.yml budgets.evidence_tokens


@dataclass
class DetectionResult:
    inspections: list = field(default_factory=list)
    exit_code: ExitCode = ExitCode.OK

    def to_dict(self) -> dict:
        return {"exit_code": int(self.exit_code), "inspections": [i.to_dict() for i in self.inspections]}


class DetectionPhase:
    def __init__(self, source: RunSource):
        self.source = source

    def iter(self, request: DetectionRequest):
        """Stream one Inspection per run (for the CLI)."""
        return inspect_runs(self.source, request.names, request.limit, request.with_root, request.with_health,
                            request.vitals, request.evidence_tokens)

    def execute(self, request: DetectionRequest) -> DetectionResult:
        found = list(self.iter(request))
        return DetectionResult(found, worst_exit(found))
