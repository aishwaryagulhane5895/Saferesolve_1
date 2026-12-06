"""Detect step 1: where runs come from, and how one archive is read and verified.

- RunSource: where archived runs come from (a local folder or Snowflake). Every source behaves the same:
  RunNotFound when the run is absent, SourceError when the source cannot be reached.
- RunArtifacts: read access to one opened run's files, so later steps get data, never paths.
- read_archive(folder): the single verification point. Every file listed with a hash is hashed again; a changed,
  missing or extra file gives verified = False and Detect does not trust that run. A run where dbt crashed
  before writing results still gives a full RunRecord.

Two archive formats:
    pc      written by host/archive_run.py: archive.json holds the summary and `files` [{path, bytes, sha256}]
    native  written by the Snowflake ARCHIVE_RUN procedure: the hashes come from ARTIFACT_INDEX and are saved
            locally as `_mirror_index.json`
"""
from contextlib import AbstractContextManager
from dataclasses import dataclass
from typing import Any, Optional, Protocol, Sequence
from saferesolve.contracts import RunRecord
import json
from pathlib import Path
from typing import Optional, Sequence
from saferesolve.contracts import FailingNode, RunRecord
from saferesolve.store import sha256
from saferesolve.store import long_path, plain_path
from saferesolve.detect.root import MESSAGE_CAP
from contextlib import contextmanager
from typing import Iterator, Optional
from saferesolve.errors import RunNotFound


@dataclass(frozen=True)
class RunRef:
    archive: str
    status: Optional[str] = None
    archived_at: Optional[str] = None


class RunArtifacts(Protocol):
    def run_results(self) -> Optional[dict]: ...
    def manifest(self) -> Optional[dict]: ...
    def logs(self) -> Sequence[str]: ...           # console text first, then dbt.log
    def vitals(self) -> Optional[dict]: ...        # vitals.json, or None for older runs
    def audit_rows(self) -> dict: ...              # {test name: csv text} from audit_rows/, may be empty


@dataclass
class OpenedRun:
    """One run while its files are available (only inside the source's `with open_run(...)`)."""
    record: RunRecord
    artifacts: RunArtifacts
    location: Any = None                           # folder path (for later evidence building); adapter-specific


class RunSource(Protocol):
    name: str

    def list_runs(self, limit: Optional[int]) -> list[RunRef]: ...          # newest first
    def open_run(self, name: str) -> AbstractContextManager[OpenedRun]: ...
    # The vitals baseline reads one hash-checked file per earlier run, not the whole archive.
    def read_vitals(self, name: str) -> Optional[dict]: ...                # None if absent or its hash does not match
    def close(self) -> None: ...


IGNORED_EXTRA = {"archive.json", "_mirror_index.json"}


class ArchiveError(Exception):
    """The folder is not a readable run archive."""


def _platform(target):
    return "snowflake" if target in ("dev", "prod") else "local"


def _verify(folder, listed):
    """listed = [{path, sha256}]; returns (verified, errors, n_checked)."""
    errors = []
    expected = {}
    for f in listed:
        expected[f["path"].replace("\\", "/")] = f["sha256"]
    for rel, digest in expected.items():
        p = folder / rel
        if not p.is_file():
            errors.append(f"missing file: {rel}")
        elif sha256(p) != digest:
            errors.append(f"hash mismatch: {rel}")
    present = {p.relative_to(folder).as_posix() for p in folder.rglob("*") if p.is_file()}
    for rel in sorted(present - set(expected) - IGNORED_EXTRA):
        errors.append(f"unexpected file: {rel}")
    return (not errors), errors, len(expected)


def _failing_from_results(folder, errors):
    """Failing nodes from run_results.json; None when the file is missing or unreadable (reported, never a crash)."""
    rr_path = folder / "target" / "run_results.json"
    if not rr_path.is_file():
        return None
    try:
        results = json.loads(rr_path.read_text(encoding="utf-8")).get("results", [])
    except (ValueError, UnicodeDecodeError) as e:
        errors.append(f"unreadable target/run_results.json: {type(e).__name__}")
        return None
    out = []
    for r in results:
        if r.get("status") in ("error", "fail", "runtime error"):
            msg = (r.get("message") or "")[:MESSAGE_CAP]
            out.append(FailingNode(r["unique_id"], r["status"], msg))
    return out


