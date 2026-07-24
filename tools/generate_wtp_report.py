#!/usr/bin/env python3
"""Combine driver and client CSV outputs into one WTP validation report."""

from __future__ import annotations

import argparse
import csv
import sys
from pathlib import Path
from typing import Dict, List, Mapping, Optional, Sequence

from common_wtp import (
    EXIT_DRIVER_FAIL,
    EXIT_INVALID_ARGUMENT,
    EXIT_INVALID_CONTEXT,
    EXIT_MISSING_INPUT,
    EXIT_OK,
    EXIT_PARSE_FAILURE,
    EXIT_RSSI_STRICT_FAIL,
    markdown_escape,
)


def read_csv(path: Path) -> List[Dict[str, str]]:
    with path.open("r", encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        if reader.fieldnames is None:
            raise ValueError("CSV has no header: {}".format(path))
        return list(reader)


def require_columns(
    rows: Sequence[Mapping[str, str]],
    columns: Sequence[str],
    path: Path,
) -> None:
    if not rows:
        raise ValueError("CSV has no data rows: {}".format(path))
    missing = [column for column in columns if column not in rows[0]]
    if missing:
        raise ValueError(
            "{} is missing column(s): {}".format(path, ", ".join(missing))
        )


def determine_driver_state(
    summary: Sequence[Mapping[str, str]],
    deltas: Sequence[Mapping[str, str]],
) -> str:
    statuses = {row.get("status", "") for row in summary}
    verdicts = {row.get("verdict", "") for row in deltas}
    if "PARSE_FAILURE" in statuses or "PARSE_FAILURE" in verdicts:
        return "PARSE_FAILURE"
    if "INVALID_CONTEXT" in verdicts:
        return "INVALID_TEST_SETUP"
    if verdicts == {"PASS"} and statuses.issubset({"OK"}):
        return "PASS"
    return "FAIL_DRIVER_WTP"


def determine_rssi_state(
    summary: Sequence[Mapping[str, str]],
    deltas: Sequence[Mapping[str, str]],
) -> str:
    statuses = {row.get("status", "") for row in summary}
    verdicts = {row.get("verdict", "") for row in deltas}
    if "PARSE_FAILURE" in statuses or "PARSE_FAILURE" in verdicts:
        return "PARSE_FAILURE"
    if any(status.startswith("INVALID_CONTEXT") for status in statuses):
        return "INVALID_TEST_SETUP"
    if any(verdict.startswith("INVALID_CONTEXT") for verdict in verdicts):
        return "INVALID_TEST_SETUP"
    if verdicts and all(verdict == "PASS_RSSI_DROPPED" for verdict in verdicts):
        return "PASS"
    return "INCONCLUSIVE"


def overall_verdict(driver_state: str, rssi_state: str) -> str:
    if driver_state in ("PARSE_FAILURE", "INVALID_TEST_SETUP"):
        return driver_state
    if driver_state != "PASS":
        return "FAIL_DRIVER_WTP"
    if rssi_state in ("PARSE_FAILURE", "INVALID_TEST_SETUP"):
        return "INVALID_TEST_SETUP"
    if rssi_state == "PASS":
        return "PASS"
    return "DRIVER_PASS_OTA_INCONCLUSIVE"


def table_row(values: Sequence[object]) -> str:
    return "| " + " | ".join(markdown_escape(value) for value in values) + " |"


def generate_report(
    driver_summary: Sequence[Mapping[str, str]],
    driver_delta: Sequence[Mapping[str, str]],
    rssi_summary: Sequence[Mapping[str, str]],
    rssi_delta: Sequence[Mapping[str, str]],
) -> str:
    driver_state = determine_driver_state(driver_summary, driver_delta)
    rssi_state = determine_rssi_state(rssi_summary, rssi_delta)
    overall = overall_verdict(driver_state, rssi_state)

    lines = [
        "# WTP Validation Report",
        "",
        "## Result",
        "",
        table_row(("Layer", "Verdict")),
        "|---|---|",
        table_row(("Driver WTP", driver_state)),
        table_row(("Client RSSI", rssi_state)),
        table_row(("Overall", overall)),
        "",
        "The driver verdict is based on `txpwr_percent` readback and the "
        "per-core `txpwr_target_max` delta. Client RSSI is supplementary OTA "
        "evidence and cannot independently disprove correct driver-side WTP "
        "application.",
        "",
        "## Driver phases",
        "",
        table_row(
            (
                "Label",
                "Readback",
                "Interface",
                "BSSID",
                "Chanspec",
                "Country",
                "Target max (dBm)",
                "Status",
            )
        ),
        "|---|---:|---|---|---|---|---|---|",
    ]
    for row in driver_summary:
        lines.append(
            table_row(
                (
                    row.get("label", ""),
                    row.get("percent", ""),
                    row.get("ifname", ""),
                    row.get("bssid", ""),
                    row.get("chanspec", ""),
                    row.get("country", ""),
                    row.get("target_max_all_dbm", ""),
                    row.get("status", ""),
                )
            )
        )

    lines.extend(
        [
            "",
            "## Driver deltas",
            "",
            table_row(
                (
                    "Transition",
                    "Observed per core (dB)",
                    "Expected (dB)",
                    "Tolerance (dB)",
                    "Verdict",
                )
            ),
            "|---|---|---:|---:|---|",
        ]
    )
    for row in driver_delta:
        lines.append(
            table_row(
                (
                    "{} → {}".format(
                        row.get("baseline_label", ""), row.get("target_label", "")
                    ),
                    row.get("observed_delta_all_db", ""),
                    row.get("expected_delta_db", ""),
                    row.get("tolerance_db", ""),
                    row.get("verdict", ""),
                )
            )
        )

    lines.extend(
        [
            "",
            "## Client RSSI phases",
            "",
            table_row(
                (
                    "Label",
                    "Valid",
                    "Invalid",
                    "Median (dBm)",
                    "P10",
                    "P90",
                    "Status",
                )
            ),
            "|---|---:|---:|---:|---:|---:|---|",
        ]
    )
    for row in rssi_summary:
        lines.append(
            table_row(
                (
                    row.get("label", ""),
                    row.get("n_valid", ""),
                    row.get("n_invalid", ""),
                    row.get("median_dbm", ""),
                    row.get("p10_dbm", ""),
                    row.get("p90_dbm", ""),
                    row.get("status", ""),
                )
            )
        )

    lines.extend(
        [
            "",
            "## Client RSSI deltas",
            "",
            table_row(
                (
                    "Transition",
                    "Observed drop (dB)",
                    "Required drop (dB)",
                    "Verdict",
                )
            ),
            "|---|---:|---:|---|",
        ]
    )
    for row in rssi_delta:
        lines.append(
            table_row(
                (
                    "{} → {}".format(
                        row.get("baseline_label", ""), row.get("target_label", "")
                    ),
                    row.get("observed_drop_db", ""),
                    row.get("minimum_drop_db", ""),
                    row.get("verdict", ""),
                )
            )
        )

    lines.extend(
        [
            "",
            "## Interpretation constraints",
            "",
            "- `txpwr_target_max` is a driver/PHY target after board, CLM/PPR, "
            "and WTP processing; it is not a calibrated conducted-power reading.",
            "- `txpwr`/`txpwr1` can show the 31.75 dBm user-target sentinel when "
            "override is off and must not replace `txpwr_target_max` here.",
            "- Client RSSI can be distorted by smoothing, AGC, chain selection, "
            "multipath, rate changes, and sampling behavior.",
            "",
        ]
    )
    return "\n".join(lines)


def exit_code_for(overall: str, strict_ota: bool) -> int:
    if overall == "PARSE_FAILURE":
        return EXIT_PARSE_FAILURE
    if overall == "INVALID_TEST_SETUP":
        return EXIT_INVALID_CONTEXT
    if overall == "FAIL_DRIVER_WTP":
        return EXIT_DRIVER_FAIL
    if overall == "DRIVER_PASS_OTA_INCONCLUSIVE" and strict_ota:
        return EXIT_RSSI_STRICT_FAIL
    return EXIT_OK


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--driver-summary", required=True)
    parser.add_argument("--driver-delta", required=True)
    parser.add_argument("--rssi-summary", required=True)
    parser.add_argument("--rssi-delta", required=True)
    parser.add_argument("--out", default="wtp_validation_report.md")
    parser.add_argument("--strict-ota", action="store_true")
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    paths = {
        "driver_summary": Path(args.driver_summary),
        "driver_delta": Path(args.driver_delta),
        "rssi_summary": Path(args.rssi_summary),
        "rssi_delta": Path(args.rssi_delta),
    }
    missing = [str(path) for path in paths.values() if not path.is_file()]
    if missing:
        print("ERROR: missing input file(s): {}".format(", ".join(missing)),
              file=sys.stderr)
        return EXIT_MISSING_INPUT

    try:
        driver_summary = read_csv(paths["driver_summary"])
        driver_delta = read_csv(paths["driver_delta"])
        rssi_summary = read_csv(paths["rssi_summary"])
        rssi_delta = read_csv(paths["rssi_delta"])
        require_columns(
            driver_summary,
            ("label", "percent", "target_max_all_dbm", "status"),
            paths["driver_summary"],
        )
        require_columns(
            driver_delta,
            ("baseline_label", "target_label", "verdict"),
            paths["driver_delta"],
        )
        require_columns(
            rssi_summary,
            ("label", "median_dbm", "status"),
            paths["rssi_summary"],
        )
        require_columns(
            rssi_delta,
            ("baseline_label", "target_label", "verdict"),
            paths["rssi_delta"],
        )
    except (OSError, ValueError, csv.Error) as error:
        print("ERROR: {}".format(error), file=sys.stderr)
        return EXIT_PARSE_FAILURE

    report = generate_report(
        driver_summary, driver_delta, rssi_summary, rssi_delta
    )
    out_path = Path(args.out)
    try:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(report, encoding="utf-8")
    except OSError as error:
        print("ERROR: cannot write report: {}".format(error), file=sys.stderr)
        return EXIT_INVALID_ARGUMENT

    driver_state = determine_driver_state(driver_summary, driver_delta)
    rssi_state = determine_rssi_state(rssi_summary, rssi_delta)
    overall = overall_verdict(driver_state, rssi_state)
    print("Overall WTP verdict: {}".format(overall))
    print("Report: {}".format(out_path.resolve()))
    return exit_code_for(overall, args.strict_ota)


if __name__ == "__main__":
    sys.exit(main())

