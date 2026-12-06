"""The ground truth (.ground_truth/: planted faults, which incident has which) stays out of the incident run."""
import re
from pathlib import Path

from saferesolve.context.guard import findings
from saferesolve.detect.scrub import leaks, scrub

ROOT = Path(__file__).resolve().parent.parent


def test_no_run_code_refers_to_the_ground_truth():
    rx = re.compile(r"\.ground_truth|ground_truth[\\/]|make_sf_demo|faults[\\/]+demo|runs\.jsonl")
    hits = [f"{p.relative_to(ROOT)}:{i}" for p in (ROOT / "saferesolve").rglob("*.py")
            for i, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1)
            if rx.search(line) and not line.lstrip().startswith("#")
            and "re.compile" not in line and "r\"" not in line]
    assert hits == [], hits


def test_the_incident_container_masks_the_ground_truth():
    compose = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    sr1 = compose.split("\n  sr1:")[1].split("\n  builder:")[0]
    assert "tmpfs:" in sr1 and "/sr1/.ground_truth" in sr1


def test_the_ground_truth_is_empty_inside_the_incident_container():
    gt = ROOT / ".ground_truth"
    if Path("/sr1").exists():                       # inside the sr1 container: masked by the tmpfs
        assert not gt.exists() or not any(gt.iterdir())


def test_demo_fault_ids_and_paths_are_scrubbed_and_blocked():
    text = "load refused: /sr1/.ground_truth/faults/DM-CODE-03.yml and data/sf_bench/batches/b_0123456789/x.csv"
    assert leaks(text)
    assert "DM-CODE-03" not in scrub(text) and ".ground_truth" not in scrub(text)
    assert findings("see DM-SOURCE-02") and findings("read .ground_truth/runs.jsonl")
