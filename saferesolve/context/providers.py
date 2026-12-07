"""Context providers: each turns one existing source into ContextItems. Independently replaceable (each is a small
class with `name`, `agents`, `section` and `provide(request)`); the builder only knows that interface.

Every provider reuses what the run already produced; none reads anything outside the run archive, the reviewed
config, or (live only) the incident snapshot through the read identity:

    IncidentProvider   incident kind, root, test kind, symptoms                       (Detect)
    EvidenceProvider   the evidence bundle items, citable as E1..En                    (Detect, scrubbed, masked)
    CodeFactProvider   which models' SQL differs from the reviewed project             (sandbox/dbt.py changed_models)
    DbtModelProvider   the issue model: incident SQL, compiled SQL, dbt config, tests   (archived manifest)
    ContractProvider   model description, grain / business key, column meanings,
                       tests as invariants, and owner-confirmed rules if any          (manifest + config/business_contracts.yml)
    LineageProvider    upstream and downstream nodes with materialization            (archived manifest)
    SchemaProvider     live columns, row count and failing rows of the issue table    (agent/schema.py describe_table)
    MemoryProvider     approved past incidents and fixes                               (memory store)
    DiagnosisProvider  the validated diagnosis (repair)                               (Diagnose + validator)
    MenuProvider       the enabled fix menu for the class (repair)                    (tools.list_actions, policy catalogue)
    FailureProvider    the failure report of the previous attempt (repair)            (built by code)
"""
import json
from typing import Callable, Optional

from saferesolve.context.contracts import ContextItem, ContextRequest, Provenance
from saferesolve.store import sha256_text


def item(provider, n: int, title: str, text: str, artifact: str, captured_at: str = "", *, item_id: str = "",
         untrusted: bool = True, citable: bool = False, relevance: float = 1.0) -> ContextItem:
    text = text.strip()
    return ContextItem(item_id=item_id or f"C-{provider.section}-{n}", section=provider.section, title=title,
                       text=text, untrusted=untrusted, citable=citable, relevance=relevance,
                       provenance=Provenance(artifact=artifact, content_hash=sha256_text(text),
                                             captured_at=captured_at, provider=provider.name))


def vital_nodes(req: ContextRequest, computed_by: Optional[dict] = None) -> list:
    """[(vital, unique_id)] for the flagged vitals of an ANOMALY: the model or source each vital is read from
    (config/vitals.yml computed_by; rows_loaded.<table> -> raw.<table>), matched by schema and table in the manifest."""
    from saferesolve.detect.vitals import VitalsSettings, vital_sources
    if computed_by is None:
        try:
            computed_by = dict(VitalsSettings.load().computed_by)
        except Exception:
            computed_by = {}
    return vital_sources(req.node_index, req.incident.get("flagged_vitals") or [], computed_by)


def changed_issue_model(req: ContextRequest) -> Optional[str]:
    """The one changed model upstream of a failing test that reads several models, else None. Narrow on purpose:
    with zero or several changed models upstream, the default choice is kept."""
    idx, root = req.node_index or {}, req.incident.get("root_node") or ""
    up = req.incident.get("code_changes_upstream") or []
    node = idx.get(root) or {}
    if node.get("kind") != "test" or len(up) != 1:
        return None
    models = [p for p in node.get("parents") or [] if p.split(".")[0] in ("model", "source")]
    return up[0] if len(models) > 1 and up[0] in idx else None


def issue_model(req: ContextRequest) -> tuple:
    """(model or source unique_id, tested column): the diagnosed or detected root model, the model a failing test
    checks, or, for a silent error with no root node, the model that computes the first flagged vital. For a test
    that reads several models, the one changed model upstream of it when there is exactly one (changed_issue_model);
    otherwise the test's first model parent."""
    from saferesolve.agent.schema import model_of
    root = (req.diagnosis or {}).get("root_node") or req.incident.get("root_node") or ""
    if not req.node_index:
        return None, ""
    if not (req.diagnosis or {}).get("root_node"):
        changed = changed_issue_model(req)
        if changed:
            return changed, ""
    if root:
        uid, col = model_of(req.node_index, root)
        if uid and uid.startswith(("model.", "source.")):
            return uid, col
    found = vital_nodes(req)
    return (found[0][1], "") if found else (None, "")


