"""Score the evaluation runs against the ground truth (evaluation plan, sections 2.1 and 2.3).

    python evaluation/score_sr1.py                                    # held-out incidents, every condition found
    python evaluation/score_sr1.py --split dev                        # the dev incidents (pilot runs)
    python evaluation/score_sr1.py --split all                        # dev and held-out together

Run it in the builder container, the only one that can see the labels:

    docker compose --env-file compose.env run --rm builder python evaluation/score_sr1.py

Inputs:  eval/<split>/<condition>/<seed>/runs.jsonl (+ manifest.json) and .ground_truth/benchmark/labels.yml.
Outputs (default eval/<split>/report/): <out>/outcomes.csv (one line per run, with the expected diagnosis), <out>/metrics.json,
<out>/report.md (with a table of each run's diagnosis against the expected one).

Each run gets one outcome (correct_close, false_alarm, missed_incident, wrong_diagnosis, correct_diagnosis_good_plan,
correct_diagnosis_wrong_plan, correct_escalation, unneeded_escalation, run_error) and, when it failed, the first
component that failed. A "success" is correct_close, correct_diagnosis_good_plan or correct_escalation. Conditions are
compared with A on the same incident and seed (wins, losses, ties and a bootstrap interval).

The label file is read through label_from(): see docs/scoring.md for the fields it accepts.
"""
import argparse
import csv
import json
import random
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SUCCESS = ("correct_close", "correct_diagnosis_good_plan", "correct_escalation")
OUTCOMES = ("correct_close", "false_alarm", "missed_incident", "wrong_diagnosis", "correct_diagnosis_good_plan",
            "correct_diagnosis_wrong_plan", "correct_escalation", "unneeded_escalation",
            "correct_diagnosis_plan_unscored", "correct_diagnosis_escalated_unscored", "run_error")
CHECK_ACTIONS = {"run_tests", "profile_batch"}                 # read-only check steps: never the fix itself
CLEAN_WORDS = {"none", "clean", "healthy", "no_fault", "pass"}      # a missing class is never read as clean


# ---- labels ---------------------------------------------------------------------------------------------------
def incident_key(name) -> str:
    """SFB_05, SFBENCH_05, sfbench_5 or SFBENCH_05__<time>__FAIL -> SFBENCH_05."""
    m = re.search(r"(?i)SFB(?:ENCH)?_?0*(\d+)", str(name or ""))
    return f"SFBENCH_{int(m.group(1)):02d}" if m else str(name or "").split("__")[0].upper()


def short(node) -> str:
    """The comparable name of a node or table: model.p.fct_orders, core.fct_orders and FCT_ORDERS -> fct_orders."""
    return str(node or "").strip().strip('"').split(".")[-1].lower()


def _first(rec: dict, *names):
    for n in names:
        if n in rec and rec[n] not in (None, ""):
            return rec[n]
    return None


def _as_list(v) -> list:
    if v is None:
        return []
    if isinstance(v, str):
        return [x.strip() for x in re.split(r"[,;]", v) if x.strip()]
    if isinstance(v, dict):
        return [str(v.get("action") or v.get("name") or "")] if (v.get("action") or v.get("name")) else []
    return [a for x in v for a in _as_list(x)]


