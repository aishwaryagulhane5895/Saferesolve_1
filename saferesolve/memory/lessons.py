"""Shared lesson memory: every approved run writes one general lesson; the agents get the lessons of similar past
incidents as context in later runs.

When a person approves a plan (`python -m saferesolve approve`, memory/writer.py record -> record_lesson), the run's
lesson is written to the shared memory database (state/memory.db, table `lessons`). Runs that are not approved
(escalated, awaiting review, rejected) write no lesson; a rejection still goes to the episodes table as negative
memory. One lesson per incident. Ids, dates and paths are removed, so a lesson never names an incident:

    "[CODE] FAILURE · unique test on a staging model (stg_olist__order_payments).
     Cause: the surrogate key no longer includes payment_sequential, so split payments share a key.
     Outcome: a person APPROVED this plan: 1. revert_model_sql {"model": "stg_olist__order_payments"}; 2. run_tests {}
     Reviewer's reason: restores the reviewed key."

Each lesson keeps match features: fault class, incident kind, test kind, root model layer (staging / core / marts /
source) and name, actions, and keywords from the cause and symptoms.

Retrieval (LessonProvider, context section `lessons`, both agents):
    Diagnosis agent  the incident only (no class known yet): matched on model, layer, test kind, kind, keywords
    Repair agent     the same plus the validated diagnosis: same fault class only
Score: same model +3, same layer +2, same test kind +2, same incident kind +1, keyword overlap (Jaccard) x4; at least
MIN_SCORE; best first; never a lesson from the incident being handled (a re-run must not read its own approval).
Reference only: the agent is told to use a lesson only if it fits, and the validator and policy gate still check
everything.
"""
import hashlib
import json
import re
from datetime import datetime, timezone

SCHEMA = """
CREATE TABLE IF NOT EXISTS lessons (
  lesson_id TEXT PRIMARY KEY, source_incident TEXT NOT NULL, fault_class TEXT NOT NULL, incident_kind TEXT,
  test_kind TEXT, root_layer TEXT, root_name TEXT, actions TEXT NOT NULL, keywords TEXT NOT NULL,
  outcome TEXT NOT NULL, text TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'active', created_at TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS ls_class ON lessons(fault_class, status);
"""
MIN_SCORE = 2.5
_STOP = set("""the a an and or of to in on for with from by is are was were be been it its this that these those
as at not no into than then there their which when where who what why how all any each per only also more most
some such same other model models table tables column columns value values data run runs dbt test tests row rows
failed fails fail because so""".split())
_WORD = re.compile(r"[a-z][a-z0-9_]{3,}")
_INC = re.compile(r"\bINC-[0-9a-f]{6,}\b|\bSFBENCH_\w+|\bSR_(?:BENCH|SBX)_\w+", re.I)
_DAY = re.compile(r"\b\d{4}-\d{2}-\d{2}(?:T[\d:.]+Z?)?\b")


def ensure(con) -> None:
    con.executescript(SCHEMA)


def layer_of(uid: str) -> str:
    """staging / core / marts / source / other, from the dbt unique_id."""
    uid = uid or ""
    if uid.startswith("source."):
        return "source"
    name = uid.split(".")[-1]
    for prefix, layer in (("stg_", "staging"), ("int_", "staging"), ("fct_", "core"), ("dim_", "core"),
                          ("mart_", "marts"), ("rpt_", "marts")):
        if name.startswith(prefix):
            return layer
    return "other"


def keywords(*texts) -> list:
    words = []
    for t in texts:
        for w in _WORD.findall(_INC.sub(" ", str(t or "")).lower()):
            if w not in _STOP and w not in words:
                words.append(w)
    return words[:40]


def general(text: str) -> str:
    """Incident ids, snapshot and pipeline names, dates and paths removed: what is left is the general lesson."""
    from saferesolve.detect.scrub import scrub
    return _DAY.sub("<day>", _INC.sub("<incident>", scrub(str(text or "")))).strip()


def _steps(plan: dict) -> list:
    out = []
    for st in (plan or {}).get("steps") or []:
        p = {k: (v.split(".")[-1] if isinstance(v, str) and v.startswith(("model.", "source.", "test.")) else v)
             for k, v in (st.get("params") or {}).items() if k != "batch_date"}
        out.append(f"{st.get('action')} {json.dumps(p, sort_keys=True)}")
    return out


def lesson_from(incident: dict, diagnosis: dict, plan: dict, outcome: str = "approved", reason: str = "") -> dict:
    inc, d = incident or {}, diagnosis or {}
    root = d.get("root_node") or inc.get("root_node") or ""
    name, layer = root.split(".")[-1], layer_of(root)
    fc, kind, test = d.get("fault_class") or "UNKNOWN", inc.get("incident_kind") or "FAILURE", inc.get("test_kind") or ""
    steps = _steps(plan)
    lines = [f"[{fc}] {kind} · {test + ' test' if test else 'no failing test'} on a {layer} model ({name or '-'}).",
             f"Cause: {general(d.get('cause'))[:300] or '-'}",
             "Fix a person APPROVED: " + ("; ".join(f"{i}. {s}" for i, s in enumerate(steps, 1)) or "-"),
             f"Reviewer's reason: {general(reason)[:300] or '-'}"]
    return {"fault_class": fc, "incident_kind": kind, "test_kind": test, "root_layer": layer, "root_name": name,
            "actions": [str(st.get("action")) for st in (plan or {}).get("steps") or []],
            "keywords": keywords(d.get("cause"), reason, name, " ".join(steps), " ".join(inc.get("symptoms") or [])),
            "outcome": outcome, "text": "\n".join(lines)}


