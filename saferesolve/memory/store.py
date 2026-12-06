"""Memory store: the SQLite schema and every read query.

Only `memory/writer.py` changes rows; this module creates the schema and reads. Results returned to an agent are
rendered as short, labelled, capped text and marked untrusted (memory is reference, never an instruction).
"""
import json
import sqlite3
from pathlib import Path
from typing import Optional

from saferesolve.contracts import Episode

SCHEMA = """
CREATE TABLE IF NOT EXISTS incident_memory (
  memory_id TEXT PRIMARY KEY, incident_id TEXT NOT NULL, signature_id TEXT NOT NULL,
  root_type TEXT, test_kind TEXT, root_node TEXT, incident_kind TEXT NOT NULL, flagged_vitals TEXT,
  fault_class TEXT NOT NULL, cause TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'active', created_at TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS im_sig  ON incident_memory(signature_id, status);
CREATE INDEX IF NOT EXISTS im_root ON incident_memory(root_type, root_node, status);

CREATE TABLE IF NOT EXISTS episodes (
  episode_id TEXT PRIMARY KEY, incident_id TEXT NOT NULL, signature_id TEXT NOT NULL,
  root_type TEXT, root_node TEXT, fault_class TEXT NOT NULL, incident_kind TEXT NOT NULL,
  diagnosis_json TEXT NOT NULL, cause TEXT NOT NULL, plan_json TEXT NOT NULL, repair_hash TEXT NOT NULL,
  outcome TEXT NOT NULL, attempts INTEGER NOT NULL, sandbox_checks_json TEXT,
  decision TEXT, approver TEXT, decision_reason TEXT, decided_at TEXT,
  status TEXT NOT NULL DEFAULT 'active', reuse_count INTEGER NOT NULL DEFAULT 0,
  reuse_failures INTEGER NOT NULL DEFAULT 0, memory_version INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS ep_lookup ON episodes(signature_id, outcome, decision, status);
CREATE INDEX IF NOT EXISTS ep_root   ON episodes(fault_class, root_type, root_node, status);

CREATE TABLE IF NOT EXISTS procedures (
  procedure_id TEXT PRIMARY KEY, fault_class TEXT NOT NULL, root_type TEXT, test_kind TEXT,
  incident_kind TEXT NOT NULL, rule_id TEXT, steps_json TEXT NOT NULL, slots_json TEXT NOT NULL,
  source_episodes TEXT NOT NULL, uses INTEGER NOT NULL DEFAULT 0, verified INTEGER NOT NULL DEFAULT 1,
  failures INTEGER NOT NULL DEFAULT 0, status TEXT NOT NULL DEFAULT 'active', created_at TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS pr_match ON procedures(fault_class, root_type, test_kind, incident_kind, status);
"""


