"""What each graph node does: the PhaseServices interface, the core services, and build_source.

Nodes:
    detect → build_context → diagnose → validate_diagnosis → plan_repair → policy_gate
    → sandbox_create → execute → verify → sandbox_drop → (failure_report → plan_repair | build_card)

The plan is never run. sandbox_create, execute, verify and sandbox_drop only mark an allowed plan PROPOSED and save
it; a person approves or rejects it. Memory reaches the agents as context (memory/lessons.py).

Without a model, the playbook rules and fix templates stand in for the two agents so the graph still runs offline.
This fallback is for development only; the evaluation does not measure it.

Full objects go to the incident store (state/incidents/<id>/); the graph state keeps small values only.
"""
import json
from pathlib import Path
from typing import Optional, Protocol

from saferesolve.agent.llm import LLMError, Usage
from saferesolve.guardrails import BudgetExceeded
from saferesolve.context.builder import InsufficientContext
from saferesolve.agent.rules import RulesDiagnoser, validate_diagnosis
from saferesolve.config import LocalSettings

from saferesolve.contracts import Diagnosis
from saferesolve.detect.archive import RunSource
from saferesolve.detect.service import DetectionPhase, DetectionRequest
from saferesolve.repair.policy import PolicyGate
from saferesolve.repair.templates import TemplatePlanner

NODE_NAMES = ("detect", "build_context", "diagnose", "validate_diagnosis",
              "plan_repair", "policy_gate", "sandbox_create", "execute", "verify",
              "sandbox_drop", "failure_report", "build_card", "close")


class PhaseServices(Protocol):
    def detect(self, s: dict) -> dict: ...
    def build_context(self, s: dict) -> dict: ...
    def diagnose(self, s: dict) -> dict: ...
    def validate_diagnosis(self, s: dict) -> dict: ...
    def plan_repair(self, s: dict) -> dict: ...
    def policy_gate(self, s: dict) -> dict: ...
    def sandbox_create(self, s: dict) -> dict: ...
    def execute(self, s: dict) -> dict: ...
    def verify(self, s: dict) -> dict: ...
    def sandbox_drop(self, s: dict) -> dict: ...
    def failure_report(self, s: dict) -> dict: ...
    def build_card(self, s: dict) -> dict: ...
    def close(self, s: dict) -> dict: ...


