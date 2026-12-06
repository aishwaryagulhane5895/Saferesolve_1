"""Commands:
    python -m saferesolve run-incident SFBENCH_nn                     resolve the latest run with this prefix
    python -m saferesolve approve INC-... --reason "..."               approve the proposed plan
    python -m saferesolve reject  INC-... --reason "..."               reject it
    python -m saferesolve lessons [--rebuild]                         list the shared lesson memory
"""
import argparse
import sys


def run_incident(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m saferesolve run-incident")
    ap.add_argument("archive", help="archived run name or pipeline prefix, e.g. SFBENCH_02")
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
    from saferesolve.build_sr1 import build_graph_sr1
    from saferesolve.agent.models import load_config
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
                options=f"sr1 repair_model={(cfg.get('models') or {}).get('repair')}") as rl:
        graph, _ = build_graph_sr1("snowflake", checkpointer=open_checkpointer(STATE_DIR / "saferesolve.db"),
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
    if argv and argv[0] in ("approve", "reject"):
        from saferesolve.decide import main as decide
        return decide(argv[1:], "approved" if argv[0] == "approve" else "rejected")
    if argv and argv[0] == "lessons":                  # the shared lesson memory; --rebuild fills it from past approvals
        from saferesolve.memory.lessons import ensure, rebuild_from_episodes
        from saferesolve.memory.store import MemoryStore
        con = MemoryStore.default().con
        ensure(con)
        if "--rebuild" in argv:
            print(f"lessons written from earlier approvals: {rebuild_from_episodes(con)}")
        rows = con.execute("SELECT lesson_id, created_at, text FROM lessons WHERE status = 'active' "
                           "ORDER BY created_at").fetchall()
        print(f"{len(rows)} lesson(s) in the shared memory")
        for lid, at, text in rows:
            print(f"\n{lid} · {at}\n  " + text.replace("\n", "\n  "))
        return 0
    if not argv or argv[0] != "run-incident":
        print(__doc__)
        return 2
    return run_incident(argv[1:])


if __name__ == "__main__":
    sys.exit(main())
