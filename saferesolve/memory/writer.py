"""The memory writer: the only code that writes memory.db. It runs after a person's decision on a card.

    PROPOSED + approved   approved episode + one lesson in the shared lesson memory (memory/lessons.py)
    PROPOSED + rejected   rejected episode (negative memory)
    VERIFIED + approved   verified episode, incident-memory record and lesson (only for old sandbox-verified cards)
    VERIFIED + rejected   rejected episode
    failed attempts       one negative episode per failed plan
    nothing tried         nothing

An approval is accepted only for the plan on the card (same repair_hash).
"""
import hashlib
import json
from dataclasses import dataclass, field
from datetime import datetime, timezone

from saferesolve.memory.store import MemoryStore


@dataclass
class Outcome:
    """Everything the writer needs about one handled incident (built from the card)."""
    incident: dict                    # incident_id, signature_id, root_type, root_node, test_kind, incident_kind,
                                      # batch_date, flagged_vitals
    diagnosis: dict                   # the validated Diagnosis.to_dict()
    trials: list = field(default_factory=list)   # [{"attempt", "plan" (RepairPlan.to_dict()), "verdict", "checks"}]
    decision: str = ""                # approved | rejected | "" (no decision)
    approver: str = ""
    reason: str = ""
    approved_hash: str = ""           # repair_hash the decision was made for


def outcome_from_card(card: dict, decision: str, approver: str, reason: str = "") -> Outcome:
    """The writer's input from an incident card (shared by the CLI and the evaluation's simulated approver).
    Only attempts that carry a plan count; an approval belongs to the last verified plan's repair_hash."""
    trials = [{"attempt": t.get("attempt"), "plan": t.get("plan") or {}, "verdict": t.get("verdict"),
               "checks": t.get("checks") or {}} for t in card.get("trials") or [] if t.get("plan")]
    final_hash = (trials[-1]["plan"].get("repair_hash") if trials else "") or ""
    return Outcome(card.get("incident") or {}, card.get("diagnosis") or {}, trials, decision, approver, reason,
                   final_hash)


def can_approve(card: dict) -> bool:
    """Only a card awaiting a person can be approved: a fix verified in the sandbox, or (plan review mode, no sandbox)
    a plan the policy gate allowed, marked PROPOSED."""
    trials = [t for t in card.get("trials") or [] if t.get("plan")]
    return (card.get("status") == "awaiting_human" and bool(trials)
            and trials[-1].get("verdict") in ("VERIFIED", "PROPOSED"))


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _id(prefix, *parts):
    return prefix + hashlib.sha256("|".join(map(str, parts)).encode()).hexdigest()[:12]


