"""Run one ablation condition with one seed over a list of benchmark incidents and gather one row per run.

    python evaluation/run_eval.py --condition A --seed 42                       # held-out list, Snowflake
    python evaluation/run_eval.py --condition B --seed 42                       # no investigation
    python evaluation/run_eval.py --condition D1 --seed 42                      # both models at temperature 0.0
    python evaluation/run_eval.py --condition A --seed 42 --split dev           # the pilot
    python evaluation/run_eval.py --condition A --seed 42 --incidents SFBENCH_05,SFBENCH_07
    python evaluation/run_eval.py --condition A --seed 42 --host local --root data/sf_bench/archive   # offline check

Each condition and seed gets its own folder, so no run can see or resume another (the incident id comes from the
archive name, so the same incident has the same id in every condition):

    eval/<split>/<condition>/<seed>/state/        checkpoints, incidents, logs, memory.db (empty at the start)
    eval/<split>/<condition>/<seed>/manifest.json the settings of this run (condition, seed, temperature, models, git)
    eval/<split>/<condition>/<seed>/runs.jsonl    one row per incident, gathered from the files the run wrote

<split> is dev or heldout (the incident list used), or custom for --incidents, so dev and held-out results never
mix.

Rerunning the same command resumes: incidents already in runs.jsonl are skipped. An error outside the graph
(Ollama or Snowflake unreachable) is retried once, resuming from the last checkpoint; model failures are results and
are never retried. This script never reads the ground truth: scoring is a separate step in the builder container.
"""
import argparse
import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# Each condition changes one thing against A (plan section 2.1).
CONDITIONS = {
    "A": {"label": "full system, cold memory", "temperature": 0.2, "investigation": True, "memory": "cold"},
    "B": {"label": "no investigation, cold memory", "temperature": 0.2, "investigation": False, "memory": "cold"},
    "D1": {"label": "temperature 0.0, cold memory", "temperature": 0.0, "investigation": True, "memory": "cold"},
    "D2": {"label": "temperature 0.7, cold memory", "temperature": 0.7, "investigation": True, "memory": "cold"},
}
SPLITS = {"heldout": ROOT / "evaluation" / "heldout.txt", "dev": ROOT / "evaluation" / "dev.txt"}


def read_list(path: Path) -> list:
    if not path.is_file():
        sys.exit(f"error: {path} is missing: write one archive prefix per line (e.g. SFBENCH_05)")
    names = [ln.split("#")[0].strip() for ln in path.read_text(encoding="utf-8").splitlines()]
    return [n for n in names if n]


def git_hash() -> str:
    if os.environ.get("SR_GIT_HASH"):                         # set by scripts/run_eval_A.ps1 on the host
        return os.environ["SR_GIT_HASH"] + ("+dirty" if os.environ.get("SR_GIT_DIRTY") == "1" else "")
    head = ROOT / ".git" / "HEAD"
    try:
        ref = head.read_text().strip()
        if ref.startswith("ref: "):
            return (ROOT / ".git" / ref[5:]).read_text().strip()[:12] + "?"
        return ref[:12] + "?"
    except OSError:
        return "unknown"


def load(folder: Path, name: str):
    p = folder / name
    try:
        return json.loads(p.read_text(encoding="utf-8")) if p.is_file() else None
    except ValueError:
        return None


