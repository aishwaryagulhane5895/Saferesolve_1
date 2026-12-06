"""Detect: the health verdict of a run, and the incident for an unhealthy one.

Health verdict (pure):

    not verified                                   → UNKNOWN   (untrusted archive; never diagnosed)
    FAIL                                           → UNHEALTHY, kind FAILURE (a failure stays a failure, vitals or not)
    PASS + an ANOMALY on a stable vital            → UNHEALTHY, kind ANOMALY (silent data fault)
    PASS + no vitals, or no stable vital checkable → UNKNOWN   (nothing proves it healthy; never guess)
    PASS + stable vitals checked, none anomalous   → HEALTHY   (DEVIATIONs on unstable vitals are noted)

Incident: one per UNHEALTHY, verified run. The id is the same for the same archive (INC-<12 hex of
SHA-256(archive)>), so running Detect again never duplicates an incident and the checkpoint is found again.

Snapshot (where the incident's data lives in Snowflake): SFBENCH_<nn> → SR_BENCH_<nn>; any other Snowflake run →
SR_PROD; a local run → "".
"""
from typing import Optional, Sequence
from saferesolve.contracts import HealthRecord, RootCause
from saferesolve.contracts import RunRecord
from saferesolve.detect.vitals import ANOMALY, DEVIATION, OK
from saferesolve.detect.scrub import scrub
import re
from typing import Optional
from saferesolve.store import sha256_text
from saferesolve.contracts import HealthRecord, Incident, RootCause


HEALTHY, UNHEALTHY, UNKNOWN = "HEALTHY", "UNHEALTHY", "UNKNOWN"
FAILURE, ANOMALY_KIND = "FAILURE", "ANOMALY"


def decide_health(rec: RunRecord, root: Optional[RootCause], checks: Sequence) -> HealthRecord:
    as_dicts = [c.to_dict() for c in checks]
    noted = [c.text() for c in checks if c.status in (ANOMALY, DEVIATION)]
    if rec.verified is not True:
        return HealthRecord(rec.archive, UNKNOWN, list(rec.verify_errors[:5]), "", "archive not verified", as_dicts)
    if rec.status == "FAIL":
        symptoms = []
        if root is not None and root.root_type:
            symptoms.append(f"root {root.root_type} {root.root_node or ''}: {root.reason}".strip())
        symptoms += [f"{n.status}: {n.unique_id}" for n in rec.failing_nodes[:10]]
        if rec.load_error:
            symptoms.append("load error: " + scrub(rec.load_error.splitlines()[0])[:200])
        return HealthRecord(rec.archive, UNHEALTHY, symptoms + noted, FAILURE, "run failed", as_dicts)
    bad = [c for c in checks if c.status == ANOMALY]
    if bad:
        names = ", ".join(c.metric for c in bad)
        return HealthRecord(rec.archive, UNHEALTHY, noted, ANOMALY_KIND, f"anomalous stable vitals: {names}", as_dicts)
    if not rec.has_vitals:
        return HealthRecord(rec.archive, UNKNOWN, noted, "", "no vitals captured: silent faults cannot be ruled out",
                            as_dicts)
    if not any(c.stable and c.status == OK for c in checks):
        return HealthRecord(rec.archive, UNKNOWN, noted, "", "no stable vital could be checked "
                            "(insufficient history or missing values)", as_dicts)
    return HealthRecord(rec.archive, HEALTHY, noted, "", "passed; stable vitals within baseline", as_dicts)


_BENCH = re.compile(r"^SFBENCH_(\d{2})$")


def incident_id(archive: str) -> str:
    return "INC-" + sha256_text(archive)[:12]


def snapshot_for(record: RunRecord, bench_prefix: str = "SR_BENCH_") -> str:
    m = _BENCH.match(record.pipeline)
    if m:
        return f"{bench_prefix}{m.group(1)}"
    return "SR_PROD" if record.platform == "snowflake" else ""


def make_incident(record: RunRecord, root: Optional[RootCause], health: HealthRecord) -> Optional[Incident]:
    if health.health != UNHEALTHY or record.verified is not True:
        return None
    return Incident(incident_id=incident_id(record.archive), archive=record.archive, kind=health.kind,
                    snapshot=snapshot_for(record), root=root,
                    signature_id=(root.signature_id if root else "") or "", symptoms=list(health.symptoms))