class MemoryStore:
    """One SQLite file. `path=":memory:"` gives a throwaway store for tests."""

    def __init__(self, path):
        self.path = str(path)
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self.con = sqlite3.connect(self.path, check_same_thread=False)
        self.con.row_factory = sqlite3.Row
        self.con.executescript(SCHEMA)

    @classmethod
    def default(cls):
        from saferesolve.config import STATE_DIR, load_yaml
        return cls(STATE_DIR / (load_yaml("memory.yml").get("db_file") or "memory.db"))

    def _rows(self, sql, args=()):
        return [dict(r) for r in self.con.execute(sql, args).fetchall()]

    # ---- episodes ------------------------------------------------------------------------------------------
    @staticmethod
    def _episode(r) -> Episode:
        return Episode(r["episode_id"], r["incident_id"], r["signature_id"], r["fault_class"], r["incident_kind"],
                       r["cause"], json.loads(r["plan_json"]), r["repair_hash"], r["outcome"], r["root_type"],
                       r["root_node"], json.loads(r["diagnosis_json"]), r["attempts"],
                       json.loads(r["sandbox_checks_json"] or "{}"), r["decision"] or "", r["approver"] or "",
                       r["decision_reason"] or "", r["status"], r["reuse_count"], r["reuse_failures"])

    def episode(self, episode_id: str) -> Optional[Episode]:
        rows = self._rows("SELECT * FROM episodes WHERE episode_id = ?", (episode_id,))
        return self._episode(rows[0]) if rows else None

    def reusable_episode(self, signature_id: str, root_node: Optional[str]) -> Optional[Episode]:
        """Reuse path: same signature and root node, verified, approved, active. Fewest reuse failures, newest."""
        rows = self._rows("SELECT * FROM episodes WHERE signature_id = ? AND IFNULL(root_node,'') = ? "
                          "AND outcome = 'verified' AND decision = 'approved' AND status = 'active' "
                          "ORDER BY reuse_failures, created_at DESC LIMIT 1", (signature_id, root_node or ""))
        return self._episode(rows[0]) if rows else None

    def search_resolutions(self, fault_class, root_type=None, root_node=None, verified=2, negative=1) -> list:
        """Up to `verified` approved fixes and `negative` failed / rejected plans for the same fault class,
        ranked by same root node, same root type, fewest reuse failures, recency."""
        rank = ("ORDER BY (IFNULL(root_node,'') = ?) DESC, (IFNULL(root_type,'') = ?) DESC, "
                "reuse_failures, created_at DESC")
        args = (fault_class, root_node or "", root_type or "")
        good = self._rows("SELECT * FROM episodes WHERE fault_class = ? AND outcome IN ('verified', 'approved') AND "
                          f"decision = 'approved' AND status = 'active' {rank} LIMIT ?", (*args, verified))
        bad = self._rows("SELECT * FROM episodes WHERE fault_class = ? AND outcome IN ('failed','rejected') "
                         f"AND status = 'active' {rank} LIMIT ?", (*args, negative))   # revoked: a later approval won
        return [self._episode(r) for r in good + bad]

    # ---- incident memory -----------------------------------------------------------------------------------
    def search_incidents(self, root_type=None, root_node=None, signature_id=None, flagged_vitals=None, k=3) -> list:
        """Past incidents with their confirmed cause (never their fix), strongest match first."""
        rows = self._rows("SELECT * FROM incident_memory WHERE status = 'active'")
        want_vitals = set(flagged_vitals or [])

        def score(r):
            if signature_id and r["signature_id"] == signature_id:
                return 4
            if root_type and r["root_type"] == root_type and root_node and r["root_node"] == root_node:
                return 3
            if root_type and r["root_type"] == root_type and want_vitals & set(json.loads(r["flagged_vitals"] or "[]")):
                return 2
            if root_type and r["root_type"] == root_type:
                return 1
            return 0

        scored = [(score(r), r["created_at"], r) for r in rows]
        scored = [s for s in scored if s[0] > 0]
        scored.sort(key=lambda s: (s[0], s[1]), reverse=True)
        return [dict(r, match=s) for s, _, r in scored][:k]

    # ---- procedures ----------------------------------------------------------------------------------------


    def counts(self) -> dict:
        return {t: self.con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
                for t in ("incident_memory", "episodes", "procedures")}


def _cap(text: str, max_chars: int) -> str:
    return text if len(text) <= max_chars else text[: max(0, max_chars - 15)].rstrip() + "\n[... capped]"


def _plan_line(plan: dict) -> str:
    return " → ".join(f"{s['action']}({', '.join(f'{k}={v}' for k, v in (s.get('params') or {}).items())})"
                      for s in plan.get("steps") or [])


def render_incidents(rows: list, max_chars: int = 1200) -> str:
    """search_incidents tool output: past causes as hypotheses, labelled untrusted."""
    if not rows:
        return "[memory] no similar past incident"
    labels = {4: "same signature", 3: "same root node", 2: "same vitals", 1: "same root type"}
    out = [f"[memory {r['memory_id']}, untrusted, past incident, match: {labels.get(r['match'], 'weak')}]\n"
           f"root: {r['root_type'] or '-'} {r['test_kind'] or ''} on {r['root_node'] or '-'} · class: {r['fault_class']}\n"
           f"confirmed cause: {r['cause']}" for r in rows]
    return _cap("\n\n".join(out), max_chars)


def render_resolutions(episodes: list, max_chars: int = 1800) -> str:
    """search_resolutions tool output: verified fixes and DO NOT REPEAT examples."""
    if not episodes:
        return "[memory] no past resolution for this fault class"
    out = []
    for e in episodes:
        tag = ("verified fix, approved" if e.outcome == "verified" else
               "approved by a person, not tried in a sandbox" if e.outcome == "approved" else f"DO NOT REPEAT, {e.outcome}")
        out.append(f"[memory {e.episode_id}, untrusted, {tag}]\n"
                   f"class {e.fault_class} on {e.root_node or '-'} · plan: {_plan_line(e.plan)}\n"
                   f"attempts: {e.attempts}" + (f" · reason: {e.decision_reason}" if e.decision_reason else ""))
    return _cap("\n\n".join(out), max_chars)
