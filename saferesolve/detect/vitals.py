"""Detect step 3: the vitals baseline (median and MAD), the robust z-score check and the history of earlier runs.

Baseline: median and MAD of one vital over the last N eligible earlier runs. The MAD has a floor (a share of
|median|), so a flat series never divides by zero. Fewer than `min_history` values gives no baseline, never an
invented value.

Check: each vital of the current run is compared with its baseline:

    robust z = |x − median| / (1.4826 · MAD)

    status    meaning
    OK                    z ≤ k
    ANOMALY               z > k on a **stable** vital: can open an incident
    DEVIATION             z > k on an unstable vital: reported in the evidence, never opens an incident alone
    INSUFFICIENT_HISTORY  fewer than min_history earlier values
    MISSING               the run has no value for this vital

k, the window and the stable vitals are set in config/vitals.yml and tuned on dev runs only. I use median and MAD
instead of a fixed ratio band, which raised too many false alarms on clean runs.

    assess_vitals(source, record, vitals_json, cfg) → [VitalCheck]

"""
import math
from dataclasses import dataclass
from statistics import median
from typing import Optional, Sequence
from dataclasses import asdict, dataclass
import logging
import re
from dataclasses import dataclass, field
from typing import Optional
from saferesolve.contracts import RunRecord
from saferesolve.detect.archive import RunSource
from saferesolve.config import load_yaml


MAD_TO_SIGMA = 1.4826                    # makes the MAD comparable to a standard deviation for normal data


@dataclass(frozen=True)
class Baseline:
    metric: str
    n: int                               # how many earlier values were used
    median: float
    mad: float                           # raw median absolute deviation
    spread: float                        # 1.4826 · max(MAD, floor): the denominator of the robust z-score


def clean(values: Sequence) -> list:
    """Finite numbers only (None, NaN, inf and non-numbers are dropped)."""
    out = []
    for v in values:
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            continue
        if math.isfinite(v):
            out.append(float(v))
    return out


def build_baseline(metric: str, history: Sequence, *, window: int, min_history: int,
                   mad_floor_share: float, abs_floor: float = 1e-9) -> Optional[Baseline]:
    """history: values of earlier eligible runs, newest first. Uses the newest `window` usable values."""
    values = clean(history)[:window]
    if len(values) < min_history:
        return None
    m = median(values)
    mad = median(abs(v - m) for v in values)
    floor = max(abs(m) * mad_floor_share, abs_floor)
    return Baseline(metric, len(values), m, mad, MAD_TO_SIGMA * max(mad, floor))


def robust_z(value: float, b: Baseline) -> float:
    return abs(value - b.median) / b.spread


OK, ANOMALY, DEVIATION, INSUFFICIENT, MISSING = "OK", "ANOMALY", "DEVIATION", "INSUFFICIENT_HISTORY", "MISSING"


@dataclass(frozen=True)
class VitalsConfig:
    window: int = 7
    min_history: int = 5
    k: float = 3.5
    mad_floor_share: float = 0.05
    stable: tuple = ("gmv", "counted_orders", "average_order_value", "avg_item_price")


@dataclass
class VitalCheck:
    metric: str
    value: Optional[float]
    status: str
    stable: bool
    median: Optional[float] = None
    spread: Optional[float] = None
    z: Optional[float] = None
    n: int = 0
    unit: str = ""

    def to_dict(self):
        return asdict(self)

    def text(self) -> str:
        if self.status in (OK, ANOMALY, DEVIATION):
            return (f"vital {self.metric}={self.value:g} median={self.median:g} z={self.z:.1f} "
                    f"({self.status}, n={self.n})")
        return f"vital {self.metric}: {self.status}"


def extract_vitals(vitals_json: Optional[dict]) -> dict:
    """vitals.json → {metric: value}. metrics.<name>.value plus rows_loaded.<table> (as rows_loaded.<table>)."""
    if not isinstance(vitals_json, dict):
        return {}
    out = {}
    for name, m in (vitals_json.get("metrics") or {}).items():
        out[name] = m.get("value") if isinstance(m, dict) else None
    for table, n in (vitals_json.get("rows_loaded") or {}).items():
        out[f"rows_loaded.{table}"] = n
    return out


def units(vitals_json: Optional[dict]) -> dict:
    if not isinstance(vitals_json, dict):
        return {}
    u = {n: m.get("unit", "") for n, m in (vitals_json.get("metrics") or {}).items() if isinstance(m, dict)}
    u.update({f"rows_loaded.{t}": "rows" for t in (vitals_json.get("rows_loaded") or {})})
    return u