def label_from(rec: dict) -> dict:
    """One label record -> {clean, fault_class, roots, actions, needs_person}. Field names vary between label files,
    so several common names are accepted for each fact."""
    cls = _first(rec, "fault_class", "expected_class", "class", "fault_type", "category")
    clean_flag = _first(rec, "clean", "is_clean", "healthy", "expected_healthy")
    health = str(_first(rec, "expected_health", "health") or "").upper()
    clean = bool(clean_flag) if clean_flag is not None else (health == "HEALTHY" or (cls is not None and str(cls).lower() in CLEAN_WORDS))
    roots = _as_list(_first(rec, "root_node", "expected_root", "root", "root_nodes", "expected_roots", "table", "model"))
    raw_actions = _first(rec, "acceptable_actions", "expected_actions", "fix_actions", "actions", "expected_fix", "fix")
    actions = _as_list(raw_actions)
    outcome = str(_first(rec, "expected_outcome", "expected_path", "resolution") or "").lower()
    person = _first(rec, "needs_person", "escalate", "expected_escalation", "human_fix")
    needs_person = bool(person) if person is not None else ("escalat" in outcome or "person" in outcome
                                                            or (not actions and not clean))
    cause = label_cause(rec)
    return {"clean": clean, "fault_class": None if clean else str(cls or "").upper() or None,
            "roots": [short(r) for r in roots], "actions": [a for a in actions if a], "needs_person": needs_person,
            "cause": " ".join(str(cause).split()) if isinstance(cause, (str, int, float)) else "",
            "planted": planted_change(rec),
            # whether the label says how the fault should be handled (a fix or a person); demo labels do not
            "plan_labelled": raw_actions is not None or person is not None or bool(outcome)}


CAUSE_NAMES = ("cause", "expected_cause", "root_cause", "description", "summary", "explanation", "fault", "note",
               "what", "details", "reason", "story")
CAUSE_FIELD = None                                 # --cause-field: an exact (dotted) field name, e.g. fault.description


def label_cause(rec: dict):
    """The label's description of the fault: the --cause-field path when given; otherwise the first known name at the
    top level, or one level down inside a nested block (e.g. fault: {description: ...})."""
    if CAUSE_FIELD:
        v = rec
        for part in CAUSE_FIELD.split("."):
            v = v.get(part) if isinstance(v, dict) else None
        return v if isinstance(v, (str, int, float)) else None
    v = _first(rec, *CAUSE_NAMES)
    if isinstance(v, (str, int, float)) and " " in str(v).strip():     # a one-word value is an id, not a description
        return v
    for block in [v] + [x for x in rec.values() if isinstance(x, dict)]:
        if isinstance(block, dict):
            inner = _first(block, *CAUSE_NAMES)
            if isinstance(inner, (str, int, float)):
                return inner
    return None


def _flat(v) -> str:
    return " ".join(str(v).split())


def planted_change(rec: dict) -> str:
    """The planted fault itself, when the label carries its definition (the fault injector's fields): a code edit's
    file and find -> replace, a renamed or added column, a missing file, rows changed or duplicated. Looked for at the
    top level, one level down, or in a list of changes. "" when the label has none."""
    blocks = [rec] + [x for x in rec.values() if isinstance(x, dict)]
    for x in rec.values():
        if isinstance(x, list):
            blocks += [y for y in x if isinstance(y, dict)]
    out = []
    for b in blocks:
        kind = str(b.get("kind") or b.get("type") or b.get("fault_kind") or "").strip()
        where = b.get("file") or b.get("table") or ""
        if b.get("find") is not None and b.get("replace") is not None:
            out.append(f"{kind or 'code_edit'}{' in ' + str(where) if where else ''}: "
                       f"`{_flat(b['find'])}` -> `{_flat(b['replace'])}`")
        elif b.get("from") is not None and b.get("to") is not None:
            out.append(f"{kind or 'rename_column'}{' in ' + str(where) if where else ''}: "
                       f"`{_flat(b['from'])}` -> `{_flat(b['to'])}`")
        elif kind in ("add_column", "drop_file", "empty_batch", "skip_batch", "duplicate_rows", "batch_edit",
                      "db_lock"):
            extra = [f"{k}={_flat(b[k])}" for k in ("name", "value", "where", "set", "copies") if b.get(k) is not None]
            out.append(f"{kind}{' in ' + str(where) if where else ''}" + (f" ({', '.join(extra)})" if extra else ""))
    seen = []
    for o in out:
        if o not in seen:
            seen.append(o)
    return "; ".join(seen)