class MemoryWriter:
    def __init__(self, store: MemoryStore, reuse_limit: int = 2):
        self.store, self.con = store, store.con
        self.reuse_limit = reuse_limit

    @classmethod
    def default(cls, store: MemoryStore = None):
        from saferesolve.config import load_yaml
        cfg = load_yaml("memory.yml")
        return cls(store or MemoryStore.default(),
                   int((cfg.get("lookup") or {}).get("revoke_after_reuse_failures", 2)))

    # ---- entry point ---------------------------------------------------------------------------------------
    def record(self, o: Outcome) -> dict:
        """Write everything the outcome justifies, in one transaction. Returns what was written."""
        done = {"episodes": [], "negatives": [], "incident_memory": None, "procedure": None, "revoked": []}
        if not o.trials:
            return done
        final = o.trials[-1]
        verified = final.get("verdict") == "VERIFIED"
        proposed = final.get("verdict") == "PROPOSED"                    # plan review mode: decided, never tried
        if (verified or proposed) and o.decision and o.approved_hash != (final["plan"] or {}).get("repair_hash"):
            raise ValueError("decision does not belong to the plan on the card (repair_hash mismatch)")
        if o.decision in ("approved", "rejected"):
            with self.con:
                self._latest_wins(o, done)
        if proposed:
            with self.con:
                if o.decision == "approved":
                    # Stored as 'approved' (not 'verified'): shown to the Repair agent on similar issues, never
                    # replayed on its own (exact reuse needs a verified fix), and no procedure is learned from it.
                    done["episodes"].append(self._episode(o, final, "approved", "approved"))
                elif o.decision == "rejected":
                    self._rejected(o, final, done)
            self._lesson(o, final, done)
            return done
        with self.con:
            for t in (o.trials[:-1] if verified else o.trials):          # every attempt that did not verify
                self._failed_attempt(o, t, done)
            if verified and o.decision == "approved":
                self._approved(o, final, done)
            elif verified and o.decision == "rejected":
                self._rejected(o, final, done)
        if verified:
            self._lesson(o, final, done)
        return done

    def _latest_wins(self, o, done) -> None:
        """The latest decision on an incident wins. Before this decision is written, what an earlier, opposite
        decision on the same incident put in memory is revoked: kept for history, never shown to the agents (every
        read filters status = 'active').
            reject after approve   that incident's lesson, approved / verified episodes and incident-memory record
            approve after reject   that incident's rejected episodes (the new approval writes its lesson again, active)
        Revoked ids go to done["revoked"]."""
        inc_id = (o.incident or {}).get("incident_id") or ""
        if not inc_id:
            return
        if o.decision == "rejected":
            from saferesolve.memory.lessons import ensure
            ensure(self.con)
            rows = [("episodes", "episode_id", r[0]) for r in self.con.execute(
                "SELECT episode_id FROM episodes WHERE incident_id = ? AND decision = 'approved' AND status = 'active'",
                (inc_id,)).fetchall()]
            rows += [("lessons", "lesson_id", r[0]) for r in self.con.execute(
                "SELECT lesson_id FROM lessons WHERE source_incident = ? AND status = 'active'", (inc_id,)).fetchall()]
            rows += [("incident_memory", "memory_id", r[0]) for r in self.con.execute(
                "SELECT memory_id FROM incident_memory WHERE incident_id = ? AND status = 'active'", (inc_id,)).fetchall()]
        else:
            rows = [("episodes", "episode_id", r[0]) for r in self.con.execute(
                "SELECT episode_id FROM episodes WHERE incident_id = ? AND decision = 'rejected' AND status = 'active'",
                (inc_id,)).fetchall()]
        for table, key, value in rows:
            self._revoke(table, key, value, done)

    def _lesson(self, o, final, done) -> None:
        """Every approved run writes one general lesson (memory/lessons.py) for similar future incidents. Other
        decisions write none."""
        if o.decision != "approved":
            return
        from saferesolve.memory.lessons import record_lesson
        lid = record_lesson(self.con, o.incident, o.diagnosis, final.get("plan") or {}, "approved", o.reason)
        if lid:
            done["lesson"] = lid

    # ---- cases ---------------------------------------------------------------------------------------------
    def _failed_attempt(self, o, t, done):
        plan = t["plan"] or {}
        if not plan.get("steps"):
            return
        done["negatives"].append(self._episode(o, t, "failed", ""))
        if plan.get("made_by") == "MEMORY" and plan.get("episode_id"):
            self._count_reuse_failure(plan["episode_id"], done)

    def _approved(self, o, t, done):
        plan = t["plan"]
        dup = self.con.execute("SELECT episode_id FROM episodes WHERE signature_id = ? AND repair_hash = ? AND "
                               "outcome = 'verified' AND decision = 'approved' AND status = 'active'",
                               (o.incident.get("signature_id", ""), plan["repair_hash"])).fetchone()
        if dup:
            ep_id = dup[0]
            self.con.execute("UPDATE episodes SET reuse_count = reuse_count + 1 WHERE episode_id = ?", (ep_id,))
        else:
            ep_id = self._episode(o, t, "verified", "approved")
        done["episodes"].append(ep_id)
        done["incident_memory"] = self._incident_memory(o)

    def _rejected(self, o, t, done):
        plan = t["plan"]
        done["negatives"].append(self._episode(o, t, "rejected", "rejected"))
        if plan.get("made_by") == "MEMORY" and plan.get("episode_id"):
            self._revoke("episodes", "episode_id", plan["episode_id"], done)

    # ---- rows ----------------------------------------------------------------------------------------------
    def _episode(self, o, t, outcome, decision) -> str:
        inc, plan, d = o.incident, t["plan"], o.diagnosis
        ep_id = _id("EP-", inc.get("incident_id"), plan.get("repair_hash"), outcome, t.get("attempt"))
        self.con.execute(
            "INSERT OR REPLACE INTO episodes (episode_id, incident_id, signature_id, root_type, root_node, "
            "fault_class, incident_kind, diagnosis_json, cause, plan_json, repair_hash, outcome, attempts, "
            "sandbox_checks_json, decision, approver, decision_reason, decided_at, status, created_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?, 'active', ?)",
            (ep_id, inc.get("incident_id", ""), inc.get("signature_id", ""), inc.get("root_type"),
             d.get("root_node") or inc.get("root_node"), d.get("fault_class", "UNKNOWN"),
             inc.get("incident_kind") or "FAILURE", json.dumps(d, default=str), d.get("cause", ""),
             json.dumps(plan, default=str), plan.get("repair_hash", ""), outcome, int(t.get("attempt") or 1),
             json.dumps(t.get("checks") or {}, default=str), decision, o.approver if decision else "",
             o.reason, _now() if decision else None, _now()))
        return ep_id

    def _incident_memory(self, o) -> str:
        inc, d = o.incident, o.diagnosis
        mem_id = _id("IM-", inc.get("incident_id"))
        self.con.execute(
            "INSERT OR REPLACE INTO incident_memory (memory_id, incident_id, signature_id, root_type, test_kind, "
            "root_node, incident_kind, flagged_vitals, fault_class, cause, status, created_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?, 'active', ?)",
            (mem_id, inc.get("incident_id", ""), inc.get("signature_id", ""), inc.get("root_type"),
             inc.get("test_kind"), d.get("root_node") or inc.get("root_node"), inc.get("incident_kind") or "FAILURE",
             json.dumps(inc.get("flagged_vitals") or []), d.get("fault_class", "UNKNOWN"), d.get("cause", ""),
             _now()))
        return mem_id


    # ---- counters, revocation, tailored use ----------------------------------------------------------------
    def _count_reuse_failure(self, episode_id, done):
        self.con.execute("UPDATE episodes SET reuse_failures = reuse_failures + 1, reuse_count = reuse_count + 1 "
                         "WHERE episode_id = ?", (episode_id,))
        n = self.con.execute("SELECT reuse_failures FROM episodes WHERE episode_id = ?", (episode_id,)).fetchone()
        if n and n[0] >= self.reuse_limit:
            self._revoke("episodes", "episode_id", episode_id, done)


    def _revoke(self, table, key, value, done):
        self.con.execute(f"UPDATE {table} SET status = 'revoked' WHERE {key} = ?", (value,))
        done["revoked"].append(value)

    # ---- people's actions ----------------------------------------------------------------------------------
    def revoke(self, memory_id: str) -> bool:
        table, key = (("procedures", "procedure_id") if memory_id.startswith("P-") else
                      ("incident_memory", "memory_id") if memory_id.startswith("IM-") else ("episodes", "episode_id"))
        with self.con:
            return self.con.execute(f"UPDATE {table} SET status = 'revoked' WHERE {key} = ?",
                                    (memory_id,)).rowcount == 1


    def reset(self):
        """Empty every memory table (evaluation phase 1 starts from empty memory)."""
        with self.con:
            for t in ("incident_memory", "episodes", "procedures"):
                self.con.execute(f"DELETE FROM {t}")
