"""Detect keeps a local, read-only copy of every run it fetches from Snowflake; unverified runs are set apart."""
import json
import os
import types

from saferesolve.detect.snowflake_runs import keep_copy

NAME = "SFBENCH_99__20261206T000000.000Z__FAIL"


def run_folder(tmp_path):
    f = tmp_path / "fetched" / NAME
    (f / "target").mkdir(parents=True, exist_ok=True)
    (f / "target" / "run_results.json").write_text("{}", encoding="utf-8")
    (f / "_mirror_index.json").write_text("{}", encoding="utf-8")
    return f


def test_a_verified_run_is_copied_read_only_with_a_note(tmp_path):
    rec = types.SimpleNamespace(verified=True, verify_errors=[])
    dest = keep_copy(run_folder(tmp_path), rec, NAME, root=tmp_path / "archives")
    assert dest == tmp_path / "archives" / NAME
    assert (dest / "target" / "run_results.json").is_file()
    note = json.loads((dest / "_copy.json").read_text(encoding="utf-8"))
    assert note["verified"] is True and note["files"] == 2
    assert not os.access(dest / "target" / "run_results.json", os.W_OK) or os.name == "nt" or os.geteuid() == 0
    assert not list((tmp_path / "archives").glob(".partial__*"))


def test_an_existing_copy_is_never_overwritten(tmp_path):
    rec = types.SimpleNamespace(verified=True, verify_errors=[])
    first = keep_copy(run_folder(tmp_path), rec, NAME, root=tmp_path / "archives")
    stamp = (first / "_copy.json").read_text(encoding="utf-8")
    again = keep_copy(run_folder(tmp_path), rec, NAME, root=tmp_path / "archives")
    assert again == first and (first / "_copy.json").read_text(encoding="utf-8") == stamp


def test_an_unverified_run_is_kept_apart_and_a_bad_name_is_refused(tmp_path):
    rec = types.SimpleNamespace(verified=False, verify_errors=["hash mismatch: target/run_results.json"])
    dest = keep_copy(run_folder(tmp_path), rec, NAME, root=tmp_path / "archives")
    assert dest == tmp_path / "archives" / "_unverified" / NAME
    assert keep_copy(run_folder(tmp_path), rec, "../escape", root=tmp_path / "archives") is None


def test_copies_can_be_switched_off(tmp_path, monkeypatch):
    monkeypatch.setenv("SR_KEEP_ARCHIVES", "0")
    rec = types.SimpleNamespace(verified=True, verify_errors=[])
    assert keep_copy(run_folder(tmp_path), rec, NAME) is None