def field_names(path: Path) -> list:
    """The label file's field names and nested field names (e.g. fault.description), never their values."""
    import yaml
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    if isinstance(raw, dict):
        for k in ("incidents", "labels", "benchmark", "items"):
            if isinstance(raw.get(k), (dict, list)):
                raw = raw[k]
                break
    recs = list(raw.values()) if isinstance(raw, dict) else list(raw) if isinstance(raw, list) else []
    names = set()

    def walk(d, prefix=""):
        for k, v in d.items():
            names.add(f"{prefix}{k}  ({type(v).__name__})")
            if isinstance(v, dict):
                walk(v, f"{prefix}{k}.")
    for r in recs:
        if isinstance(r, dict):
            walk(r)
    return sorted(names)


_REF_FIELDS = ("fault", "fault_id", "fault_file", "fault_ref", "fault_name", "inject", "injected", "source_fault",
               "id", "file", "spec")
_INC_FIELDS = ("incident", "incident_id", "pipeline", "run", "archive", "benchmark_id", "bench")


def load_faults(folder: Path) -> list:
    """[(names, record)] for every fault file (*.yml, *.yaml) under folder; names are the lowercase ids it can be
    referred to by (file name, its id field) and the incidents it names."""
    import yaml
    out = []
    if not folder.is_dir():
        return out
    for f in sorted(list(folder.rglob("*.yml")) + list(folder.rglob("*.yaml"))):
        try:
            rec = yaml.safe_load(f.read_text(encoding="utf-8"))
        except Exception:
            continue
        if not isinstance(rec, dict):
            continue
        names = {f.stem.lower(), f.name.lower()}
        for k in ("id", "fault_id", "name"):
            if isinstance(rec.get(k), str):
                names.add(rec[k].strip().lower())
        for k in _INC_FIELDS:
            vals = rec.get(k)
            for v in (vals if isinstance(vals, list) else [vals]):
                if isinstance(v, str) and v.strip():
                    names.add("inc:" + incident_key(v))
        out.append((names, rec))
    return out


def load_fault_map(folder: Path, skip: tuple = ()) -> dict:
    """{SFBENCH_nn: fault id} from the incident lists the incident builders write next to the labels (for example an
    index.yml of {incidents: {SFBENCH_nn: {fault: ...}}} or a runs.jsonl of {id, fault}). Any yml, json or jsonl file
    under folder is read, except the fault files and the label file."""
    import json
    import yaml
    out = {}

    def take(key, rec):
        if isinstance(rec, dict) and isinstance(rec.get("fault"), str) and rec["fault"].strip():
            k = key or _first(rec, "id", "incident", "incident_id", "pipeline", "name", "run", "archive")
            if isinstance(k, str) and re.search(r"(?i)SFB", k):
                out.setdefault(incident_key(k), rec["fault"].strip())

    if not folder.is_dir():
        return out
    for f in sorted(folder.rglob("*")):
        if not f.is_file() or f.suffix.lower() not in (".yml", ".yaml", ".json", ".jsonl") or f.resolve() in skip:
            continue
        if "faults" in [x.lower() for x in f.relative_to(folder).parts[:-1]]:
            continue
        try:
            text = f.read_text(encoding="utf-8")
            if f.suffix.lower() == ".jsonl":
                data = [json.loads(ln) for ln in text.splitlines() if ln.strip()]
            elif f.suffix.lower() == ".json":
                data = json.loads(text)
            else:
                data = yaml.safe_load(text)
        except Exception:
            continue
        if isinstance(data, dict) and isinstance(data.get("incidents"), dict):
            data = data["incidents"]
        if isinstance(data, dict):
            for k, v in data.items():
                take(k if isinstance(k, str) else None, v)
        elif isinstance(data, list):
            for v in data:
                take(None, v)
    return out


def match_fault(label_rec: dict, inc: str, faults: list):
    """The fault file a label refers to: by a reference field (its id or file name), else by the incident it names."""
    refs = set()
    for k in _REF_FIELDS:
        v = label_rec.get(k)
        if isinstance(v, str) and v.strip():
            refs |= {v.strip().lower(), Path(v.strip()).stem.lower(), Path(v.strip()).name.lower()}
        elif isinstance(v, dict):
            for kk in ("id", "fault_id", "file", "name"):
                if isinstance(v.get(kk), str):
                    refs |= {v[kk].strip().lower(), Path(v[kk].strip()).stem.lower()}
    for names, rec in faults:
        if refs & names:
            return rec
    for names, rec in faults:
        if "inc:" + inc in names:
            return rec
    return None