def check_vitals(current: dict, history: Sequence[dict], cfg: VitalsConfig, unit_of: Optional[dict] = None) -> list:
    """current: {metric: value}; history: [{metric: value}] of earlier eligible runs, newest first.
    One VitalCheck per metric of the current run, stable vitals first, then by name."""
    unit_of = unit_of or {}
    checks = []
    for metric in sorted(current, key=lambda m: (m not in cfg.stable, m)):
        stable = metric in cfg.stable
        value = clean([current[metric]])
        if not value:
            checks.append(VitalCheck(metric, None, MISSING, stable, unit=unit_of.get(metric, "")))
            continue
        x = value[0]
        b = build_baseline(metric, [h.get(metric) for h in history], window=cfg.window,
                           min_history=cfg.min_history, mad_floor_share=cfg.mad_floor_share)
        if b is None:
            n = len(clean([h.get(metric) for h in history]))
            checks.append(VitalCheck(metric, x, INSUFFICIENT, stable, n=n, unit=unit_of.get(metric, "")))
            continue
        z = robust_z(x, b)
        status = OK if z <= cfg.k else (ANOMALY if stable else DEVIATION)
        checks.append(VitalCheck(metric, x, status, stable, b.median, b.spread, round(z, 3), b.n,
                                 unit_of.get(metric, "")))
    return checks


log = logging.getLogger(__name__)


@dataclass(frozen=True)
class VitalsSettings:
    check: VitalsConfig = VitalsConfig()
    groups: tuple = field(default_factory=tuple)        # ((pipeline pattern, history pattern), ...)
    computed_by: tuple = field(default_factory=tuple)   # ((vital, "schema.table"), ...) from config/vitals.yml

    @classmethod
    def load(cls, name: str = "vitals.yml", config_dir=None) -> "VitalsSettings":
        raw = load_yaml(name, config_dir) or {}
        check = VitalsConfig(window=int(raw.get("window", 7)), min_history=int(raw.get("min_history", 5)),
                             k=float(raw.get("k", 3.5)), mad_floor_share=float(raw.get("mad_floor_share", 0.05)),
                             stable=tuple(raw.get("stable", VitalsConfig.stable)))
        groups = tuple((g["pattern"], g["history"]) for g in raw.get("groups", []) or [])
        return cls(check, groups, tuple((raw.get("computed_by") or {}).items()))

    def history_pattern(self, pipeline: str) -> str:
        for pattern, history in self.groups:
            if re.search(pattern, pipeline):
                return history
        return "^" + re.escape(pipeline) + "$"


def vital_sources(index: dict, flagged, computed_by) -> list:
    """[(vital, unique_id)]: the dbt model or source each flagged vital is read from, matched by schema and table in
    the run's node index (detect.service.node_index). computed_by: {vital: "schema.table"}; rows_loaded.<table> is
    read from raw.<table>. Vitals with no match are left out (never guessed)."""
    where, out = dict(computed_by or {}), []
    for v in flagged or []:
        rel = where.get(v) or (f"raw.{str(v).split('.', 1)[1]}" if str(v).startswith("rows_loaded.") else "")
        if "." not in rel:
            continue
        schema, table = (x.lower() for x in rel.split(".", 1))
        uid = next((u for u, n in sorted((index or {}).items()) if n.get("kind") in ("model", "source")
                    and (n.get("table") or "").lower() == table and (n.get("schema") or "").lower() == schema), None)
        if uid:
            out.append((v, uid))
    return out


def _parts(archive: str):
    p = archive.split("__")
    return (p[0], p[1] if len(p) >= 3 else "", p[-1] if len(p) >= 3 else "")


def history_names(source: RunSource, record: RunRecord, settings: VitalsSettings) -> list:
    """Earlier PASS runs of the baseline group, newest first (names only; nothing downloaded)."""
    pattern = re.compile(settings.history_pattern(record.pipeline))
    _, me_utc, _ = _parts(record.archive)
    out = []
    for ref in source.list_runs(None):
        pipeline, utc, status = _parts(ref.archive)
        if ref.archive == record.archive or not pattern.search(pipeline):
            continue
        if (ref.status or status) != "PASS" or not utc or not me_utc or utc >= me_utc:
            continue
        out.append((utc, ref.archive))
    return [n for _, n in sorted(out, reverse=True)]


def assess_vitals(source: RunSource, record: RunRecord, vitals_json: Optional[dict],
                  settings: VitalsSettings) -> list:
    current = extract_vitals(vitals_json)
    if not current:
        return []
    history = []
    for name in history_names(source, record, settings):
        h = extract_vitals(source.read_vitals(name))
        if h:
            history.append(h)
        if len(history) >= settings.check.window:
            break
    log.info("vitals %s: %d metrics, %d history runs", record.archive, len(current), len(history))
    return check_vitals(current, history, settings.check, units(vitals_json))