def _manifest_artifact(req) -> str:
    return f"manifest.json ({req.manifest_meta.get('generated_at') or 'time unknown'})"


class IncidentProvider:
    name, section, agents = "incident", "incident", ("diagnosis",)

    def provide(self, req):
        i = req.incident
        text = (f"Incident {i.get('incident_id')} · kind {i.get('incident_kind') or '-'}\n"
                f"Root: {i.get('root_type') or '-'} {i.get('test_kind') or ''} on {i.get('root_node') or '-'} · "
                f"signature {i.get('signature_id') or '-'}")
        if i.get("symptoms"):
            text += "\nSymptoms: " + "; ".join(map(str, i["symptoms"][:8]))
        if i.get("flagged_vitals"):
            text += "\nVitals outside the baseline: " + ", ".join(map(str, i["flagged_vitals"]))
        changed = changed_issue_model(req)
        if changed:
            text += (f"\nModel described below: {changed}, the only changed model upstream of the failing test "
                     "(the test reads several models; otherwise its first model would be described)")
        return [item(self, 1, "incident (Detect)", text, "detect", req.run_time, untrusted=False)]


class EvidenceProvider:
    """The Detect evidence bundle as citable items (E ids keep their meaning)."""
    name, section, agents = "evidence", "evidence", ("diagnosis",)
    ORDER = {"root": 1.0, "load_error": 1.0, "code_change": 0.97, "data_origin": 0.96, "vital": 0.95, "profile": 0.92, "rows": 0.9, "model_sql": 0.85,
             "failing_node": 0.6,
             "lineage": 0.5, "log_line": 0.45, "run": 0.4}

    def provide(self, req):
        b = req.bundle
        return [item(self, 0, f"evidence {e.kind}", e.content, e.source, req.run_time, item_id=e.evidence_id,
                     citable=True, relevance=self.ORDER.get(e.kind, 0.3)) for e in (b.items if b else [])]


class CodeFactProvider:
    name, section, agents = "code_facts", "code_facts", ("diagnosis", "repair")

    def provide(self, req):
        ch = req.incident.get("code_changes")
        if ch is None:
            return []
        text = ("Every model's SQL in this run equals the reviewed project: no model's code was changed."
                if not ch else "SQL differs from the reviewed project in: " + ", ".join(ch[:8]))
        return [item(self, 1, "model code vs reviewed project (checked by code)", text,
                     "manifest raw_code vs host/olist_dbt", req.manifest_meta.get("generated_at", ""),
                     untrusted=False)]


class DbtModelProvider:
    """The issue model as the run had it: original SQL (Jinja), compiled SQL when available, config, tests."""
    name, section, agents = "dbt_model", "dbt_model", ("diagnosis", "repair")

    def __init__(self, compiled_for: tuple = ("repair",)):
        self.compiled_for = compiled_for          # diagnosis already gets compiled SQL as evidence (model_sql)

    def provide(self, req):
        uid, _ = issue_model(req)
        if not uid:
            return []
        n, code = req.node_index.get(uid) or {}, req.model_code.get(uid) or {}
        art, at = _manifest_artifact(req), req.manifest_meta.get("generated_at", "")
        cfg = {k: n.get(k) for k in ("materialized", "unique_key", "incremental_strategy") if n.get(k)}
        out = [item(self, 1, f"config of {n.get('name', uid)}",
                    f"{uid} · file {n.get('file') or code.get('path', '-')} · schema {n.get('schema', '-')} · "
                    f"table {n.get('table', '-')} · config {json.dumps(cfg)}", art, at, untrusted=False, relevance=1.0)]
        # When Detect already included the SQL as citable evidence (model_sql), it is not repeated here.
        in_evidence = req.agent == "diagnosis" and req.bundle is not None and any(
            e.kind == "model_sql" and e.source.endswith(uid) for e in req.bundle.items)
        if code.get("raw_code") and not in_evidence:
            out.append(item(self, 2, f"SQL of {n.get('name', uid)} in this run (Jinja)", code["raw_code"], art, at,
                            relevance=0.95))
        if req.agent in self.compiled_for and code.get("compiled_code"):
            out.append(item(self, 3, f"compiled SQL of {n.get('name', uid)}", code["compiled_code"], art, at,
                            relevance=0.6))
        return out