def load_labels(path: Path) -> dict:
    """{SFBENCH_nn: label}. Accepts a mapping keyed by incident, a list of records, or either under a top-level key."""
    import yaml
    if not path.is_file():
        sys.exit(f"error: label file not found: {path} (run this in the builder container)")
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    if isinstance(raw, dict):
        for k in ("incidents", "labels", "benchmark", "items"):
            if isinstance(raw.get(k), (dict, list)):
                raw = raw[k]
                break
    recs = []
    if isinstance(raw, dict):
        recs = [(k, v) for k, v in raw.items() if isinstance(v, dict)]
    elif isinstance(raw, list):
        recs = [(_first(r, "incident", "incident_id", "id", "pipeline", "name", "run"), r) for r in raw
                if isinstance(r, dict)]
    labels = {incident_key(k): label_from(v) for k, v in recs if k}
    if not labels:
        sys.exit(f"error: no incident labels could be read from {path}")
    # The planted fault is often defined in its own file (the fault injector's YAML) that the label only names:
    # read it from the faults folder beside the label file and take the planted change (and description) from there.
    faults = load_faults(path.parent / "faults")
    fault_map = load_fault_map(path.parent, skip=(path.resolve(),)) if faults else {}
    if faults:
        for k, v in recs:
            if not k:
                continue
            lab = labels[incident_key(k)]
            mapped = fault_map.get(incident_key(k))
            fault = match_fault(dict(v, fault=mapped) if mapped and not v.get("fault") else v, incident_key(k), faults)
            if fault is not None:
                lab["planted"] = lab.get("planted") or planted_change(fault)
                if " " not in (lab.get("cause") or ""):      # empty, or only the fault's id: use the file's text
                    c = label_cause(fault)
                    lab["cause"] = _flat(c) if isinstance(c, (str, int, float)) else ""
    faults = [k for k, v in labels.items() if not v["clean"]]
    if faults and not any(labels[k]["fault_class"] for k in faults):
        keys = sorted({kk for _, v in recs for kk in v})          # field names only, never values
        sys.exit(f"error: no fault class found in {path}; its fields are: {', '.join(keys)}. Add the name to "
                 "label_from() (docs/scoring.md).")
    return labels


# ---- one run --------------------------------------------------------------------------------------------------
def score_run(row: dict, lab: dict) -> tuple:
    """(outcome, failed component or "") for one runs.jsonl row against its label."""
    if row.get("error"):
        return "run_error", "infrastructure"
    status = row.get("status") or ""
    flagged = status != "closed_healthy"
    if lab["clean"]:
        return ("false_alarm", "detect") if flagged else ("correct_close", "")
    if not flagged:
        return "missed_incident", "detect"
    cls_ok = (row.get("fault_class") or "").upper() == lab["fault_class"]
    root_ok = not lab["roots"] or short(row.get("root_node")) in lab["roots"]
    if not (cls_ok and root_ok):
        return "wrong_diagnosis", "diagnosis"
    fixes = [a for a in (row.get("plan_actions") or []) if a not in CHECK_ACTIONS]
    if not lab.get("plan_labelled", True):             # the label does not say how to handle it: the plan is not judged
        return ("correct_diagnosis_plan_unscored" if status == "awaiting_human"
                else "correct_diagnosis_escalated_unscored"), ""
    if status == "awaiting_human":
        good = bool(fixes) and bool(lab["actions"]) and set(fixes) <= set(lab["actions"])
        return ("correct_diagnosis_good_plan", "") if good else ("correct_diagnosis_wrong_plan", "repair")
    if lab["needs_person"]:
        return "correct_escalation", ""
    return "unneeded_escalation", stop_component(row)


