#!/usr/bin/env python3
"""Analyze client RSSI CSV phases and validate the OTA trend."""

from __future__ import annotations

import argparse
import csv
import statistics
import sys
from collections import Counter
from pathlib import Path
from typing import Dict, List, Mapping, Optional, Sequence, Tuple

from common_wtp import (
    DEFAULT_MIN_RSSI_SAMPLES,
    EXIT_INVALID_ARGUMENT,
    EXIT_INVALID_CONTEXT,
    EXIT_MISSING_INPUT,
    EXIT_OK,
    EXIT_PARSE_FAILURE,
    EXIT_RSSI_STRICT_FAIL,
    RssiPhaseStats,
    expected_percent_from_label,
    format_float,
    json_compact,
    linear_percentile,
    load_config,
    markdown_escape,
    parse_label_specs,
    select_baseline_index,
    write_csv,
)


DEFAULT_THRESHOLDS = {
    "100_to_50": 2.0,
    "100_to_25": 3.0,
}
MAX_RECORDED_PARSE_ERRORS = 20


def normalize_bssid(value: str) -> str:
    return value.strip().lower()


def normalize_frequency(value: str) -> str:
    numeric = float(value.strip())
    if numeric <= 0.0:
        raise ValueError("frequency must be positive")
    return str(int(round(numeric)))


def parse_valid(value: str) -> Optional[bool]:
    normalized = value.strip().lower()
    if normalized in ("1", "true", "yes"):
        return True
    if normalized in ("0", "false", "no"):
        return False
    return None


def add_parse_error(errors: List[str], row_number: int, message: str) -> None:
    if len(errors) < MAX_RECORDED_PARSE_ERRORS:
        errors.append("row {}: {}".format(row_number, message))