class ContractProvider:
    """Business contract of the issue model from the project's own documentation and tests (archived manifest),
    plus owner-confirmed rules from config/business_contracts.yml. Nothing is inferred or invented here."""
    name, section, agents = "contract", "contract", ("diagnosis", "repair")

    def __init__(self, owner_rules: Optional[dict] = None):
        self.owner = (owner_rules or {}).get("models") or {}

    def provide(self, req):
        uid, col = issue_model(req)
        if not uid:
            return []
        idx = req.node_index
        n = idx.get(uid) or {}
        tests = sorted({f"{t['test']}({t.get('column') or ''}{', ' + json.dumps(t['test_kwargs']) if t.get('test_kwargs') else ''})"
                        for t in idx.values() if t.get("kind") == "test" and t.get("attached") == uid and t.get("test")})
        keys = sorted({t.get("column") for t in idx.values() if t.get("kind") == "test" and t.get("attached") == uid
                       and t.get("test") == "unique" and t.get("column")})
        lines = [f"Model {n.get('name', uid)}: {n.get('description') or '(no description in the project)'}"]
        if n.get("unique_key") or keys:
            lines.append(f"Unique key (grain): {n.get('unique_key') or ', '.join(keys)}")
        cols = n.get("columns") or {}
        if col:
            lines.append(f"Tested column {col}: {cols.get(col) or '(no description)'}")
        for c in keys:
            if c != col and cols.get(c):
                lines.append(f"Column {c}: {cols[c]}")
        if tests:
            lines.append("Invariants (dbt tests on this model): " + "; ".join(tests[:12]))
        out = [item(self, 1, f"documented contract of {n.get('name', uid)}", "\n".join(lines),
                    _manifest_artifact(req), req.manifest_meta.get("generated_at", ""), untrusted=False)]
        rules = self.owner.get(n.get("name", "")) or {}
        if rules:
            out.append(item(self, 2, f"owner-confirmed rules for {n.get('name')}",
                            "\n".join(f"{k}: {v}" for k, v in rules.items()), "config/business_contracts.yml",
                            untrusted=False))
        return out


class LineageProvider:
    name, section, agents = "lineage", "lineage", ("diagnosis", "repair")

    def provide(self, req):
        uid, _ = issue_model(req)
        if not uid:
            return []
        from saferesolve.sandbox.plan import descendants
        idx = req.node_index

        def show(u):
            m = idx.get(u) or {}
            return f"{m.get('name', u)} ({m.get('kind', '?')}{', ' + m['materialized'] if m.get('materialized') else ''})"
        up, todo = [], list((idx.get(uid) or {}).get("parents") or [])
        while todo and len(up) < 15:                     # every ancestor, nearest first (where wrong values can start)
            p = todo.pop(0)
            if p not in up:
                up.append(p)
                todo += (idx.get(p) or {}).get("parents") or []
        up = [show(p) for p in up]
        down = [show(d) for d in descendants(idx, uid)]
        text = (f"Upstream of {show(uid)}, nearest first: {', '.join(up) or 'none'}\n"
                f"Built from it ({len(down)}): {', '.join(down[:15]) or 'none'}")
        return [item(self, 1, "lineage (manifest)", text, _manifest_artifact(req),
                     req.manifest_meta.get("generated_at", ""), untrusted=False)]


