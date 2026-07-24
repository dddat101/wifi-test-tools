#!/usr/bin/env python3
"""Shared data models and deterministic WTP analysis helpers."""

from __future__ import annotations

import csv
import json
import math
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, Iterable, List, Mapping, Optional, Sequence, Tuple


EXIT_OK = 0
EXIT_INVALID_ARGUMENT = 1
EXIT_MISSING_INPUT = 2
EXIT_PARSE_FAILURE = 3
EXIT_INVALID_CONTEXT = 4
EXIT_DRIVER_FAIL = 5
EXIT_RSSI_STRICT_FAIL = 6

DEFAULT_TOLERANCE_DB = 0.25
DEFAULT_MIN_RSSI_SAMPLES = 30


@dataclass
class WtpDriverPhase:
    label: str
    source_file: str
    percent: Optional[int] = None
    expected_percent: Optional[int] = None
    ifname: str = ""
    ssid: str = ""
    bssid: str = ""
    chanspec: str = ""
    country: str = ""
    target_max_dbm: Tuple[float, ...] = field(default_factory=tuple)
    adj_est_dbm: Tuple[float, ...] = field(default_factory=tuple)
    qbss_util_percent: Optional[float] = None
    parse_errors: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)


@dataclass
class WtpDriverDelta:
    baseline_label: str
    target_label: str
    baseline_percent: int
    target_percent: int
    observed_delta_db: Tuple[float, ...]
    expected_delta_db: float
    tolerance_db: float
    max_abs_error_db: float
    context_errors: Tuple[str, ...]
    verdict: str


@dataclass
class RssiPhaseStats:
    label: str
    source_file: str
    expected_percent: Optional[int]
    n_valid: int
    n_invalid: int
    n_parse_errors: int
    median_dbm: Optional[float]
    mean_dbm: Optional[float]
    stdev_db: Optional[float]
    min_dbm: Optional[float]
    p10_dbm: Optional[float]
    p90_dbm: Optional[float]
    max_dbm: Optional[float]
    bssid_counts: Dict[str, int]
    freq_counts: Dict[str, int]
    invalid_reasons: Dict[str, int]
    parse_errors: List[str] = field(default_factory=list)


def broadcom_percent_backoff_db(percent: int) -> float:
    """Return impl107 AC PHY WTP backoff in dB.

    The mapping is intentionally source-specific. It is not the ideal
    10*log10(percent/100) relationship.
    """
    if not isinstance(percent, int) or isinstance(percent, bool):
        raise TypeError("percent must be an integer")
    if percent < 0 or percent > 100:
        raise ValueError("percent must be in range 0..100")

    if percent > 90:
        qdb = 0
    elif percent > 80:
        qdb = 2
    elif percent > 70:
        qdb = 4
    elif percent > 60:
        qdb = 6
    elif percent > 50:
        qdb = 9
    elif percent > 40:
        qdb = 12
    elif percent > 30:
        qdb = 16
    elif percent > 20:
        qdb = 21
    elif percent > 10:
        qdb = 28
    else:
        qdb = 40
    return qdb / 4.0


def expected_target_delta_db(baseline_percent: int, target_percent: int) -> float:
    """Return target minus baseline expected power delta."""
    return (
        broadcom_percent_backoff_db(baseline_percent)
        - broadcom_percent_backoff_db(target_percent)
    )


def expected_percent_from_label(label: str) -> Optional[int]:
    """Extract a leading WTP percent from labels such as 25 or 100_restore."""
    match = re.match(r"^(\d{1,3})(?:$|[^0-9])", label.strip())
    if match is None:
        return None
    value = int(match.group(1))
    return value if 0 <= value <= 100 else None


def parse_label_specs(specs: Sequence[str]) -> List[Tuple[str, Path]]:
    parsed: List[Tuple[str, Path]] = []
    labels = set()
    for spec in specs:
        label, separator, path_text = spec.partition(":")
        label = label.strip()
        path_text = path_text.strip()
        if not separator or not label or not path_text:
            raise ValueError(
                "each --label must use LABEL:PATH, for example 25:wtp_wl1_25.log"
            )
        if label in labels:
            raise ValueError("duplicate label: {}".format(label))
        labels.add(label)
        parsed.append((label, Path(path_text)))
    if not parsed:
        raise ValueError("at least one --label is required")
    return parsed


def load_config(path: Optional[str]) -> Dict[str, object]:
    if path is None:
        return {}
    config_path = Path(path)
    if not config_path.is_file():
        raise FileNotFoundError(str(config_path))
    with config_path.open("r", encoding="utf-8") as stream:
        data = json.load(stream)
    if not isinstance(data, dict):
        raise ValueError("configuration root must be a JSON object")
    rule = data.get("bucket_rule", "broadcom_ac_phy_percent_to_qdb")
    if rule != "broadcom_ac_phy_percent_to_qdb":
        raise ValueError("unsupported bucket_rule: {}".format(rule))
    return data


def select_baseline_index(
    percentages: Sequence[Optional[int]],
    labels: Sequence[str],
    requested_label: Optional[str],
) -> int:
    if requested_label is not None:
        try:
            return list(labels).index(requested_label)
        except ValueError as error:
            raise ValueError(
                "baseline label {!r} was not provided".format(requested_label)
            ) from error

    for index, percent in enumerate(percentages):
        if percent == 100:
            return index

    valid = [(percent, index) for index, percent in enumerate(percentages)
             if percent is not None]
    if not valid:
        raise ValueError("cannot select baseline because no percent was parsed")
    return max(valid)[1]


def linear_percentile(values: Sequence[float], percentile: float) -> float:
    if not values:
        raise ValueError("percentile requires at least one value")
    if percentile < 0.0 or percentile > 100.0:
        raise ValueError("percentile must be in range 0..100")
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    position = (len(ordered) - 1) * percentile / 100.0
    lower = int(math.floor(position))
    upper = int(math.ceil(position))
    if lower == upper:
        return ordered[lower]
    fraction = position - lower
    return ordered[lower] + ((ordered[upper] - ordered[lower]) * fraction)


def format_float(value: Optional[float], digits: int = 2) -> str:
    if value is None:
        return ""
    return ("{0:." + str(digits) + "f}").format(value)


def format_float_list(values: Iterable[float]) -> str:
    return ";".join(format_float(value) for value in values)


def write_csv(path: Path, fieldnames: Sequence[str],
              rows: Iterable[Mapping[str, object]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(
            stream, fieldnames=fieldnames, extrasaction="ignore", lineterminator="\n"
        )
        writer.writeheader()
        for row in rows:
            writer.writerow(row)


def json_compact(value: object) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


def markdown_escape(value: object) -> str:
    return str(value).replace("|", "\\|").replace("\n", " ")