def read_archive(folder):
    folder = long_path(folder)
    meta_path = folder / "archive.json"
    if not meta_path.is_file():
        raise ArchiveError(f"{plain_path(folder)} has no archive.json: not a run archive")
    meta = json.loads(meta_path.read_text(encoding="utf-8"))

    if "files" in meta:                                   # pc format
        source = "pc"
        verified, errors, n = _verify(folder, meta["files"])
        platform = _platform(meta.get("target") or "local")
        idx = folder / "_mirror_index.json"
        if idx.is_file():                                 # held in Snowflake: also match ARTIFACT_INDEX, so a
            ok2, err2, _ = _verify(folder, json.loads(idx.read_text(encoding="utf-8"))["files"])  # stage copy whose
            verified = verified and ok2                   # archive.json was rewritten too is still caught
            errors += [f"index: {e}" for e in err2 if e not in errors]
    else:                                                 # native format
        source = "native"
        platform = "snowflake"
        idx = folder / "_mirror_index.json"
        if idx.is_file():
            verified, errors, n = _verify(folder, json.loads(idx.read_text(encoding="utf-8"))["files"])
        else:
            verified, errors, n = None, ["no hash list (mirror index missing)"], 0

    failing = _failing_from_results(folder, errors)
    if any(e.startswith("unreadable") for e in errors):
        verified = False
    if failing is None:                                   # no run_results.json: fall back to the summary
        failing = [FailingNode(f.get("unique_id", "?"), f.get("status", "?"), (f.get("message") or "")[:MESSAGE_CAP])
                   for f in meta.get("failing_nodes", []) if isinstance(f, dict)]

    load_error = meta.get("load_error")
    if not load_error:
        lp = folder / "logs" / "load_error.txt"
        if lp.is_file():
            load_error = lp.read_text(encoding="utf-8")
    if not load_error and isinstance(meta.get("load_result"), dict):
        load_error = meta["load_result"].get("error")

    status = meta.get("status") or ("FAIL" if folder.name.endswith("__FAIL") else "PASS")
    return RunRecord(
        archive=meta.get("archive", folder.name),
        path=plain_path(folder),
        source=source,
        platform=platform,
        pipeline=meta.get("pipeline", folder.name.split("__")[0]),
        status=status,
        status_reason=meta.get("status_reason", ""),
        started_at=meta.get("started_at"),
        finished_at=meta.get("finished_at") or meta.get("archived_at"),
        exit_code=meta.get("exit_code"),
        counts=meta.get("counts") or {},
        failing_nodes=failing,
        load_error=load_error,
        has_run_results=(folder / "target" / "run_results.json").is_file(),
        has_manifest=(folder / "target" / "manifest.json").is_file(),
        has_vitals=(folder / "vitals.json").is_file(),
        verified=verified,
        verify_errors=errors,
        files_checked=n,
    )


def _read_text(p: Path) -> Optional[str]:
    return p.read_text(encoding="utf-8", errors="replace") if p.is_file() else None


def _load_json(p: Path) -> Optional[dict]:
    try:
        return json.loads(p.read_text(encoding="utf-8")) if p.is_file() else None
    except (ValueError, UnicodeDecodeError):
        return None


class FolderArtifacts:
    """RunArtifacts port over an archive folder (Local, or a Snowflake run downloaded to a temp folder)."""

    def __init__(self, folder):
        self.folder = long_path(folder)

    def run_results(self) -> Optional[dict]:
        return _load_json(self.folder / "target" / "run_results.json")

    def manifest(self) -> Optional[dict]:
        return _load_json(self.folder / "target" / "manifest.json")

    def logs(self) -> Sequence[str]:
        return [t for t in (_read_text(self.folder / "logs" / "console.txt"),
                            _read_text(self.folder / "logs" / "dbt.log")) if t]

    def vitals(self) -> Optional[dict]:
        return _load_json(self.folder / "vitals.json")

    def audit_rows(self) -> dict:
        d = self.folder / "audit_rows"
        return {p.stem: _read_text(p) or "" for p in sorted(d.glob("*.csv"))} if d.is_dir() else {}


def read_vitals_checked(folder) -> Optional[dict]:
    """vitals.json of one archive folder, only if its SHA-256 matches the archive's hash list. Used by the vitals
    history, so earlier runs are trusted without hashing every file again."""
    folder = long_path(folder)
    p = folder / "vitals.json"
    if not p.is_file():
        return None
    listed = []
    for meta_name, key in (("archive.json", "files"), ("_mirror_index.json", "files")):
        meta = _load_json(folder / meta_name)
        if meta and isinstance(meta.get(key), list):
            listed += [f for f in meta[key] if str(f.get("path", "")).replace("\\", "/") == "vitals.json"]
    if not listed or any(sha256(p) != f.get("sha256") for f in listed):
        return None
    return _load_json(p)


def _utc_part(folder_name: str) -> str:
    parts = folder_name.split("__")
    return parts[1] if len(parts) >= 3 else ""


class LocalSource:
    name = "local"

    def __init__(self, root):
        self.root = Path(root)

    def _folders(self):
        if (self.root / "archive.json").is_file():                 # pointed at one archive
            return [self.root]
        if not self.root.is_dir():
            raise RunNotFound(f"{self.root} is not a folder")
        return [p for p in self.root.iterdir() if (p / "archive.json").is_file()]

    def list_runs(self, limit: Optional[int] = None) -> list[RunRef]:
        folders = sorted(self._folders(), key=lambda p: (_utc_part(p.name), p.name), reverse=True)
        return [RunRef(p.name, p.name.rsplit("__", 1)[-1] if "__" in p.name else None)
                for p in (folders[:limit] if limit else folders)]

    def _resolve(self, name: str) -> Path:
        p = Path(name)
        if (p / "archive.json").is_file():
            return p
        if (self.root / "archive.json").is_file() and self.root.name == name:
            return self.root
        p = self.root / name
        if (p / "archive.json").is_file():
            return p
        raise RunNotFound(f"{name}: no archive folder under {self.root}")

    @contextmanager
    def open_run(self, name: str) -> Iterator[OpenedRun]:
        folder = self._resolve(name)
        try:
            rec = read_archive(folder)
        except ArchiveError as e:
            raise RunNotFound(str(e)) from e
        yield OpenedRun(rec, FolderArtifacts(folder), folder)

    def read_vitals(self, name: str) -> Optional[dict]:
        try:
            return read_vitals_checked(self._resolve(name))
        except RunNotFound:
            return None

    def close(self) -> None:
        pass