class VitalsProvider:
    """A silent error (no failing node, vitals out of range): each flagged vital with its value, baseline and z,
    what it measures, and the model or source it is read from, so the agents start from real nodes."""
    name, section, agents = "vitals", "vitals", ("diagnosis", "repair")

    def provide(self, req):
        i = req.incident
        if i.get("incident_kind") != "ANOMALY" or not i.get("flagged_vitals"):
            return []
        where = dict(vital_nodes(req))
        checks = {c.get("metric"): c for c in i.get("vital_checks") or [] if isinstance(c, dict)}
        lines = ["Silent error: every dbt node ran and passed, so there is no failing node. These vitals are far "
                 "outside their baseline; the wrong values start in the model they are read from or upstream of it."]
        for v in i["flagged_vitals"]:
            c = checks.get(v) or {}
            lines.append(f"- {v} = {c.get('value')} {c.get('unit') or ''} · baseline median {c.get('median')} · "
                         f"robust z {c.get('z')} · read from {where.get(v) or 'unknown (no manifest match)'}")
        return [item(self, 1, "flagged vitals (Detect)", "\n".join(lines), "vitals.json + config/vitals.yml",
                     req.run_time, untrusted=False)]


class SchemaProvider:
    """Live, read-only: the issue table in the incident snapshot (columns, rows, failing rows, upstream)."""
    name, section, agents = "schema", "schema", ("repair",)

    def __init__(self, describe: Optional[Callable[[], str]] = None, snapshot: str = ""):
        self.describe, self.snapshot = describe, snapshot

    def provide(self, req):
        if self.describe is None:
            return []
        text = str(self.describe() or "")
        if not text or text.startswith("[schema] not available"):
            return []
        return [item(self, 1, "issue table in the incident snapshot (read-only metadata)", text,
                     f"{self.snapshot or 'snapshot'}.INFORMATION_SCHEMA", req.run_time)]


class MemoryProvider:
    """Verified and approved past incidents and fixes (memory store); reference only, never citable."""
    name, section, agents = "memory", "memory", ("diagnosis", "repair")

    def __init__(self, store=None):
        self.store = store

    def provide(self, req):
        if self.store is None:
            return []
        from saferesolve.memory.store import render_incidents, render_resolutions
        i = req.incident
        if req.agent == "diagnosis":
            text = render_incidents(self.store.search_incidents(i.get("root_type"), i.get("root_node"),
                                                                i.get("signature_id"), i.get("flagged_vitals")))
        else:
            text = render_resolutions(self.store.search_resolutions((req.diagnosis or {}).get("fault_class"),
                                                                    i.get("root_type"), i.get("root_node")))
        if not text or text.startswith("[memory] no "):
            return []
        return [item(self, 1, "verified past incidents (memory, reference only)", text, "memory store",
                     relevance=0.5)]


class DiagnosisProvider:
    name, section, agents = "diagnosis", "diagnosis", ("repair",)

    def provide(self, req):
        d = req.diagnosis or {}
        if not d.get("fault_class"):
            return []
        text = (f"class {d.get('fault_class')} · root {d.get('root_node') or '-'}\ncause: {d.get('cause')}\n"
                f"cited evidence: {', '.join(d.get('cited_evidence') or []) or '-'}")
        return [item(self, 1, "validated diagnosis", text, "diagnosis.json (validated)", untrusted=True)]


class MenuProvider:
    name, section, agents = "menu", "menu", ("repair",)

    def provide(self, req):
        return [item(self, 1, "fix menu (policy catalogue)", req.menu, "config/action_catalogue.yml",
                     untrusted=False)] if req.menu else []


class FailureProvider:
    name, section, agents = "failure", "failure", ("repair",)

    def provide(self, req):
        if not req.failure:
            return []
        return [item(self, 1, "failure report of the previous attempt (built by code)",
                     json.dumps(req.failure)[:1500], "verifier", untrusted=False)]