def record_lesson(con, incident: dict, diagnosis: dict, plan: dict, outcome: str, reason: str = "") -> str:
    """Write the lesson of an APPROVED run (one per incident; approving again replaces it). Any other outcome writes
    nothing. Returns the lesson id, or ''."""
    src = (incident or {}).get("incident_id") or ""
    if not src or outcome != "approved" or not (plan or {}).get("steps"):
        return ""
    ensure(con)
    les = lesson_from(incident, diagnosis, plan, outcome, reason)
    lid = "LS-" + hashlib.sha256(src.encode()).hexdigest()[:12]
    con.execute("INSERT OR REPLACE INTO lessons (lesson_id, source_incident, fault_class, incident_kind, test_kind, "
                "root_layer, root_name, actions, keywords, outcome, text, status, created_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?, 'active', ?)",
                (lid, src, les["fault_class"], les["incident_kind"], les["test_kind"], les["root_layer"],
                 les["root_name"], json.dumps(les["actions"]), json.dumps(les["keywords"]), outcome, les["text"],
                 datetime.now(timezone.utc).isoformat(timespec="seconds")))
    con.commit()
    return lid


def score(row: dict, want: dict) -> float:
    s = 0.0
    if want.get("root_name") and row.get("root_name") == want["root_name"]:
        s += 3
    if want.get("root_layer") and row.get("root_layer") == want["root_layer"]:
        s += 2
    if want.get("test_kind") and row.get("test_kind") == want["test_kind"]:
        s += 2
    if want.get("incident_kind") and row.get("incident_kind") == want["incident_kind"]:
        s += 1
    a, b = set(json.loads(row.get("keywords") or "[]")), set(want.get("keywords") or [])
    if a and b:
        s += 4 * len(a & b) / len(a | b)
    return round(s, 2)


def similar(con, incident: dict, diagnosis: dict = None, k: int = 3, min_score: float = MIN_SCORE) -> list:
    """Lessons for a similar incident, best first; never from this incident. With a diagnosis (Repair agent): same
    fault class only. Without (Diagnosis agent): any class, matched on the incident."""
    ensure(con)
    inc, d = incident or {}, diagnosis or {}
    root = d.get("root_node") or inc.get("root_node") or ""
    want = {"root_name": root.split(".")[-1] if root else "", "root_layer": layer_of(root) if root else "",
            "test_kind": inc.get("test_kind") or "", "incident_kind": inc.get("incident_kind") or "",
            "keywords": keywords(d.get("cause"), root.split(".")[-1], " ".join(inc.get("symptoms") or []))}
    sql, args = "SELECT * FROM lessons WHERE status = 'active' AND source_incident != ?", [inc.get("incident_id") or ""]
    if d.get("fault_class"):
        sql, args = sql + " AND fault_class = ?", args + [d["fault_class"]]
    cur = con.execute(sql, args)
    cols = [c[0] for c in cur.description]
    rows = [dict(zip(cols, r)) for r in cur.fetchall()]
    scored = sorted(((score(r, want), r["created_at"], r) for r in rows), key=lambda x: (x[0], x[1]), reverse=True)
    return [dict(r, score=s) for s, _, r in scored if s >= min_score][:k]


def render(lessons: list, max_chars: int = 1500) -> str:
    if not lessons:
        return ""
    out = ["Lessons from SIMILAR past incidents (shared memory: fixes a person approved in earlier runs; general, "
           "reference only). Use one only if it fits this incident:"]
    for i, les in enumerate(lessons, 1):
        out.append(f"- lesson {i} (similarity {les['score']}): " + les["text"].replace("\n", "\n  "))
    text = "\n".join(out)
    return text if len(text) <= max_chars else text[:max_chars - 3] + "..."


def rebuild_from_episodes(con) -> int:
    """Lessons for approvals recorded before lessons existed (approved episodes). Returns how many."""
    ensure(con)
    n = 0
    rows = con.execute("SELECT incident_id, root_node, fault_class, incident_kind, cause, plan_json, decision, "
                       "decision_reason FROM episodes WHERE decision = 'approved' AND status = 'active'").fetchall()
    for inc_id, root, fc, kind, cause, plan_json, decision, reason in rows:
        if record_lesson(con, {"incident_id": inc_id, "root_node": root, "incident_kind": kind},
                         {"fault_class": fc, "root_node": root, "cause": cause}, json.loads(plan_json or "{}"),
                         decision, reason or ""):
            n += 1
    return n


class LessonProvider:
    """Context provider: lessons from similar past incidents (section `lessons`), for both agents."""
    name, section, agents = "lessons", "lessons", ("diagnosis", "repair")

    def __init__(self, store=None, k: int = 3, max_chars: int = 1500):
        self.store, self.k, self.max_chars = store, k, max_chars

    def provide(self, req):
        if self.store is None:
            return []
        from saferesolve.context.providers import item
        found = similar(self.store.con, req.incident, req.diagnosis if req.agent == "repair" else None, self.k)
        text = render(found, self.max_chars)
        if not text:
            return []
        return [item(self, 1, "lessons from similar past incidents (shared memory, reference only)", text,
                     "memory.db lessons", req.run_time, untrusted=True, relevance=0.6)]
