"""python -m sr1 run-incident SFBENCH_nn   (SafeResolve_1: two models + investigation; Snowflake only)

Same behaviour and output as `python -m saferesolve run-incident`, through build_graph_sr1. Approve or reject with
SafeResolve's own CLI (`python -m saferesolve approve INC-...`), using the same SR_STATE_DIR.
"""
import argparse
import sys


def run_incident(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m sr1 run-incident")
    ap.add_argument("archive", help="archived run name or pipeline prefix, e.g. SFBENCH_02")
    ap.add_argument("--no-sandbox", action="store_true", help="no clones: no investigation, allowed plans escalate")
    ap.add_argument("-v", "--verbose", action="count", default=0)
    a = ap.parse_args(argv)
    from saferesolve.config import configure_logging
    from saferesolve.config import STATE_DIR
    from saferesolve.detect.service import incident_id
    from saferesolve.graph import open_checkpointer
    from saferesolve.graph import run_incident as run
    from saferesolve.runlog import RunLog
    from saferesolve.services import build_source
    from saferesolve.store import TraceWriter
    from sr1.build import build_graph_sr1
    from sr1.models import load_config
    configure_logging(a.verbose)
    if "__" not in a.archive:
        src = build_source("snowflake")
        try:
            match = sorted(r.archive for r in src.list_runs(500) if r.archive.startswith(a.archive + "__"))
        finally:
            src.close()
        if not match:
            print(f"error: no run starts with {a.archive}__", file=sys.stderr)
            return 3
        a.archive = match[-1]
    cfg = load_config()
    inc = incident_id(a.archive)
    print(f"{inc}: {a.archive} · SafeResolve_1 (repair model {(cfg.get('models') or {}).get('repair')})", flush=True)
    with RunLog(STATE_DIR / "logs", inc, archive=a.archive, host="snowflake",
                options=f"sr1 repair_model={(cfg.get('models') or {}).get('repair')} sandbox={not a.no_sandbox}") as rl:
        graph, _ = build_graph_sr1("snowflake", checkpointer=open_checkpointer(STATE_DIR / "saferesolve.db"),
                                   use_sandbox=False if a.no_sandbox else None,
                                   trace=TraceWriter(STATE_DIR / "incidents" / inc), sr1_cfg=cfg)
        out = run(graph, inc, {"archive": a.archive})
        rl.outcome(out)
    print(f"  log: {rl.path}")
    print(f"{inc}: {out.get('status')} · verdict {out.get('verdict') or '-'}")
    if out.get("reason"):
        print(f"  reason: {out['reason']}")
    print(f"  card: {out.get('card_path')}")
    return 0


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or argv[0] != "run-incident":
        print(__doc__)
        return 2
    return run_incident(argv[1:])


if __name__ == "__main__":
    sys.exit(main())