class CoreServices:
    """The node behaviour. No diagnosis_agent / repair_agent: the offline playbook fallback.
    No memory_store: no memory in the agents' context."""

    def __init__(self, source, store, *, diagnosis_agent=None, repair_agent=None, memory_store=None,
                 diagnoser=None, planner=None, gate=None, evidence_tokens=12000, min_agreement=1, vitals=None,
                 repair_tokens=0):
        self.source, self.store = source, store
        self.repair_tokens = int(repair_tokens or 0)   # Repair agent token budget per incident (0 = none)
        self.sandbox = None                      # no repair sandbox: an allowed plan goes to the card as PROPOSED
        self.diagnosis_agent, self.repair_agent, self.memory = diagnosis_agent, repair_agent, memory_store
        self.diagnoser = diagnoser or RulesDiagnoser.load()
        self.planner = planner or TemplatePlanner.load()
        self.gate = gate or PolicyGate.load()
        self.evidence_tokens, self.min_agreement, self.vitals = evidence_tokens, min_agreement, vitals
        self._ctx = {}                       # incident_id -> {inspection, incident, usage, diagnosis, plan}

    # ---- Detect --------------------------------------------------------------------------------------------
    def _inspect(self, archive):
        req = DetectionRequest(names=[archive], with_health=True, vitals=self.vitals,
                               evidence_tokens=self.evidence_tokens)
        return DetectionPhase(self.source).execute(req).inspections[0]

    @staticmethod
    def _code_changes(model_code):
        """Models whose SQL differs from the reviewed project (sandbox/dbt.py changed_models), None if unknown."""
        if not model_code:
            return None
        try:
            from saferesolve.config import ROOT, load_yaml
            from saferesolve.sandbox.dbt import changed_models
            d = (load_yaml("sandbox.yml") or {}).get("dbt") or {}
            return changed_models(ROOT / d.get("project_dir", "host/olist_dbt"), model_code)
        except Exception:
            return None

    def _all_code_changes(self, ins) -> tuple:
        """(changed models or None, changed macros, models changed only through a macro). A model that uses a
        changed project macro counts as changed code; the macro check covers what the model check cannot see."""
        if getattr(ins, "_code_changes_all", None) is not None:
            return ins._code_changes_all
        models = self._code_changes(ins.model_code)
        macros = {}
        if getattr(ins, "macro_code", None):
            try:
                from saferesolve.config import ROOT, load_yaml
                from saferesolve.sandbox.dbt import changed_macros
                d = (load_yaml("sandbox.yml") or {}).get("dbt") or {}
                macros = changed_macros(ROOT / d.get("project_dir", "host/olist_dbt"), ins.macro_code)
            except Exception:
                macros = {}
        users = sorted({u for mc in macros.values() for u in mc["users"]})
        if models is None and not macros:
            out = (None, {}, [])
        else:
            out = (sorted(set(models or []) | set(users)), macros, [u for u in users if u not in (models or [])])
        ins._code_changes_all = out
        return out

    def _add_code_change(self, ins) -> None:
        """Add a `code_change` evidence item for each changed model that feeds the incident (the root node or the
        model of a flagged vital): its path to that node and its changed lines. The item is small (no full SQL) and
        ranks just below the root, so the context budget never drops it and a change several hops upstream stays
        visible and citable."""
        inc, idx = ins.incident, ins.node_index or {}
        if inc is None or ins.evidence is None or not idx:
            return
        changed, macros, macro_only = self._all_code_changes(ins)
        ins.upstream_changes = None if changed is None else []    # None = unknown; [] = none feeds the incident
        changed = changed or []
        targets = [inc.root.root_node] if inc.root and inc.root.root_node else []
        targets += [u for _, u in (ins.vital_nodes or ()) if u not in targets]
        if not changed or not targets:
            return
        from saferesolve.config import ROOT, load_yaml
        from saferesolve.detect.evidence import extend_bundle
        from saferesolve.sandbox.dbt import model_diff
        repo = ROOT / ((load_yaml("sandbox.yml") or {}).get("dbt") or {}).get("project_dir", "host/olist_dbt")
        name = lambda u: (idx.get(u) or {}).get("name") or u.split(".")[-1]
        items = []
        for uid in changed:
            path = None
            for t in targets:                                   # breadth-first up the parents of each target
                prev, todo = {t: None}, [t]
                while todo and uid not in prev:
                    n = todo.pop(0)
                    for p in (idx.get(n) or {}).get("parents") or []:
                        if p not in prev:
                            prev[p] = n
                            todo.append(p)
                if uid in prev:
                    path, n = [], uid
                    while n is not None:
                        path.append(name(n))
                        n = prev[n]
                    break
            if not path:
                continue                                        # changed, but does not feed this incident
            ins.upstream_changes.append(uid)
            if uid in macro_only:                               # the model's own SQL is unchanged: show the macro
                for mc in (mc for mc in macros.values() if uid in mc["users"]):
                    lines = [f"{mc['name']}, {'reviewed' if d.startswith('-') else 'this run'}: {d[2:]}"
                             for d in mc["diff"]]
                    text = (f"MACRO CHANGED: {mc['name']} in {mc['path']}: its SQL differs from the reviewed project "
                            f"(checked by code). {name(uid)} ({uid}) uses it; {name(uid)}'s own SQL is unchanged.\n"
                            f"path to the incident: {' -> '.join(path)}\n"
                            f"changed lines of macro {mc['name']}:\n" + ("\n".join(lines) or "(not shown)") + "\n"
                            f"The fix is to restore the reviewed macro; revert_model_sql on {name(uid)} cannot.")
                    items.append(("code_change", f"code check: manifest:macro {mc['name']} vs reviewed project", text))
                continue
            diff = model_diff(repo, (ins.model_code or {}).get(uid) or {})
            # Every changed line names its model; otherwise the agent may blame a sibling model with the same line.
            m = name(uid)
            lines = [f"{m}, {'reviewed' if d.startswith('-') else 'this run'}: {d[2:]}" for d in diff]
            text = (f"MODEL CHANGED: {m} ({uid}): its SQL differs from the reviewed project (checked by code)\n"
                    f"path to the incident: {' -> '.join(path)}\n"
                    f"changed lines of {m}:\n" + ("\n".join(lines) or "(not shown)"))
            items.append(("code_change", f"code check: manifest:{uid} vs reviewed project", text))
        if items:
            extend_bundle(ins.evidence, items, self.evidence_tokens)

    def _add_profile(self, ins) -> None:
        """For an ANOMALY on Snowflake: add a read-only data profile of the vital's model and its ancestors in the
        snapshot as citable evidence (detect/profile.py). The snapshot is frozen, so a resume gives the same items."""
        inc, con = ins.incident, getattr(self.source, "con", None)
        if inc is None or inc.kind != "ANOMALY" or con is None or not ins.vital_nodes or ins.evidence is None:
            return
        from saferesolve.detect.evidence import extend_bundle
        from saferesolve.detect.profile import profile

        def query(sql):
            cur = con.cursor()
            try:
                cur.execute(sql)
                return cur.fetchall()
            finally:
                cur.close()
        try:
            items = profile(query, ins.node_index, [u for _, u in ins.vital_nodes], inc.snapshot, ins.batch_date)
        except Exception as e:                                   # the profile is extra evidence; never fatal
            items = [("profile", f"{inc.snapshot} (read-only profile)", f"profile failed: {type(e).__name__}")]
        extend_bundle(ins.evidence, items, self.evidence_tokens)

    def _context_inputs(self, s) -> dict:
        """What the context builder needs from Detect for this incident (already in memory; no new reads)."""
        ins = self._c(s)["inspection"]
        return {"node_index": ins.node_index or {}, "model_code": ins.model_code or {},
                "manifest_meta": getattr(ins, "manifest_meta", {}) or {},
                "run_time": (ins.record.finished_at or ins.record.started_at or "") if ins.record else ""}

    def _save_context(self, s, agent, name) -> None:
        ctx = getattr(agent, "last_context", None) if agent is not None else None
        if ctx is not None and getattr(ctx, "incident_id", None) == s["incident_id"]:
            self.store.save(s["incident_id"], name, {**ctx.manifest(), "text": ctx.render()})

    def _failed_plans(self, s) -> list:
        """Fix signatures of this run's earlier attempts (each was rejected, otherwise there is no new attempt)."""
        from saferesolve.repair.policy import plan_signature
        out = []
        for k in range(1, s.get("attempt", 1)):
            try:
                prev = self.store.load(s["incident_id"], f"repair_{k}.json") or {}
            except Exception:
                continue
            sig = plan_signature(prev.get("steps") or [], self.gate.catalogue)
            if sig and sig not in out:
                out.append(sig)
        return out

    def _c(self, s) -> dict:
        """This incident's context; recomputed after a resume (Detect is deterministic)."""
        key = s["incident_id"]
        if key not in self._ctx:
            ins = self._inspect(s["archive"])
            inc, h = ins.incident, ins.health
            self._add_profile(ins)
            self._add_code_change(ins)
            root = inc.root if inc else None
            limits = {"repair": self.repair_tokens} if getattr(self, "repair_tokens", 0) else {}
            changed, macros, macro_only = self._all_code_changes(ins)
            self._ctx[key] = {"inspection": ins, "usage": Usage(limits=limits), "incident": {
                "incident_id": key, "incident_kind": inc.kind if inc else "", "signature_id": inc.signature_id if inc else "",
                "root_type": root.root_type if root else None, "root_node": root.root_node if root else None,
                "test_kind": root.test_kind if root else None, "symptoms": list(inc.symptoms) if inc else [],
                "flagged_vitals": [c.get("metric") for c in (h.checks if h else []) if c.get("status") == "ANOMALY"],
                "vital_checks": list(h.checks) if h else [],
                "code_changes": changed,
                "macro_changes": {mc["name"]: {"path": mc["path"], "users": mc["users"], "diff": mc["diff"]}
                                  for mc in macros.values()},
                "macro_only_models": macro_only,
                "code_changes_upstream": getattr(ins, "upstream_changes", None),
                "incident_obj": inc}}
        return self._ctx[key]

    def detect(self, s):
        c = self._c(s)
        ins = c["inspection"]
        h = ins.health
        upd = {"health": h.health if h else "UNKNOWN", "status": "running", "attempt": 1, "trials": [],
               "reason": "" if h is None or h.health != "UNKNOWN" else h.reason}
        if ins.error and not h:
            upd["reason"] = ins.error
        if ins.incident:
            inc = ins.incident
            upd.update(snapshot=inc.snapshot, signature_id=inc.signature_id,
                       root_node=inc.root.root_node if inc.root else None)
            self.store.save(s["incident_id"], "incident.json", inc.to_dict())
        if h:
            self.store.save(s["incident_id"], "health.json", h.to_dict())
        return upd

    def build_context(self, s):
        b = self._c(s)["inspection"].evidence
        self.store.save(s["incident_id"], "evidence.json", b.to_dict())
        return {"evidence_hash": b.bundle_hash}

    # ---- Schema facts for the Repair agent and the policy gate (read-only) ---------------------------------
    def _schema(self, s):
        """SchemaContext: the incident's manifest index and, on Snowflake, read-only queries on its snapshot."""
        from saferesolve.agent.schema import SchemaContext
        c = self._c(s)
        if "schema" not in c:
            con = getattr(self.source, "con", None)

            def query(sql):
                cur = con.cursor()
                try:
                    cur.execute(sql)
                    return cur.fetchall()
                finally:
                    cur.close()
            c["schema"] = SchemaContext(getattr(c["inspection"], "node_index", {}) or {},
                                        query if con is not None else None,
                                        s.get("snapshot") or (c["incident"].get("incident_obj").snapshot
                                                              if c["incident"].get("incident_obj") else ""))
        return c["schema"]

    def _gate_context(self, s) -> dict:
        """What the policy gate needs to check rename_column: the incident's model SQL and its parents' columns."""
        from saferesolve.agent.schema import parent_columns
        c, ctx = self._c(s), self._schema(s)
        return {"model_sql": {u: m.get("raw_code", "") for u, m in (c["inspection"].model_code or {}).items()},
                "parent_columns": lambda uid: parent_columns(ctx, uid),
                "code_changed": c["incident"].get("code_changes"),
                "macro_only": c["incident"].get("macro_only_models") or [],
                "failed_plans": self._failed_plans(s)}

    # ---- Diagnose ------------------------------------------------------------------------------------------
    def diagnose(self, s):
        c = self._c(s)
        ins = c["inspection"]
        try:
            if self.diagnosis_agent is not None:
                d = self.diagnosis_agent.diagnose(c["incident"], ins.evidence, c["usage"], self._context_inputs(s))
            else:
                d = self.diagnoser.classify(ins.incident, ins.evidence) or Diagnosis(
                    s["incident_id"], "UNKNOWN", c["incident"]["root_node"],
                    "No playbook rule matched and no model is configured.", mode="RULES")
        except InsufficientContext as e:
            d = Diagnosis(s["incident_id"], "UNKNOWN", c["incident"]["root_node"], "", mode="AGENT",
                          agreement=0, samples=1, invalid_reason=str(e))
        except LLMError as e:
            d = Diagnosis(s["incident_id"], "UNKNOWN", c["incident"]["root_node"], "", mode="AGENT",
                          agreement=0, samples=1, invalid_reason=f"model failed: {e}")
        self._save_context(s, self.diagnosis_agent, "context_diagnosis.json")
        c["diagnosis"] = d
        return {"diagnosis": d.to_dict()}

    def validate_diagnosis(self, s):
        c = self._c(s)
        idx = c["inspection"].node_index or {}
        d = c["diagnosis"]
        model_error = d.invalid_reason if str(d.invalid_reason or "").startswith("model failed") else None
        if idx and d.root_node and d.root_node not in idx:        # a short name ("fct_orders") becomes its unique_id
            from saferesolve.agent.schema import resolve
            d.root_node = resolve(idx, d.root_node) or d.root_node
        d = validate_diagnosis(d, c["inspection"].evidence, self.min_agreement,
                               c["incident"].get("code_changes"), set(idx) or None,
                               c["incident"].get("code_changes_upstream"))
        if model_error:                                           # keep the real cause: the model call itself failed
            d.invalid_reason = f"{model_error}; {d.invalid_reason}" if d.invalid_reason else model_error
        self.store.save(s["incident_id"], "diagnosis.json", d.to_dict())
        upd = {"diagnosis": d.to_dict()}
        if not d.valid:
            upd.update(status="escalated", reason=f"diagnosis not usable: {d.invalid_reason}")
        return upd

    # ---- Repair --------------------------------------------------------------------------------------------

    def plan_repair(self, s):
        c = self._c(s)
        d, attempt = c["diagnosis"], s.get("attempt", 1)
        upd, plan = {}, None
        try:
            if self.repair_agent is None:
                plan = self.planner.plan(d, attempt)
            else:
                plan = self.repair_agent.adapt(d.to_dict(), c["incident"], c["usage"], attempt, s.get("failure"),
                                               schema=self._schema(s), gate_context=self._gate_context(s),
                                               inputs=self._context_inputs(s))
                self._save_context(s, self.repair_agent, f"context_repair_{attempt}.json")
        except InsufficientContext as e:
            upd.update(status="escalated", reason=f"repair not planned: {e}")
            self._save_context(s, self.repair_agent, f"context_repair_{attempt}.json")
            plan = None
        except LLMError as e:
            upd.update(status="escalated", reason=f"repair planning failed: {e}")
            plan = None
        except BudgetExceeded as e:                      # the Repair agent's token budget is used up
            import logging
            logging.getLogger("saferesolve.run").info("    STOPPED by the token budget: %s", e)
            upd.update(status="escalated", reason=f"repair stopped by the token budget: {e}")
            self.store.save(s["incident_id"], "budget.json",
                            {"layer": e.verdict.layer, "reasons": list(e.verdict.reasons), "attempt": attempt,
                             "repair_tokens_used": c["usage"].tokens("repair"), "repair_tokens_cap": self.repair_tokens})
            plan = None
        c["plan"] = plan
        if plan is None:
            return {**upd, "repair": {}}
        self.store.save(s["incident_id"], f"repair_{plan.attempt}.json", plan.to_dict())
        return {**upd, "repair": plan.to_dict()}

    def policy_gate(self, s):
        c = self._c(s)
        plan = c.get("plan") if s.get("status") != "escalated" else None
        fault = c["diagnosis"].fault_class if c.get("diagnosis") is not None else c.get("reuse_fault_class", "UNKNOWN")
        decision = self.gate.check(plan, fault, None, context=self._gate_context(s))
        self.store.save(s["incident_id"], f"policy_{s.get('attempt', 1)}.json", decision.to_dict())
        upd = {"policy": decision.to_dict()}
        if not decision.allowed:
            upd["status"] = "escalated"
            if not s.get("reason"):
                upd["reason"] = "repair blocked by the policy gate: " + "; ".join(decision.reasons)
        return upd

    # ---- Proposed plan (never run) -------------------------------------------------------------------------
    def sandbox_create(self, s):
        # The allowed plan goes to the card as PROPOSED, untried; a person approves or rejects it.
        return {"verdict": "PROPOSED", "trial": {"attempt": s.get("attempt", 1), "sandbox": "",
                                                 "plan": s.get("repair") or {}, "verdict": "PROPOSED"}}

    def execute(self, s):
        return {}                                         # nothing runs: the plan is only proposed

    def verify(self, s):
        trial = s.get("trial") or {}
        return {"verdict": "PROPOSED" if trial.get("verdict") == "PROPOSED" else "INCONCLUSIVE"}

    def sandbox_drop(self, s):
        trial = dict(s.get("trial") or {})
        self.store.save(s["incident_id"], f"trial_{trial.get('attempt', 1)}.json", trial)
        return {"trials": [*s.get("trials", []), trial]}

    def failure_report(self, s):
        failure = (s.get("trial") or {}).get("failure") or {"failed_at": "verify", "check": "", "expected": "VERIFIED",
                                                          "observed": s.get("verdict")}
        return {"attempt": s.get("attempt", 1) + 1, "path": "adapt", "failure": failure}

    def build_card(self, s):
        from saferesolve.card import build_card
        c = self._c(s)
        status = s.get("status") if s.get("status") == "escalated" else (
            "awaiting_human" if s.get("verdict") in ("VERIFIED", "PROPOSED") else "escalated")
        usage = c["usage"].totals()
        card, markdown = build_card(s, status, usage)
        incident = {k: v for k, v in c["incident"].items() if k not in ("incident_obj", "vital_checks")}
        self.store.save(s["incident_id"], "usage.json", usage)
        path = self.store.save(s["incident_id"], "card.json", {**card.to_dict(), "verdict": s.get("verdict"),
                                                                 "incident": incident, "usage": usage})
        self.store.save_text(s["incident_id"], "card.md", markdown)
        return {"status": status, "card_path": str(path)}

    def close(self, s):
        return {} if s.get("status") not in (None, "running") else {"status": "closed_healthy"}

    # ---- Run log: what each component did, in detail (saferesolve/runlog.py; read by people only) ----------
    def describe(self, name: str, s: dict, out: dict) -> list:
        """Lines for the run log after node `name` ran. Never raises; reads only what the node produced."""
        try:
            lines = [ln for ln in _describe(self, name, s, out or {}) if ln]
            return lines + _snowflake_lines(self, name, s, out or {}, self._ctx.get(s.get("incident_id")) or {})
        except Exception as e:                                   # the log never changes the run
            return [f"(details unavailable: {type(e).__name__})"]


