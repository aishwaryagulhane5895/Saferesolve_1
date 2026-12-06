"""Files and hashes: SHA-256 helpers, Windows long paths, the per-incident file store and the trace writer.

- IncidentStore: the full objects of one incident (evidence, diagnosis, plan, gate decision, card) as JSON in
  state/incidents/<incident_id>/. The graph state keeps only ids, hashes and paths.
- TraceWriter: one JSON line per span (graph node, model call, tool call, Snowflake step). Attribute names follow
  the OpenTelemetry GenAI conventions where one exists. Spans hold ids, counts, hashes and short texts only, never
  secrets or data rows.
"""
import hashlib
from pathlib import Path
import os
import json
import re
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone


def sha256(path: Path | str) -> str:
    """SHA-256 of a file, read in 1 MiB chunks."""
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def long_path(p):
    """On Windows, the \\\\?\\ form lets paths exceed 260 characters (dbt's compiled test files have
    long names, and archives may sit in deep folders)."""
    p = Path(p).resolve()
    s = str(p)
    if os.name == "nt" and not s.startswith("\\\\?\\"):
        return Path("\\\\?\\" + s)
    return p


def plain_path(p):
    s = str(p)
    return s[4:] if s.startswith("\\\\?\\") else s


_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_NAME = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")


class IncidentStore:
    def __init__(self, root):
        self.root = Path(root)

    def path(self, incident_id: str, name: str) -> Path:
        if not _ID.match(incident_id or "") or not _NAME.match(name or ""):
            raise ValueError(f"invalid incident file: {incident_id!r}/{name!r}")
        return self.root / incident_id / name

    def save(self, incident_id: str, name: str, data) -> str:
        p = self.path(incident_id, name)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(data, indent=1, default=str), encoding="utf-8")
        return str(p)

    # Plain text files: card.md and runbook.md.
    def save_text(self, incident_id: str, name: str, text: str) -> str:
        p = self.path(incident_id, name)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
        return str(p)

    def load(self, incident_id: str, name: str):
        p = self.path(incident_id, name)
        return json.loads(p.read_text(encoding="utf-8")) if p.is_file() else None

    def cards(self) -> list:
        """Every incident card in the store."""
        out = []
        for p in sorted(self.root.glob("*/card.json")) if self.root.is_dir() else []:
            try:
                out.append(json.loads(p.read_text(encoding="utf-8")))
            except (OSError, ValueError):
                continue
        return out


_SECRET_WORDS = ("passphrase", "password", "secret", "private_key", "token")


def _clean(attrs: dict) -> dict:
    out = {}
    for k, v in (attrs or {}).items():
        if any(w in k.lower() for w in _SECRET_WORDS):
            out[k] = "<redacted>"
        elif isinstance(v, (str, int, float, bool)) or v is None:
            out[k] = v[:500] if isinstance(v, str) else v
        else:
            out[k] = json.dumps(v, default=str)[:500]
    return out


class TraceWriter:
    """Appends spans to <dir>/trace.jsonl. With no directory it does nothing (tests)."""

    def __init__(self, directory=None, trace_id: str = None):
        self.path = Path(directory) / "trace.jsonl" if directory else None
        self.trace_id = trace_id or uuid.uuid4().hex[:16]
        if self.path:
            self.path.parent.mkdir(parents=True, exist_ok=True)

    def write(self, record: dict):
        if self.path:
            with self.path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(record, default=str) + "\n")

    @contextmanager
    def span(self, name: str, kind: str = "node", **attrs):
        """kind: node | llm | tool | snowflake. Yields a dict the caller can add attributes to."""
        extra = {}
        t0, start = time.perf_counter(), datetime.now(timezone.utc).isoformat()
        status, error = "ok", None
        try:
            yield extra
        except Exception as e:
            status, error = "error", f"{type(e).__name__}: {str(e)[:300]}"
            raise
        finally:
            self.write({"trace_id": self.trace_id, "span_id": uuid.uuid4().hex[:16], "name": name, "kind": kind,
                        "start": start, "duration_ms": round((time.perf_counter() - t0) * 1000, 1),
                        "status": status, "error": error, "attributes": _clean({**attrs, **extra})})