def stop_component(row: dict) -> str:
    """Why a correctly diagnosed incident escalated, from the row's own fields."""
    if row.get("diag_valid") is False:
        return "validator"
    sts = row.get("inv_statuses") or []
    if row.get("inv_ran") and "not_confirmed" in sts and not row.get("inv_confirmed"):
        return "investigation"
    if row.get("budget_stop"):
        return "budget"
    if row.get("gate_allowed") is False:
        return "gate" if row.get("plan_actions") else "repair"
    return "repair"


# ---- reading the runs -----------------------------------------------------------------------------------------
def read_runs(eval_dir: Path, wanted: set, split: str = "all") -> list:
    """Rows of eval/<split>/<condition>/<seed>/runs.jsonl; split "all" reads the dev and held-out folders."""
    rows = []
    folders = ["dev", "heldout"] if split == "all" else [split]           # "custom": runs of chosen incidents
    files = [f for s in folders for f in sorted((eval_dir / s).glob("*/*/runs.jsonl"))]
    for f in files:
        cond, seed = f.parent.parent.name, f.parent.name
        for line in f.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            r = json.loads(line)
            r["incident"] = incident_key(r.get("incident"))
            if wanted and r["incident"] not in wanted:
                continue
            r["condition"], r["seed"] = str(r.get("condition") or cond), str(r.get("seed") or seed)
            rows.append(r)
    return rows


def split_list(split: str) -> set:
    if split in ("all", "custom"):
        return set()
    p = ROOT / "evaluation" / f"{split}.txt"
    if not p.is_file():
        sys.exit(f"error: {p} is missing")
    return {incident_key(ln.split("#")[0].strip()) for ln in p.read_text(encoding="utf-8").splitlines()
            if ln.split("#")[0].strip()}


# ---- metrics --------------------------------------------------------------------------------------------------
def ratio(a, b):
    return round(a / b, 3) if b else None


def metrics(rows: list, labels: dict) -> dict:
    ok = [r for r in rows if r["outcome"] != "run_error"]
    faults = [r for r in ok if not labels[r["incident"]]["clean"]]
    clean = [r for r in ok if labels[r["incident"]]["clean"]]
    tp = sum(r.get("status") != "closed_healthy" for r in faults)
    fp = sum(r.get("status") != "closed_healthy" for r in clean)
    diag = [r for r in faults if r.get("status") != "closed_healthy"]
    cls_ok = sum((r.get("fault_class") or "").upper() == labels[r["incident"]]["fault_class"] for r in faults)
    root_ok = sum(not labels[r["incident"]]["roots"] or short(r.get("root_node")) in labels[r["incident"]]["roots"]
                  for r in faults if (r.get("fault_class") or "").upper() == labels[r["incident"]]["fault_class"])
    fixable = [r for r in faults if not labels[r["incident"]]["needs_person"]]
    groups = defaultdict(set)
    for r in ok:
        groups[r["incident"]].add((r.get("fault_class"), short(r.get("root_node")), r["outcome"]))
    seeds = defaultdict(set)
    for r in ok:
        seeds[r["incident"]].add(r["seed"])
    multi = [k for k in groups if len(seeds[k]) > 1]
    n = len(ok) or 1
    return {
        "runs": len(rows), "run_errors": len(rows) - len(ok), "incidents": len({r["incident"] for r in ok}),
        "success_rate": ratio(sum(r["outcome"] in SUCCESS for r in ok), len(ok)),
        "detection_precision": ratio(tp, tp + fp), "detection_recall": ratio(tp, len(faults)),
        "class_accuracy": ratio(cls_ok, len(faults)),
        "root_accuracy": ratio(root_ok, len(faults)),
        "plan_acceptability": ratio(sum(r["outcome"] == "correct_diagnosis_good_plan" for r in fixable), len(fixable)),
        "consistency": ratio(sum(len(groups[k]) == 1 for k in multi), len(multi)),
        "outcomes": {o: c for o, c in Counter(r["outcome"] for r in rows).most_common()},
        "failed_component": dict(Counter(r["component"] for r in rows if r["component"]).most_common()),
        "gate_blocks": sum(r.get("gate_allowed") is False for r in ok),
        "budget_stops": sum(bool(r.get("budget_stop")) for r in ok),
        "avg_tokens": round(sum((r.get("tokens_in") or 0) + (r.get("tokens_out") or 0) for r in ok) / n),
        "avg_model_seconds": round(sum(r.get("model_seconds") or 0 for r in ok) / n, 1),
        "avg_wall_seconds": round(sum(r.get("wall_seconds") or 0 for r in ok) / n, 1),
        "diagnosed": len(diag),
    }