_WHO = {}


def _who(con) -> str:
    """'user X · role Y' of a live Snowflake connection (asked once per connection; never raises)."""
    if con is None:
        return ""
    key = id(con)
    if key not in _WHO:
        try:
            cur = con.cursor()
            try:
                cur.execute("select current_user(), current_role()")
                u, r = cur.fetchone()
            finally:
                cur.close()
            _WHO[key] = f"user {u} · role {r}"
        except Exception as e:
            _WHO[key] = f"identity unknown ({type(e).__name__})"
    return _WHO[key]


def _dbt_who(runner) -> str:
    """User and role of the dbt target the sandbox runs with (from the project's profiles.yml)."""
    try:
        import yaml
        prof = yaml.safe_load((Path(runner.profiles_dir) / "profiles.yml").read_text(encoding="utf-8")) or {}
        for p in prof.values():
            out = ((p or {}).get("outputs") or {}).get(runner.target) if isinstance(p, dict) else None
            if out:
                return f"user {out.get('user')} · role {out.get('role')} (dbt target {runner.target})"
    except Exception:
        pass
    return f"dbt target {getattr(runner, 'target', '?')}"


def _snowflake_lines(svc, name, s, out, c) -> list:
    """Which Snowflake identity each step used, for the run log (nothing for local archives)."""
    read = getattr(svc.source, "con", None)
    sb = svc.sandbox
    sbx = getattr(getattr(getattr(sb, "trial", None), "sbx", None), "con", None) if sb else None
    sread = getattr(sb, "read_con", None) if sb else None
    runner = getattr(getattr(sb, "trial", None), "runner", None) if sb else None
    snap = s.get("snapshot") or out.get("snapshot") or "-"
    lines = []
    if name in ("detect", "build_context") and read is not None:
        lines.append(f"snowflake: {_who(read)} · read-only: run archive (RUN_LOG / RUN_ARCHIVE), vitals, snapshot {snap}")
    elif name == "plan_repair" and read is not None and getattr(c.get("schema"), "calls", None):
        lines.append(f"snowflake: {_who(read)} · read-only: describe_table on snapshot {snap} (INFORMATION_SCHEMA)")
    elif name == "policy_gate" and read is not None and any(
            st.get("action") == "rename_column" for st in (s.get("repair") or {}).get("steps") or []):
        lines.append(f"snowflake: {_who(read)} · read-only: parent columns for rename_column on {snap}")
    elif name == "sandbox_create" and (out.get("trial") or {}).get("sandbox"):
        lines.append(f"snowflake: {_who(sread)} · read-only: production checksums (SR_PROD), before the trial")
        lines.append(f"snowflake: {_who(sbx)} · CREATE_SANDBOX procedure: zero-copy clone of {snap}")
    elif name == "execute" and (out.get("trial") or {}).get("sandbox") and runner is not None:
        lines.append(f"snowflake: {_dbt_who(runner)} · dbt runs only in {(out.get('trial') or {}).get('sandbox')}")
    elif name == "verify" and (out.get("trial") or {}).get("sandbox"):
        clone = (out.get("trial") or {}).get("sandbox")
        lines.append(f"snowflake: {_who(sbx)} · reads the clone {clone} (rebuild times, row counts)")
        if runner is not None:
            lines.append(f"snowflake: {_dbt_who(runner)} · read-only dbt test over {clone}")
        lines.append(f"snowflake: {_who(sread)} · read-only: production checksums (SR_PROD) after, and {snap} counts")
    elif name == "sandbox_drop":
        t = (out.get("trials") or [{}])[-1]
        if t.get("dropped_at"):
            lines.append(f"snowflake: {_who(sbx)} · DROP_SANDBOX procedure: {t.get('sandbox')}")
    return lines


