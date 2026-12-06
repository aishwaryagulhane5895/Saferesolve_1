"""The evidence bundle the agents receive.

Candidate items, most important first (ids are assigned in this order, so an id never changes meaning):

    run         run facts: archive, pipeline, status, counts, times
    root        root node, type, test kind, error text (≤ 2,000 chars), signature, the rule that decided
    load_error  loader error, if the load failed
    vital       anomalous / deviating vitals with median and z (first for an ANOMALY incident)
    rows        failing rows of the root test (≤ 20 rows; customer / seller / order ids hashed)
    model_sql   compiled SQL of the root node and, for a test, of every model it reads (≤ 4 models; each ≤ 4,000
                chars). A singular test may compare several models and the faulty one need not be the first.
    lineage     parents and children of the root node
    failing_node  other roots and downstream symptoms
    log_line    error lines from the dbt log (≤ 30 lines)

Items are added whole while the estimated size fits the token budget; an item that does not fit is skipped and
listed in `omitted` (never cut mid-item). Every item is untrusted text with its own SHA-256; the bundle hash
covers the item hashes in order. The token budget comes from harness.yml.
"""
import csv
import io
import math
import re
from typing import Optional
from saferesolve.store import sha256_text
from saferesolve.contracts import EvidenceBundle, EvidenceItem
from saferesolve.contracts import HealthRecord, Incident
from saferesolve.contracts import RunRecord
from saferesolve.detect.scrub import scrub


ROW_CAP, SQL_CAP, LOG_CAP, ERR_CAP = 20, 4000, 30, 2000
_MASK_COL = re.compile(r"(customer|seller|order)_?(unique_)?id|zip", re.I)
_ERR_LINE = re.compile(r"error|fail|exception|database error|compilation", re.I)


def estimate_tokens(text: str) -> int:
    """Characters ÷ 3: a safe estimate for code-heavy text."""
    return math.ceil(len(text) / 3)


def _mask(value: str) -> str:
    return "h:" + sha256_text(value)[:10] if value else value


def mask_csv(text: str, cap: int = ROW_CAP) -> str:
    rows = list(csv.reader(io.StringIO(text or "")))
    if not rows:
        return ""
    head, body = rows[0], rows[1:cap + 1]
    masked_cols = {i for i, h in enumerate(head) if _MASK_COL.search(h)}
    out = io.StringIO()
    w = csv.writer(out, lineterminator="\n")
    w.writerow(head)
    for r in body:
        w.writerow([_mask(v) if i in masked_cols else v for i, v in enumerate(r)])
    more = len(rows) - 1 - len(body)
    return out.getvalue() + (f"... {more} more rows not shown\n" if more > 0 else "")


def _node_sql(manifest: Optional[dict], uid: Optional[str]) -> str:
    node = ((manifest or {}).get("nodes") or {}).get(uid or "") or {}
    sql = node.get("compiled_code") or node.get("raw_code") or ""
    return sql[:SQL_CAP] + ("\n-- [truncated]" if len(sql) > SQL_CAP else "")


MAX_TESTED_MODELS = 4                  # a singular test may read several models; each one's SQL is evidence


def _tested_models(manifest: Optional[dict], uid: Optional[str]) -> list:
    """Every model a test reads (depends_on order), at most MAX_TESTED_MODELS. A generic test reads one model; a
    singular test may compare several (e.g. a mart against a fact), and the faulty side need not be the first."""
    node = ((manifest or {}).get("nodes") or {}).get(uid or "") or {}
    deps = [d for d in (node.get("depends_on") or {}).get("nodes", []) if d.startswith("model.")]
    return list(dict.fromkeys(deps))[:MAX_TESTED_MODELS]


def _test_name(uid: Optional[str]) -> str:
    parts = (uid or "").split(".")
    return parts[2] if len(parts) >= 3 else ""