def parse_rssi_csv(label: str, path: Path) -> RssiPhaseStats:
    signals: List[float] = []
    bssid_counts: Counter[str] = Counter()
    freq_counts: Counter[str] = Counter()
    invalid_reasons: Counter[str] = Counter()
    parse_errors: List[str] = []
    n_invalid = 0
    n_parse_errors = 0

    with path.open("r", encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        required = {"valid", "bssid", "freq_mhz", "signal_dbm"}
        missing = sorted(required.difference(reader.fieldnames or []))
        if missing:
            return RssiPhaseStats(
                label=label,
                source_file=str(path),
                expected_percent=expected_percent_from_label(label),
                n_valid=0,
                n_invalid=0,
                n_parse_errors=1,
                median_dbm=None,
                mean_dbm=None,
                stdev_db=None,
                min_dbm=None,
                p10_dbm=None,
                p90_dbm=None,
                max_dbm=None,
                bssid_counts={},
                freq_counts={},
                invalid_reasons={},
                parse_errors=[
                    "missing required column(s): {}".format(", ".join(missing))
                ],
            )

        for row_number, row in enumerate(reader, start=2):
            is_valid = parse_valid(row.get("valid", ""))
            if is_valid is None:
                n_parse_errors += 1
                add_parse_error(parse_errors, row_number, "invalid valid field")
                continue

            reason = (row.get("validation_error") or "").strip().upper()
            if not is_valid:
                n_invalid += 1
                invalid_reasons[reason or "UNSPECIFIED_INVALID_SAMPLE"] += 1
                continue

            try:
                signal = float((row.get("signal_dbm") or "").strip())
                if signal < -200.0 or signal > 50.0:
                    raise ValueError("signal outside sanity range")
                bssid = normalize_bssid(row.get("bssid") or "")
                if not bssid:
                    raise ValueError("empty BSSID")
                frequency = normalize_frequency(row.get("freq_mhz") or "")
            except (TypeError, ValueError) as error:
                n_parse_errors += 1
                add_parse_error(parse_errors, row_number, str(error))
                continue

            signals.append(signal)
            bssid_counts[bssid] += 1
            freq_counts[frequency] += 1

    if signals:
        median = statistics.median(signals)
        mean = statistics.fmean(signals)
        stdev = statistics.stdev(signals) if len(signals) > 1 else 0.0
        minimum = min(signals)
        p10 = linear_percentile(signals, 10.0)
        p90 = linear_percentile(signals, 90.0)
        maximum = max(signals)
    else:
        median = mean = stdev = minimum = p10 = p90 = maximum = None

    return RssiPhaseStats(
        label=label,
        source_file=str(path),
        expected_percent=expected_percent_from_label(label),
        n_valid=len(signals),
        n_invalid=n_invalid,
        n_parse_errors=n_parse_errors,
        median_dbm=median,
        mean_dbm=mean,
        stdev_db=stdev,
        min_dbm=minimum,
        p10_dbm=p10,
        p90_dbm=p90,
        max_dbm=maximum,
        bssid_counts=dict(bssid_counts),
        freq_counts=dict(freq_counts),
        invalid_reasons=dict(invalid_reasons),
        parse_errors=parse_errors,
    )


def phase_context_verdict(phase: RssiPhaseStats, minimum_samples: int) -> str:
    reasons = set(phase.invalid_reasons)
    if "BSSID_MISMATCH" in reasons:
        return "INVALID_CONTEXT_BSSID_MISMATCH"
    if "FREQ_MISMATCH" in reasons:
        return "INVALID_CONTEXT_FREQ_MISMATCH"
    if phase.n_invalid > 0:
        return "INVALID_CONTEXT"
    if len(phase.bssid_counts) > 1:
        return "INVALID_CONTEXT_BSSID_MISMATCH"
    if len(phase.freq_counts) > 1:
        return "INVALID_CONTEXT_FREQ_MISMATCH"
    if phase.n_parse_errors > 0:
        return "PARSE_FAILURE"
    if phase.n_valid < minimum_samples:
        return "INSUFFICIENT_VALID_SAMPLES"
    return "OK"


def context_between_phases(
    baseline: RssiPhaseStats, target: RssiPhaseStats
) -> Optional[str]:
    if set(baseline.bssid_counts) != set(target.bssid_counts):
        return "INVALID_CONTEXT_BSSID_MISMATCH"
    if set(baseline.freq_counts) != set(target.freq_counts):
        return "INVALID_CONTEXT_FREQ_MISMATCH"
    return None


def compare_rssi_phase(
    baseline: RssiPhaseStats,
    target: RssiPhaseStats,
    thresholds: Mapping[str, float],
    minimum_samples: int,
) -> Dict[str, object]:
    baseline_status = phase_context_verdict(baseline, minimum_samples)
    target_status = phase_context_verdict(target, minimum_samples)
    cross_context = context_between_phases(baseline, target)

    observed_drop: Optional[float] = None
    threshold: Optional[float] = None
    transition = ""
    if baseline.expected_percent is not None and target.expected_percent is not None:
        transition = "{}_to_{}".format(
            baseline.expected_percent, target.expected_percent
        )
        if transition in thresholds:
            threshold = float(thresholds[transition])

    if baseline.median_dbm is not None and target.median_dbm is not None:
        observed_drop = baseline.median_dbm - target.median_dbm

    if baseline_status != "OK":
        verdict = baseline_status
    elif target_status != "OK":
        verdict = target_status
    elif cross_context is not None:
        verdict = cross_context
    elif threshold is None:
        verdict = "INCONCLUSIVE_NO_THRESHOLD"
    elif observed_drop is not None and observed_drop >= threshold:
        verdict = "PASS_RSSI_DROPPED"
    else:
        verdict = "FAIL_RSSI_NOT_DROPPED_ENOUGH"

    return {
        "baseline_label": baseline.label,
        "target_label": target.label,
        "transition": transition,
        "baseline_median_dbm": format_float(baseline.median_dbm),
        "target_median_dbm": format_float(target.median_dbm),
        "observed_drop_db": format_float(observed_drop),
        "minimum_drop_db": format_float(threshold),
        "verdict": verdict,
    }


def write_outputs(
    output_dir: Path,
    phases: Sequence[RssiPhaseStats],
    deltas: Sequence[Mapping[str, object]],
    minimum_samples: int,
) -> None:
    summary_rows = []
    for phase in phases:
        summary_rows.append(
            {
                "label": phase.label,
                "source_file": phase.source_file,
                "expected_percent": (
                    "" if phase.expected_percent is None else phase.expected_percent
                ),
                "n_valid": phase.n_valid,
                "n_invalid": phase.n_invalid,
                "n_parse_errors": phase.n_parse_errors,
                "median_dbm": format_float(phase.median_dbm),
                "mean_dbm": format_float(phase.mean_dbm),
                "stdev_db": format_float(phase.stdev_db),
                "min_dbm": format_float(phase.min_dbm),
                "p10_dbm": format_float(phase.p10_dbm),
                "p90_dbm": format_float(phase.p90_dbm),
                "max_dbm": format_float(phase.max_dbm),
                "bssid_counts": json_compact(phase.bssid_counts),
                "freq_counts": json_compact(phase.freq_counts),
                "invalid_reasons": json_compact(phase.invalid_reasons),
                "status": phase_context_verdict(phase, minimum_samples),
                "parse_errors": "; ".join(phase.parse_errors),
            }
        )
    write_csv(
        output_dir / "rssi_summary.csv",
        (
            "label",
            "source_file",
            "expected_percent",
            "n_valid",
            "n_invalid",
            "n_parse_errors",
            "median_dbm",
            "mean_dbm",
            "stdev_db",
            "min_dbm",
            "p10_dbm",
            "p90_dbm",
            "max_dbm",
            "bssid_counts",
            "freq_counts",
            "invalid_reasons",
            "status",
            "parse_errors",
        ),
        summary_rows,
    )
    write_csv(
        output_dir / "rssi_delta.csv",
        (
            "baseline_label",
            "target_label",
            "transition",
            "baseline_median_dbm",
            "target_median_dbm",
            "observed_drop_db",
            "minimum_drop_db",
            "verdict",
        ),
        deltas,
    )

    lines = [
        "# Client RSSI Analysis",
        "",
        "- Minimum valid samples per phase: {}".format(minimum_samples),
        "- Percentiles: linear interpolation over sorted samples",
        "- Standard deviation: sample standard deviation (`n-1`)",
        "",
        "## Phase statistics",
        "",
        "| Label | Valid | Invalid | Median (dBm) | P10 | P90 | BSSID(s) | Frequency(s) | Status |",
        "|---|---:|---:|---:|---:|---:|---|---|---|",
    ]
    for phase in phases:
        lines.append(
            "| {} | {} | {} | {} | {} | {} | {} | {} | {} |".format(
                markdown_escape(phase.label),
                phase.n_valid,
                phase.n_invalid,
                format_float(phase.median_dbm),
                format_float(phase.p10_dbm),
                format_float(phase.p90_dbm),
                markdown_escape(", ".join(phase.bssid_counts)),
                markdown_escape(", ".join(phase.freq_counts)),
                phase_context_verdict(phase, minimum_samples),
            )
        )
    lines.extend(
        [
            "",
            "## RSSI delta validation",
            "",
            "| Transition | Baseline median | Target median | Observed drop | Required drop | Verdict |",
            "|---|---:|---:|---:|---:|---|",
        ]
    )
    for delta in deltas:
        lines.append(
            "| {} → {} | {} | {} | {} | {} | {} |".format(
                markdown_escape(delta["baseline_label"]),
                markdown_escape(delta["target_label"]),
                delta["baseline_median_dbm"],
                delta["target_median_dbm"],
                delta["observed_drop_db"],
                delta["minimum_drop_db"],
                delta["verdict"],
            )
        )
    lines.extend(
        [
            "",
            "> Connected-client RSSI is supplementary OTA evidence; it is not an "
            "exact conducted TX-power measurement.",
            "",
        ]
    )
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "rssi_report.md").write_text("\n".join(lines), encoding="utf-8")