def _short(v, n=240) -> str:
    t = v if isinstance(v, str) else json.dumps(v, default=str, sort_keys=True)
    t = " ".join(str(t).split())
    return t if len(t) <= n else t[:n] + "…"


def _plan_lines(plan: dict) -> list:
    out = [f"english plan: {len(plan.get('english') or [])} bullet(s)"] if plan.get("english") else []
    out += [f"  {i}. {b}" for i, b in enumerate(plan.get("english") or [], 1)]
    out += [f"plan: made_by {plan.get('made_by')} · attempt {plan.get('attempt')} · repair_hash {plan.get('repair_hash')}"
           + (f" · model {plan['model']}" if plan.get("model") else "")
           + (f" · episode {plan['episode_id']}" if plan.get("episode_id") else "")
           + (f" · procedure {plan['procedure_id']}" if plan.get("procedure_id") else "")]
    for i, st in enumerate(plan.get("steps") or [], 1):
        pc = st.get("post_check") or {}
        out.append(f"  action {i}" + (f" (for plan step {st['bullet']})" if st.get("bullet") else "")
                   + f": {st.get('action')} {_short(st.get('params') or {})}"
                   + (f" · post-check {pc.get('check')}" if pc else "") + (f" · {_short(st['purpose'], 120)}"
                                                                          if st.get("purpose") else ""))
    if plan.get("cited"):
        out.append(f"  cited: {', '.join(map(str, plan['cited']))}")
    out += [f"  verify {i}. {v}" for i, v in enumerate(plan.get("verification") or [], 1)]
    if plan.get("sandbox_note"):
        out.append(f"  why not in the sandbox (Repair agent): {plan['sandbox_note']}")
    return out


