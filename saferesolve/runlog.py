"""One human-readable log file per incident run: <logs dir>/<UTC start>__<incident id>.log.

It holds the run header, one line per graph node, SafeResolve's log records (INFO and up; other libraries WARNING
and up), any error with its traceback, and the outcome. It is for people only; no agent or memory reads it.

The file name has the start time and the incident id (a hash of the archive name), never a fault name.

    with RunLog(STATE_DIR / "logs", incident_id, archive=...) as rl:
        out = run_incident(...)
        rl.outcome(out)
"""
import logging
import os
import platform
from datetime import datetime, timezone
from pathlib import Path

RUN_LOGGER = "saferesolve.run"
_FORMAT = "%(asctime)s %(levelname)-7s %(name)s: %(message)s"


class _Only(logging.Filter):
    """SafeResolve records at INFO and up; other libraries (connectors, HTTP) at WARNING and up."""

    def filter(self, record):
        return record.name.startswith("saferesolve") or record.levelno >= logging.WARNING


def log_name(incident_id: str, started: datetime = None) -> str:
    started = started or datetime.now(timezone.utc)
    safe = "".join(c if c.isalnum() or c in "-_" else "_" for c in (incident_id or "run"))
    return f"{started.strftime('%Y%m%dT%H%M%SZ')}__{safe}.log"


class RunLog:
    def __init__(self, directory, incident_id: str, **header):
        self.directory, self.incident_id, self.header = Path(directory), incident_id, header
        self.path, self._handler, self._saved = None, None, None
        self.started = datetime.now(timezone.utc)

    def __enter__(self):
        self.directory.mkdir(parents=True, exist_ok=True)
        self.path = self.directory / log_name(self.incident_id, self.started)
        h = logging.FileHandler(self.path, encoding="utf-8")
        h.setFormatter(logging.Formatter(_FORMAT))
        h.setLevel(logging.INFO)
        h.addFilter(_Only())
        root = logging.getLogger()
        # INFO records reach the file without making the console louder.
        self._saved = (root.level, [(x, x.level) for x in root.handlers])
        if root.level > logging.INFO or root.level == logging.NOTSET:
            for x in root.handlers:
                if x.level == logging.NOTSET:
                    x.setLevel(root.level or logging.WARNING)
            root.setLevel(logging.INFO)
        root.addHandler(h)
        self._handler = h
        log = logging.getLogger(RUN_LOGGER)
        log.info("run started · incident %s", self.incident_id)
        for k, v in self.header.items():
            log.info("  %s: %s", k, v)
        log.info("  host: %s · python %s · pid %s", platform.node(), platform.python_version(), os.getpid())
        return self

    def outcome(self, out: dict):
        log = logging.getLogger(RUN_LOGGER)
        out = out or {}
        path = "escalate" if out.get("status") == "escalated" else (out.get("path") or "-")
        log.info("outcome: status %s · path %s · verdict %s", out.get("status"), path, out.get("verdict") or "-")
        if out.get("reason"):
            log.info("  reason: %s", out["reason"])
        d = out.get("diagnosis") or {}
        if d:
            log.info("  diagnosis: %s · root %s · valid %s", d.get("fault_class"), d.get("root_node"), d.get("valid"))
        for t in out.get("trials") or []:
            log.info("  attempt %s: verdict %s · clone %s · %s", t.get("attempt"), t.get("verdict"), t.get("sandbox"),
                     "kept for review" if t.get("kept_for_review") else ("dropped" if t.get("dropped_at") else "-"))
        if out.get("card_path"):
            log.info("  card: %s", out["card_path"])

    def __exit__(self, exc_type, exc, tb):
        log = logging.getLogger(RUN_LOGGER)
        if exc is not None:
            log.error("run failed: %s: %s", exc_type.__name__, exc, exc_info=(exc_type, exc, tb))
        secs = (datetime.now(timezone.utc) - self.started).total_seconds()
        log.info("run finished in %.1fs · log %s", secs, self.path.name)
        root = logging.getLogger()
        root.removeHandler(self._handler)
        self._handler.close()
        level, handlers = self._saved
        root.setLevel(level)
        for x, lvl in handlers:
            x.setLevel(lvl)
        return False                                    # never swallow the error