def _candidates(incident, record, health, artifacts, vital_nodes=()):
    root = incident.root
    manifest = artifacts.manifest() if artifacts else None
    items = []                                                      # (kind, source, content)
    items.append(("run", f"{record.path}/archive.json",
                  f"archive={record.archive}\npipeline={record.pipeline}\nplatform={record.platform}\n"
                  f"status={record.status} ({record.status_reason})\nstarted={record.started_at} "
                  f"finished={record.finished_at}\ncounts={record.counts}"))
    if root and root.root_type:
        items.append(("root", f"{record.path}/target/run_results.json",
                      f"root_type={root.root_type}\nroot_node={root.root_node}\ntest_kind={root.test_kind}\n"
                      f"signature={root.signature} [{root.signature_id}]\ndecided_by={root.reason}\n"
                      f"error:\n{(root.error_text or '')[:ERR_CAP]}"))
    if record.load_error:
        items.append(("load_error", f"{record.path}/logs/load_error.txt", record.load_error[:ERR_CAP]))
    vitals = [c for c in health.checks if c.get("status") in ("ANOMALY", "DEVIATION")]
    vital_item = ("vital", f"{record.path}/vitals.json",
                  "\n".join(f"{c['metric']}={c['value']} median={c['median']} z={c['z']} {c['status']} "
                            f"(stable={c['stable']}, n={c['n']})" for c in vitals)) if vitals else None
    if vital_item and incident.kind == "ANOMALY":
        items.append(vital_item)
        # A silent error has no root node, so the SQL of the model behind each flagged vital (and its lineage) is
        # added as citable evidence.
        nodes = (manifest or {}).get("nodes") or {}
        for uid in dict.fromkeys(u for _, u in vital_nodes or () if u.startswith("model.")):
            sql = _node_sql(manifest, uid)
            if sql:
                items.append(("model_sql", f"manifest:{uid}", sql))
            parents = ((nodes.get(uid) or {}).get("depends_on") or {}).get("nodes", [])
            if parents:
                items.append(("lineage", f"manifest:{uid}", "parents: " + ", ".join(parents)))
    if root and root.root_type == "TEST" and artifacts:
        csv_text = (artifacts.audit_rows() or {}).get(_test_name(root.root_node))
        if csv_text:
            items.append(("rows", f"{record.path}/audit_rows/{_test_name(root.root_node)}.csv", mask_csv(csv_text)))
    if root and root.root_node:
        sql = _node_sql(manifest, root.root_node)
        if sql:
            items.append(("model_sql", f"manifest:{root.root_node}", sql))
        for model in (_tested_models(manifest, root.root_node) if root.root_type == "TEST" else []):
            if _node_sql(manifest, model):
                items.append(("model_sql", f"manifest:{model}", _node_sql(manifest, model)))
        nodes = (manifest or {}).get("nodes") or {}
        parents = ((nodes.get(root.root_node) or {}).get("depends_on") or {}).get("nodes", [])
        children = ((manifest or {}).get("child_map") or {}).get(root.root_node, [])
        if parents or children:
            items.append(("lineage", f"manifest:{root.root_node}",
                          "parents: " + ", ".join(parents) + "\nchildren: " + ", ".join(children)))
    if vital_item and incident.kind != "ANOMALY":
        items.append(vital_item)
    if root and (root.other_roots or root.symptoms):
        items.append(("failing_node", f"{record.path}/target/run_results.json",
                      "other roots: " + ", ".join(map(str, root.other_roots)) +
                      "\nsymptoms: " + ", ".join(map(str, root.symptoms[:40]))))
    if artifacts:
        lines = [ln.strip() for t in artifacts.logs() for ln in t.splitlines() if _ERR_LINE.search(ln)]
        if lines:
            items.append(("log_line", f"{record.path}/logs/dbt.log", "\n".join(lines[:LOG_CAP])))
    return items


def build_bundle(incident: Incident, record: RunRecord, health: HealthRecord, artifacts,
                 budget_tokens: int, vital_nodes=()) -> EvidenceBundle:
    bundle = EvidenceBundle(incident_id=incident.incident_id)
    used = 0
    for i, (kind, source, content) in enumerate(_candidates(incident, record, health, artifacts, vital_nodes),
                                                start=1):
        eid = f"E{i}"
        content = scrub(content)                     # no local paths or fault ids (they would reveal the answer)
        cost = estimate_tokens(content)
        if used + cost > budget_tokens:
            bundle.omitted.append(eid)
            continue
        used += cost
        bundle.items.append(EvidenceItem(eid, kind, scrub(source), content, sha256_text(content)))
    bundle.size_tokens = used
    bundle.bundle_hash = sha256_text("|".join(it.content_hash for it in bundle.items))
    return bundle


def extend_bundle(bundle: EvidenceBundle, candidates: list, budget_tokens: int) -> EvidenceBundle:
    """Append (kind, source, content) items computed after Detect (data profile, code change) as citable evidence.
    Ids continue after the last one, the same scrub, budget and hashes apply, and the bundle hash is recomputed."""
    used, n = bundle.size_tokens, len(bundle.items) + len(bundle.omitted)
    for kind, source, content in candidates:
        n += 1
        eid, content = f"E{n}", scrub(content)
        cost = estimate_tokens(content)
        if used + cost > budget_tokens:
            bundle.omitted.append(eid)
            continue
        used += cost
        bundle.items.append(EvidenceItem(eid, kind, scrub(source), content, sha256_text(content)))
    bundle.size_tokens = used
    bundle.bundle_hash = sha256_text("|".join(it.content_hash for it in bundle.items))
    return bundle