def gather(folder: Path, out: dict) -> dict:
    """The evaluation points of one finished run, from the files it wrote (plan section 'how points are collected')."""
    card, diag = load(folder, "card.json") or {}, load(folder, "diagnosis.json") or {}
    health, inv = load(folder, "health.json") or {}, load(folder, "investigation.json") or {}
    usage = load(folder, "usage.json") or card.get("usage") or {}
    trials = card.get("trials") or out.get("trials") or []
    plan = (trials[-1].get("plan") if trials else None) or {}
    policies = sorted(folder.glob("policy_*.json"))
    policy = load(folder, policies[-1].name) if policies else (card.get("policy") or {})
    hyps = inv.get("hypotheses") or []
    rank = inv.get("confirmed_rank")
    confirmed = next((h for h in hyps if h.get("rank") == rank), None) if rank is not None else None
    nodes, node_ms = [], {}
    trace = folder / "trace.jsonl"
    if trace.is_file():
        for line in trace.read_text(encoding="utf-8").splitlines():
            try:
                span = json.loads(line)
            except ValueError:
                continue
            if span.get("kind") == "node":
                nodes.append(span["name"])
                node_ms[span["name"]] = round(node_ms.get(span["name"], 0) + (span.get("duration_ms") or 0))
    return {
        "health": health.get("health"), "health_kind": health.get("kind"),
        "status": out.get("status") or card.get("status"), "verdict": out.get("verdict") or card.get("verdict"),
        "reason": out.get("reason") or card.get("reason") or "",
        "fault_class": diag.get("fault_class"), "root_node": diag.get("root_node"), "cause": diag.get("cause"),
        "cited_evidence": diag.get("cited_evidence") or [], "diag_valid": diag.get("valid"),
        "diag_invalid_reason": diag.get("invalid_reason") or "",
        "inv_ran": bool(inv), "inv_confirmed": confirmed is not None,
        "inv_method": confirmed.get("method") if confirmed else None,
        "inv_statuses": [h.get("status") for h in hyps], "inv_clone": inv.get("clone") or "",
        "attempts": len(trials),
        "plan_actions": [s.get("action") for s in plan.get("steps") or []],
        "plan_steps": plan.get("steps") or [], "repair_hash": plan.get("repair_hash"),
        "gate_allowed": (policy or {}).get("allowed"), "gate_reasons": (policy or {}).get("reasons") or [],
        "budget_stop": (folder / "budget.json").is_file(),
        "memory_used": card.get("memory_used") or [],
        "reviewer_steps": len(card.get("reviewer_steps") or []) if isinstance(card.get("reviewer_steps"), list)
        else None,
        "path": nodes, "node_ms": node_ms,
        "calls": usage.get("calls"), "tokens_in": usage.get("input_tokens"), "tokens_out": usage.get("output_tokens"),
        "model_seconds": usage.get("seconds"),
    }


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python evaluation/run_eval.py")
    ap.add_argument("--condition", required=True, choices=sorted(CONDITIONS))
    ap.add_argument("--seed", type=int, required=True)
    ap.add_argument("--split", choices=sorted(SPLITS), default="heldout")
    ap.add_argument("--incidents", default="", help="comma-separated archive prefixes; overrides --split")
    ap.add_argument("--host", choices=("snowflake", "local"), default="snowflake")
    ap.add_argument("--root", default="", help="archive folder for --host local")
    ap.add_argument("--out", default=str(ROOT / "eval"))
    a = ap.parse_args(argv)
    cond = CONDITIONS[a.condition]
    names = [n.strip() for n in a.incidents.split(",") if n.strip()] or read_list(SPLITS[a.split])

    split_dir = "custom" if a.incidents else a.split
    run_dir = Path(a.out) / split_dir / a.condition / str(a.seed)
    state = run_dir / "state"
    # Before any saferesolve import: STATE_DIR, the seed and the temperature are read when the modules load.
    os.environ["SR_STATE_DIR"] = str(state)
    os.environ["SR_LLM_SEED"] = str(a.seed)
    os.environ["SR_LLM_TEMPERATURE"] = str(cond["temperature"])
    if not cond["investigation"]:
        for key in ("SR_SANDBOX_KEY_PATH", "SR_SANDBOX_CONNECTION"):
            os.environ.pop(key, None)

    from saferesolve.agent.models import load_config, repair_settings
    from saferesolve.agent.llm import ModelSettings
    from saferesolve.build_sr1 import build_graph_sr1
    from saferesolve.config import configure_logging, load_yaml
    from saferesolve.detect.service import incident_id
    from saferesolve.graph import open_checkpointer, run_incident
    from saferesolve.runlog import RunLog
    from saferesolve.services import build_source
    from saferesolve.store import TraceWriter
    import saferesolve.config as config
    config.STATE_DIR = state                          # also when saferesolve was imported before (tests)
    configure_logging(0)

    rows_path = run_dir / "runs.jsonl"
    done = set()
    if rows_path.is_file():
        done = {json.loads(ln)["incident"] for ln in rows_path.read_text(encoding="utf-8").splitlines() if ln.strip()}
    elif cond["memory"] == "cold" and (state / "memory.db").exists():
        sys.exit(f"error: {state / 'memory.db'} exists but this is a cold-memory run with no runs.jsonl yet; "
                 "remove the folder or pick another --out")
    state.mkdir(parents=True, exist_ok=True)

    cfg = load_config()
    cfg.setdefault("investigation", {})["enabled"] = cond["investigation"]
    harness = load_yaml("harness.yml") or {}
    main_s = ModelSettings.from_config(harness)
    rep_s = repair_settings(main_s, cfg)
    manifest = {"condition": a.condition, **cond, "seed": a.seed, "split": "custom" if a.incidents else a.split,
                "incidents": names, "host": a.host, "git": git_hash(),
                "models": {"main": main_s.model, "repair": rep_s.model},
                "settings": {"temperature": [main_s.temperature, rep_s.temperature], "seed": main_s.seed,
                             "num_ctx": main_s.num_ctx, "num_predict": main_s.num_predict},
                "budgets": harness.get("budgets") or {},
                "investigation_cfg": cfg.get("investigation") or {},
                "sandbox_key": bool(os.environ.get("SR_SANDBOX_KEY_PATH") or os.environ.get("SR_SANDBOX_CONNECTION")),
                "started": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    (run_dir / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    if cond["investigation"] and not manifest["sandbox_key"] and a.host == "snowflake":
        print("warning: investigation is on but no sandbox key is loaded: only CODE faults can be confirmed (by diff)")

    root = Path(a.root) if a.root else None
    src = build_source(a.host, root) if a.host == "local" else build_source(a.host)
    try:
        runs = sorted(r.archive for r in src.list_runs(500))
    finally:
        if hasattr(src, "close"):
            src.close()

    print(f"condition {a.condition} ({cond['label']}) · seed {a.seed} · {len(names)} incident(s) · {run_dir}")
    for n, name in enumerate(names, 1):
        if name in done:
            print(f"[{n}/{len(names)}] {name}: already in runs.jsonl, skipped")
            continue
        match = [r for r in runs if r.startswith(name + "__")]
        row = {"condition": a.condition, "seed": a.seed, "temperature": cond["temperature"],
               "investigation": cond["investigation"], "memory": cond["memory"], "git": manifest["git"],
               "incident": name}
        if not match:
            row.update(error=f"no run starts with {name}__")
            print(f"[{n}/{len(names)}] {name}: {row['error']}")
        else:
            archive = match[-1]
            inc = incident_id(archive)
            row.update(archive=archive, inc_id=inc)
            t0, out, errors = time.monotonic(), None, []
            for attempt in (1, 2):                    # 2 = one retry after an infrastructure error (resumes)
                try:
                    with RunLog(state / "logs", inc, archive=archive, host=a.host,
                                options=f"eval {a.condition} seed {a.seed}") as rl:
                        graph, _ = build_graph_sr1(a.host, root=root, checkpointer=open_checkpointer(
                            state / "saferesolve.db"), trace=TraceWriter(state / "incidents" / inc), sr1_cfg=cfg)
                        out = run_incident(graph, inc, {"archive": archive})
                        rl.outcome(out)
                    break
                except Exception as e:                # outside the graph: Ollama or Snowflake not reachable
                    errors.append(f"{type(e).__name__}: {str(e)[:300]}")
                    print(f"    infrastructure error (attempt {attempt}): {errors[-1]}")
            row["wall_seconds"] = round(time.monotonic() - t0, 1)
            row["infra_errors"] = errors
            if out is None:
                row["error"] = errors[-1]
            row.update(gather(state / "incidents" / inc, out or {}))
            print(f"[{n}/{len(names)}] {name}: {row.get('status')} · {row.get('fault_class')} · "
                  f"{row.get('plan_actions')} · {row['wall_seconds']} s")
        row["finished"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
        with rows_path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(row, default=str) + "\n")
    print(f"rows: {rows_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