def baseline(labels: dict, incidents: set) -> dict:
    """Always escalate: every fault escalates, every clean day is a false alarm."""
    outs = Counter()
    for k in incidents:
        lab = labels[k]
        outs["false_alarm" if lab["clean"] else "correct_escalation" if lab["needs_person"] else "unneeded_escalation"] += 1
    return {"success_rate": ratio(outs["correct_escalation"], sum(outs.values())), "outcomes": dict(outs)}


def paired(rows: list, ref: str, other: str, reps: int = 2000) -> dict:
    """Same incident and seed in both conditions: wins, losses, ties of `other` against `ref`, and a bootstrap
    95% interval of the change in success rate."""
    a = {(r["incident"], r["seed"]): r["outcome"] in SUCCESS for r in rows if r["condition"] == ref and r["outcome"] != "run_error"}
    b = {(r["incident"], r["seed"]): r["outcome"] in SUCCESS for r in rows if r["condition"] == other and r["outcome"] != "run_error"}
    keys = sorted(set(a) & set(b))
    if not keys:
        return {"pairs": 0}
    d = [int(b[k]) - int(a[k]) for k in keys]
    rng, means = random.Random(42), []
    for _ in range(reps):
        s = [d[rng.randrange(len(d))] for _ in d]
        means.append(sum(s) / len(s))
    means.sort()
    return {"pairs": len(keys), "wins": d.count(1), "losses": d.count(-1), "ties": d.count(0),
            "delta_success": round(sum(d) / len(d), 3),
            "ci95": [round(means[int(0.025 * reps)], 3), round(means[int(0.975 * reps) - 1], 3)]}


# ---- report ---------------------------------------------------------------------------------------------------
def expected_text(lab: dict) -> str:
    if lab is None:
        return "no label"
    if lab["clean"]:
        return "clean day"
    root = " or ".join(lab["roots"]) or "any root"
    return f"{lab['fault_class'] or '?'} · {root}"


def got_text(r: dict) -> str:
    if r.get("error"):
        return "run error"
    if r.get("status") == "closed_healthy":
        return "closed healthy"
    return f"{(r.get('fault_class') or '?').upper()} · {short(r.get('root_node')) or '?'}"


def diagnoses(rows: list, labels: dict) -> list:
    """Per run: SafeResolve's diagnosis next to the expected one, for the score card."""
    out = []
    for r in sorted(rows, key=lambda r: (r["incident"], r["condition"] != "A", r["condition"], r["seed"])):
        lab = labels.get(r["incident"])
        out.append({"incident": r["incident"], "condition": r["condition"], "seed": r["seed"],
                    "safe_resolve": got_text(r), "expected": expected_text(lab), "outcome": r["outcome"],
                    "plan": [a for a in (r.get("plan_actions") or [])],
                    "expected_actions": (lab or {}).get("actions") or [],
                    "cause": " ".join(str(r.get("cause") or "").split())[:400],
                    "expected_cause": (lab or {}).get("cause") or "",
                    "planted": (lab or {}).get("planted") or ""})
    return out


def pct(v):
    return "–" if v is None else f"{v * 100:.0f}%"