def determine_exit_code(
    phases: Sequence[RssiPhaseStats],
    deltas: Sequence[Mapping[str, object]],
    minimum_samples: int,
    strict: bool,
) -> int:
    phase_statuses = [phase_context_verdict(phase, minimum_samples) for phase in phases]
    verdicts = [str(delta["verdict"]) for delta in deltas]
    if "PARSE_FAILURE" in phase_statuses or "PARSE_FAILURE" in verdicts:
        return EXIT_PARSE_FAILURE
    if any(status.startswith("INVALID_CONTEXT") for status in phase_statuses):
        return EXIT_INVALID_CONTEXT
    if any(verdict.startswith("INVALID_CONTEXT") for verdict in verdicts):
        return EXIT_INVALID_CONTEXT
    if strict and any(
        verdict in (
            "FAIL_RSSI_NOT_DROPPED_ENOUGH",
            "INSUFFICIENT_VALID_SAMPLES",
            "INCONCLUSIVE_NO_THRESHOLD",
        )
        for verdict in verdicts
    ):
        return EXIT_RSSI_STRICT_FAIL
    return EXIT_OK


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--label",
        action="append",
        required=True,
        metavar="LABEL:PATH",
        help="phase label and RSSI CSV path; repeat for each phase",
    )
    parser.add_argument("--baseline-label", help="explicit baseline label")
    parser.add_argument("--config", help="expected_wtp_map.json path")
    parser.add_argument("--minimum-samples", type=int)
    parser.add_argument("--strict", action="store_true", help="fail on OTA failure")
    parser.add_argument("--output-dir", default=".")
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        specs = parse_label_specs(args.label)
        if len(specs) < 2:
            raise ValueError("at least two phases are required")
        config = load_config(args.config)
        minimum_samples = (
            args.minimum_samples
            if args.minimum_samples is not None
            else int(config.get(
                "minimum_valid_rssi_samples", DEFAULT_MIN_RSSI_SAMPLES
            ))
        )
        if minimum_samples <= 0:
            raise ValueError("minimum samples must be greater than zero")
        thresholds = dict(DEFAULT_THRESHOLDS)
        configured_thresholds = config.get("client_rssi_thresholds", {})
        if configured_thresholds:
            if not isinstance(configured_thresholds, dict):
                raise ValueError("client_rssi_thresholds must be an object")
            thresholds.update(
                {str(key): float(value)
                 for key, value in configured_thresholds.items()}
            )
    except (TypeError, ValueError) as error:
        print("ERROR: {}".format(error), file=sys.stderr)
        return EXIT_INVALID_ARGUMENT
    except FileNotFoundError as error:
        print("ERROR: missing config: {}".format(error), file=sys.stderr)
        return EXIT_MISSING_INPUT

    missing = [str(path) for _, path in specs if not path.is_file()]
    if missing:
        print("ERROR: missing input file(s): {}".format(", ".join(missing)),
              file=sys.stderr)
        return EXIT_MISSING_INPUT

    phases = [parse_rssi_csv(label, path) for label, path in specs]
    try:
        baseline_index = select_baseline_index(
            [phase.expected_percent for phase in phases],
            [phase.label for phase in phases],
            args.baseline_label,
        )
    except ValueError as error:
        print("ERROR: {}".format(error), file=sys.stderr)
        return EXIT_INVALID_ARGUMENT

    baseline = phases[baseline_index]
    deltas = [
        compare_rssi_phase(baseline, phase, thresholds, minimum_samples)
        for index, phase in enumerate(phases)
        if index != baseline_index
    ]
    output_dir = Path(args.output_dir)
    write_outputs(output_dir, phases, deltas, minimum_samples)
    exit_code = determine_exit_code(
        phases, deltas, minimum_samples, args.strict
    )
    print("Client RSSI analysis: {}".format(
        "PASS" if exit_code == EXIT_OK else "CHECK_REQUIRED"
    ))
    print("Outputs: {}".format(output_dir.resolve()))
    return exit_code


if __name__ == "__main__":
    sys.exit(main())