def _describe(svc, name, s, out):
    c = svc._ctx.get(s.get("incident_id")) or {}
    ins, inc = c.get("inspection"), c.get("incident") or {}
    if name == "detect":
        yield f"archive {s.get('archive')} · health {out.get('health')}" + (f" · reason {_short(out['reason'])}"
                                                                         if out.get("reason") else "")
        if inc.get("incident_kind"):
            yield (f"incident kind {inc['incident_kind']} · root {inc.get('root_type')} {inc.get('root_node')}"
                   f" · test kind {inc.get('test_kind')} · signature {inc.get('signature_id')}"
                   f" · snapshot {out.get('snapshot')}")
        for sym in inc.get("symptoms") or []:
            yield f"  symptom: {_short(sym)}"
        checks = inc.get("vital_checks") or []
        if checks:
            bad = [ch for ch in checks if ch.get("status") == "ANOMALY"]
            yield f"vitals: {len(checks)} checked, {len(bad)} anomalous"
            for ch in bad:
                yield f"  anomaly: {_short(ch, 200)}"
    elif name == "build_context":
        ev = ins.evidence if ins else None
        if ev is not None:
            yield f"evidence bundle {ev.bundle_hash} · {len(ev.items)} item(s) · ~{ev.size_tokens} tokens" \
                  + (f" · omitted {', '.join(ev.omitted)}" if ev.omitted else "")
            for it in ev.items:
                yield f"  {it.evidence_id} [{it.kind}] {_short(it.source, 80)} · {len(it.content)} chars · " \
                      f"{_short(it.content, 160)}"
    elif name in ("diagnose", "validate_diagnosis"):
        d = out.get("diagnosis") or {}
        if name == "diagnose":
            yield (f"mode {d.get('mode')} · class {d.get('fault_class')} · root {d.get('root_node')}"
                   + (f" · rule {d['rule_id']}" if d.get("rule_id") else ""))
            yield f"cause: {_short(d.get('cause') or '-', 400)}"
            yield f"cited {d.get('cited_evidence') or []} · incident memory looked at {d.get('retrieved') or []}"
        else:
            yield "valid" if d.get("valid") else f"invalid: {d.get('invalid_reason')}"
    elif name == "plan_repair":
        if out.get("repair"):
            yield f"path {out.get('path') or s.get('path')}"
            yield from _plan_lines(out["repair"])
        else:
            yield f"no plan: {_short(out.get('reason') or 'the planner had no plan for this diagnosis')}"
    elif name == "policy_gate":
        p = out.get("policy") or {}
        yield f"{'ALLOWED' if p.get('allowed') else 'BLOCKED'} · repair_hash {p.get('repair_hash')}"
        for r in p.get("reasons") or []:
            yield f"  reason: {r}"
    elif name == "sandbox_create":
        t = out.get("trial") or {}
        if t.get("sandbox"):
            yield (f"clone {t['sandbox']} of {t.get('source_snapshot')} · created {t.get('created_at')} · query "
                   f"{t.get('create_query_id')} · production checksums recorded for {len(c.get('prod_before') or {})} "
                   "table(s)")
        else:
            yield f"no clone: {_short(out.get('reason') or '-')}"
    elif name == "execute":
        t = out.get("trial") or {}
        ctx = t.get("context") or {}
        if ctx:
            yield (f"context: {ctx.get('sandbox_db')} from {ctx.get('source_db')} · user {ctx.get('user') or '-'} · role "
                   f"{ctx.get('role') or '-'} · warehouse {ctx.get('warehouse') or '-'} · target {ctx.get('dbt_target')}")
            yield (f"  code version {ctx.get('code_version')} · incident code {ctx.get('incident_code_version')} · "
                   f"plan {ctx.get('patch_hash')} · budget {ctx.get('time_budget_s')}s · artifacts {ctx.get('artifact_path')}")
        pf = t.get("preflight") or []
        if pf:
            bad = [c for c in pf if not c["ok"]]
            yield f"preflight: {len(pf) - len(bad)}/{len(pf)} checks passed" + (
                "" if not bad else " · FAILED " + "; ".join(f"{c['check']} ({c['category']}): {c['detail']}" for c in bad[:3]))
        su = t.get("setup") or {}
        for cs in su.get("compiled") or []:
            yield (f"compiled step {cs['index']}: {cs['action']} → {cs['target']} · scope {cs['scope']}"
                   + (f" ({len(cs['downstream'])} downstream)" if cs.get("downstream") else "")
                   + (f" · {cs['materialized']}" if cs.get("materialized") else "")
                   + f" · dbt {' '.join(cs['args'])}"
                   + (f" · full refresh: {cs['full_refresh_reason']}" if cs.get("full_refresh") else ""))
        for p in su.get("compile_problems") or []:
            yield f"compile problem: {p}"
        if su.get("command"):
            yield (f"setup: views rebuilt in the clone ({su.get('command')}) · exit {su.get('exit')} · "
                   f"{su.get('views')} view(s) · failed {su.get('failed') or []}")
        if su.get("isolation"):
            iso = su["isolation"]
            yield ("isolation: ok (no view names another database; no started task)" if iso.get("ok") else
                   f"isolation: VIOLATION {iso.get('foreign_views') or ''} {iso.get('started_tasks') or ''} "
                   f"{iso.get('error') or ''}")
        if su.get("reproduce"):
            r = su["reproduce"]
            yield (f"fault before repair: {'reproduced' if r.get('reproduced') else 'NOT reproduced' if r.get('reproduced') is False else 'not checkable'}"
                   f" · {r.get('command') or r.get('reason')} · {r.get('status') or r.get('failed') or ''}")
        for k, d in (su.get("patches") or {}).items():
            yield f"patch for step {k}:"
            for ln in str(d).splitlines()[:30]:
                yield f"  | {ln}"
        for st in t.get("steps") or []:
            yield (f"step {st.get('index')}: {st.get('action')} · ok {st.get('ok')} · post-check {st.get('check')} "
                   f"passed {st.get('check_passed')} (expected {_short(st.get('expected'), 80)}; observed "
                   f"{_short(st.get('observed'), 120)})" + (f" · error {_short(st['error'])}" if st.get("error") else ""))
            yield f"  ran: {_short(st.get('rendered'), 200)} · queries {st.get('query_ids') or []}"
        if t.get("failure"):
            f = t["failure"]
            yield f"failure ({f.get('category') or 'uncategorised'}): {_short(f, 300)}"
    elif name == "verify":
        t = out.get("trial") or {}
        yield f"verdict {t.get('verdict') or out.get('verdict')}"
        for k, v in sorted((t.get("checks") or {}).items()):
            yield f"  {k}: {_short(v, 300)}"
        if out.get("reason"):
            yield f"reason: {_short(out['reason'])}"
    elif name == "sandbox_drop":
        t = (out.get("trials") or [{}])[-1]
        state = ("kept for review (dropped after approve / reject)" if t.get("kept_for_review")
                 else f"dropped at {t['dropped_at']}" if t.get("dropped_at")
                 else f"drop failed: {t['drop_error']}" if t.get("drop_error") else "no clone")
        yield f"clone {t.get('sandbox') or '-'}: {state}" + (f" · oracle error {t['oracle_error']}"
                                                           if t.get("oracle_error") else "")
    elif name == "failure_report":
        yield f"failure: {_short(out.get('failure'), 300)} · next attempt {out.get('attempt')} (adapt)"
    elif name == "build_card":
        u = c.get("usage").totals() if c.get("usage") else {}
        yield f"card {out.get('card_path')} · status {out.get('status')}"
        yield (f"model usage: {u.get('calls', 0)} call(s) · {u.get('input_tokens', 0)} in / "
               f"{u.get('output_tokens', 0)} out tokens · {u.get('seconds', 0)}s")


def build_source(host: str, root: Optional[str | Path] = None) -> RunSource:
    if host == "local":
        from saferesolve.detect.archive import LocalSource
        return LocalSource(root or LocalSettings().archive_root)
    if host == "snowflake":
        from saferesolve.detect.snowflake_runs import SnowflakeSource   # lazy: SDK only when needed
        return SnowflakeSource.connect()
    raise ValueError(f"unknown host: {host}")