def report_md(result: dict, split: str) -> str:
    conds = result["conditions"]
    lines = [f"# Evaluation results ({split} incidents)", "",
             "| Condition | Runs | Success | Class acc. | Root acc. | Plan accept. | Det. recall | Det. precision | "
             "Consistency | Tokens | Wall s |", "|---|---|---|---|---|---|---|---|---|---|---|"]
    for c, m in conds.items():
        lines.append(f"| {c} | {m['runs']} | {pct(m['success_rate'])} | {pct(m['class_accuracy'])} | "
                     f"{pct(m['root_accuracy'])} | {pct(m['plan_acceptability'])} | {pct(m['detection_recall'])} | "
                     f"{pct(m['detection_precision'])} | {pct(m['consistency'])} | {m['avg_tokens']} | "
                     f"{m['avg_wall_seconds']} |")
    lines.append(f"| always-escalate | – | {pct(result['baseline']['success_rate'])} | – | – | – | – | – | – | – | – |")
    gt = {}
    for d in result.get("diagnoses") or []:
        gt.setdefault(d["incident"], d)
    if gt:
        lines += ["", "## Ground truth per incident", "",
                  "| Incident | Expected (class · root) | Planted change | Description |", "|---|---|---|---|"]
        for inc, d in gt.items():
            lines.append(f"| {inc} | {d['expected']} | {(d.get('planted') or '–').replace('|', '/')} | "
                         f"{(d.get('expected_cause') or '–').replace('|', '/')} |")
    lines += ["", "## Outcome mix", "", "| Condition | " + " | ".join(OUTCOMES) + " |",
              "|---" * (len(OUTCOMES) + 1) + "|"]
    for c, m in conds.items():
        lines.append(f"| {c} | " + " | ".join(str(m["outcomes"].get(o, 0)) for o in OUTCOMES) + " |")
    lines += ["", "## Against condition A (same incident and seed)", "",
              "| Comparison | Pairs | Wins | Losses | Ties | Δ success | 95% interval |", "|---|---|---|---|---|---|---|"]
    for name, p in result["paired"].items():
        if p.get("pairs"):
            lines.append(f"| {name} | {p['pairs']} | {p['wins']} | {p['losses']} | {p['ties']} | "
                         f"{p['delta_success']:+.3f} | {p['ci95'][0]:+.3f} to {p['ci95'][1]:+.3f} |")
    lines += ["", "## First component that failed", "", "| Condition | Component counts |", "|---|---|"]
    for c, m in conds.items():
        lines.append(f"| {c} | " + (", ".join(f"{k} {v}" for k, v in m["failed_component"].items()) or "none") + " |")
    lines += ["", "## Diagnoses: SafeResolve against the expected answer", "",
              "| Incident | Condition | Seed | SafeResolve (class · root) | Expected (class · root) | Plan | Outcome |",
              "|---|---|---|---|---|---|---|"]
    for d in result["diagnoses"]:
        lines.append(f"| {d['incident']} | {d['condition']} | {d['seed']} | {d['safe_resolve']} | {d['expected']} | "
                     f"{' '.join(d['plan']) or '–'} | {d['outcome']} |")
    lines += ["", "## Causes: SafeResolve's diagnosis against the ground truth", ""]
    by_inc = {}
    for d in result["diagnoses"]:
        by_inc.setdefault(d["incident"], []).append(d)
    for inc, ds in by_inc.items():
        lines += [f"### {inc}", "", f"- **Ground truth:** {ds[0]['expected']}"
                  + (f": {ds[0]['expected_cause']}" if ds[0].get("expected_cause") else "")]
        if ds[0].get("planted"):
            lines.append(f"- **Planted change:** {ds[0]['planted']}")
        for d in ds:
            text = d["cause"] or ("closed healthy" if d["safe_resolve"] == "closed healthy" else "no cause given")
            lines.append(f"- **{d['condition']} · seed {d['seed']}** ({d['outcome']}): {d['safe_resolve']}: {text}")
        lines.append("")
    lines += [f"Code versions: {', '.join(result['git'])}. With few incidents these are counts, not significance "
                  "tests."]
    return "\n".join(lines) + "\n"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python evaluation/score_sr1.py")
    ap.add_argument("--eval-dir", default=str(ROOT / "eval"))
    ap.add_argument("--labels", default=str(ROOT / ".ground_truth" / "benchmark" / "labels.yml"))
    ap.add_argument("--split", choices=("heldout", "dev", "all", "custom"), default="heldout",
                    help="custom = the runs started for chosen incidents (eval/custom/)")
    ap.add_argument("--out", default="")
    ap.add_argument("--fields", action="store_true",
                    help="print the label file's field names (never values) and stop")
    ap.add_argument("--cause-field", default="",
                    help="the label field that holds the fault description, e.g. description or fault.summary")
    a = ap.parse_args(argv)
    global CAUSE_FIELD
    CAUSE_FIELD = a.cause_field or None
    if a.fields:
        p = Path(a.labels)
        if not p.is_file():
            sys.exit(f"error: label file not found: {p}")
        print("label fields (names and types only):")
        for n in field_names(p):
            print("  " + n)
        faults = load_faults(p.parent / "faults")
        print(f"fault files found beside it: {len(faults)}")
        linked = load_fault_map(p.parent, skip=(p.resolve(),))
        print(f"incidents linked to a fault file by an incident list: {len(linked)}")
        if faults:
            names = set()

            def walk(d, prefix=""):
                for k, v in d.items():
                    names.add(f"{prefix}{k}  ({type(v).__name__})")
                    if isinstance(v, dict):
                        walk(v, f"{prefix}{k}.")
            for _, rec in faults:
                walk(rec)
            print("fault file fields (names and types only):")
            for n in sorted(names):
                print("  " + n)
        return 0
    labels = load_labels(Path(a.labels))
    rows = read_runs(Path(a.eval_dir), split_list(a.split), a.split)
    rows = [r for r in rows if r["incident"] in labels] + [
        dict(r, outcome="run_error", component="no label") for r in rows if r["incident"] not in labels]
    if not rows:
        sys.exit(f"error: no runs for the {a.split} incidents under {a.eval_dir}")
    for r in rows:
        if "outcome" not in r:
            r["outcome"], r["component"] = score_run(r, labels[r["incident"]])
    scored = [r for r in rows if r["incident"] in labels]
    conds = sorted({r["condition"] for r in rows}, key=lambda c: (c != "A", c))
    result = {"split": a.split,
              "conditions": {c: metrics([r for r in scored if r["condition"] == c], labels) for c in conds},
              "baseline": baseline(labels, {r["incident"] for r in scored}),
              "paired": {f"{c} vs A": paired(scored, "A", c) for c in conds if c != "A"},
              "git": sorted({str(r.get("git") or "?") for r in rows}),
              "diagnoses": diagnoses(rows, labels)}
    out = Path(a.out or (Path(a.eval_dir) / "report_all" if a.split == "all" else Path(a.eval_dir) / a.split / "report"))
    out.mkdir(parents=True, exist_ok=True)
    with (out / "outcomes.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["condition", "seed", "incident", "outcome", "failed_component", "status", "fault_class",
                    "root_node", "expected_class", "expected_root", "plan_actions", "expected_actions", "cause",
                    "expected_cause", "planted_change"])
        for r in sorted(rows, key=lambda r: (r["condition"], r["seed"], r["incident"])):
            lab = labels.get(r["incident"]) or {}
            w.writerow([r["condition"], r["seed"], r["incident"], r["outcome"], r.get("component", ""),
                        r.get("status"), r.get("fault_class"), r.get("root_node"),
                        "clean" if lab.get("clean") else lab.get("fault_class") or "", " or ".join(lab.get("roots") or []),
                        " ".join(r.get("plan_actions") or []), " ".join(lab.get("actions") or []),
                        " ".join(str(r.get("cause") or "").split()), lab.get("cause") or "", lab.get("planted") or ""])
    (out / "metrics.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    (out / "report.md").write_text(report_md(result, a.split), encoding="utf-8")
    print(f"scored {len(rows)} run(s) in {len(conds)} condition(s): {', '.join(conds)} -> {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
