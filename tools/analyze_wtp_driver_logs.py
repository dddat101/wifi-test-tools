#!/usr/bin/env python3
"""Parse Broadcom wl logs and validate WTP target-power deltas."""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path
from typing import Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from common_wtp import (
    DEFAULT_TOLERANCE_DB,
    EXIT_DRIVER_FAIL,
    EXIT_INVALID_ARGUMENT,
    EXIT_INVALID_CONTEXT,
    EXIT_MISSING_INPUT,
    EXIT_OK,
    EXIT_PARSE_FAILURE,
    WtpDriverDelta,
    WtpDriverPhase,
    expected_percent_from_label,
    expected_target_delta_db,
    format_float,
    format_float_list,
    load_config,
    markdown_escape,
    parse_label_specs,
    select_baseline_index,
    write_csv,
)


FLOAT_RE = re.compile(r"[-+]?\d+(?:\.\d+)?")
MAC_RE = re.compile(r"\b(?:[0-9a-fA-F]{2}:){5}[0-9a-fA-F]{2}\b")

CRITICAL_FIELDS = (
    "ifname",
    "ssid",
    "bssid",
    "chanspec",
    "country",
    "percent",
    "target_max_dbm",
)


def parse_stable_sections(text: str) -> Dict[str, str]:
    sections: Dict[str, List[str]] = {}
    current: Optional[str] = None
    for raw_line in text.splitlines():
        begin = re.match(r"^### BEGIN:\s*(\S+)\s*$", raw_line)
        if begin is not None:
            current = begin.group(1)
            sections.setdefault(current, [])
            continue
        end = re.match(r"^### END:\s*(\S+)\s*$", raw_line)
        if end is not None:
            current = None
            continue
        if current is not None and not raw_line.startswith("### COMMAND:"):
            if not raw_line.startswith("### RC:"):
                sections[current].append(raw_line)
    return {name: "\n".join(lines).strip() for name, lines in sections.items()}


def parse_legacy_sections(text: str) -> Dict[str, str]:
    sections: Dict[str, List[str]] = {}
    current: Optional[str] = None
    for raw_line in text.splitlines():
        if raw_line.startswith("###"):
            command = re.search(
                r"\bwl\s+-i\s+\S+\s+([A-Za-z0-9_]+)\b", raw_line
            )
            if command is not None:
                current = command.group(1)
                sections.setdefault(current, [])
                continue
            if raw_line.startswith("### RC:"):
                current = None
                continue
        if current is not None:
            sections[current].append(raw_line)
    return {name: "\n".join(lines).strip() for name, lines in sections.items()}


def parse_sections(text: str) -> Dict[str, str]:
    sections = parse_stable_sections(text)
    if sections:
        return sections
    return parse_legacy_sections(text)


def parse_metadata(text: str) -> Dict[str, str]:
    metadata: Dict[str, str] = {}
    for match in re.finditer(r"^meta\.([A-Za-z0-9_]+)=(.*)$", text, re.MULTILINE):
        metadata[match.group(1)] = match.group(2).strip()
    return metadata


def first_data_line(section: str) -> str:
    for line in section.splitlines():
        value = line.strip()
        if not value:
            continue
        if value.lower().startswith(("wl:", "error:", "unsupported")):
            continue
        return value
    return ""


def parse_ssid(sections: Mapping[str, str], text: str) -> str:
    candidates = [sections.get("ssid", ""), sections.get("status", ""), text]
    patterns = (
        r'Current SSID:\s*"([^"]*)"',
        r'(?m)^SSID:\s*"([^"]*)"',
        r"(?m)^SSID:\s*(.+?)\s*$",
    )
    for candidate in candidates:
        for pattern in patterns:
            match = re.search(pattern, candidate)
            if match is not None:
                return match.group(1).strip()
    direct = first_data_line(sections.get("ssid", ""))
    return direct.strip('"')


def parse_bssid(sections: Mapping[str, str], text: str) -> str:
    for candidate in (sections.get("bssid", ""), sections.get("status", ""), text):
        match = MAC_RE.search(candidate)
        if match is not None:
            return match.group(0).lower()
    return ""


def parse_simple_field(
    sections: Mapping[str, str],
    section_name: str,
    fallback_patterns: Iterable[str],
    text: str,
) -> str:
    direct = first_data_line(sections.get(section_name, ""))
    if direct:
        return direct
    for pattern in fallback_patterns:
        match = re.search(pattern, text, re.MULTILINE)
        if match is not None:
            return match.group(1).strip()
    return ""


def parse_percent(section: str, text: str) -> Optional[int]:
    for line in section.splitlines():
        value = line.strip()
        if re.fullmatch(r"\d{1,3}", value):
            parsed = int(value)
            return parsed if 0 <= parsed <= 100 else None
    match = re.search(
        r"(?:txpwr_percent|tx power percent)[^0-9]{0,40}(\d{1,3})",
        text,
        re.IGNORECASE,
    )
    if match is None:
        return None
    parsed = int(match.group(1))
    return parsed if 0 <= parsed <= 100 else None


def parse_power_values(section: str, text: str, label_pattern: str) -> Tuple[float, ...]:
    for candidate in (section, text):
        match = re.search(label_pattern + r".*:\s*([^\r\n]+)", candidate, re.IGNORECASE)
        if match is not None:
            values = tuple(float(value) for value in FLOAT_RE.findall(match.group(1)))
            if values:
                return values
    direct = first_data_line(section)
    if direct:
        values = tuple(float(value) for value in FLOAT_RE.findall(direct))
        if values:
            return values
    return ()


def parse_qbss_utilization(text: str) -> Optional[float]:
    match = re.search(
        r"QBSS Channel Utilization[^\r\n]*?\(([0-9]+(?:\.[0-9]+)?)%\)",
        text,
        re.IGNORECASE,
    )
    if match is not None:
        return float(match.group(1))
    match = re.search(
        r"QBSS Channel Utilization\s*:\s*([0-9]+(?:\.[0-9]+)?)\s*%",
        text,
        re.IGNORECASE,
    )
    return float(match.group(1)) if match is not None else None


def parse_wtp_log(label: str, path: Path) -> WtpDriverPhase:
    text = path.read_text(encoding="utf-8", errors="replace")
    sections = parse_sections(text)
    metadata = parse_metadata(text)
    expected_percent = expected_percent_from_label(label)

    ifname = metadata.get("ifname", "")
    if not ifname:
        match = re.search(r"\bwl\s+-i\s+(\S+)", text)
        ifname = match.group(1) if match is not None else ""

    chanspec = parse_simple_field(
        sections,
        "chanspec",
        (r"(?m)^\s*Chanspec:\s*(.+)$", r"(?m)^\s*Channel:\s*(.+)$"),
        text,
    )
    country = parse_simple_field(
        sections,
        "country",
        (r"(?m)^\s*Country:\s*(.+)$", r"(?m)^country\s*=\s*(.+)$"),
        text,
    )
    percent = parse_percent(sections.get("txpwr_percent", ""), text)
    target_values = parse_power_values(
        sections.get("txpwr_target_max", ""),
        text,
        r"Maximum Tx Power Target",
    )
    adjusted_values = parse_power_values(
        sections.get("txpwr_adj_est", ""),
        text,
        r"Last adjusted est\. power",
    )

    phase = WtpDriverPhase(
        label=label,
        source_file=str(path),
        percent=percent,
        expected_percent=expected_percent,
        ifname=ifname,
        ssid=parse_ssid(sections, text),
        bssid=parse_bssid(sections, text),
        chanspec=chanspec,
        country=country,
        target_max_dbm=target_values,
        adj_est_dbm=adjusted_values,
        qbss_util_percent=parse_qbss_utilization(text),
    )

    for field_name in CRITICAL_FIELDS:
        value = getattr(phase, field_name)
        if value is None or value == "" or value == ():
            phase.parse_errors.append("missing critical field: {}".format(field_name))
    if expected_percent is None:
        phase.warnings.append(
            "label does not begin with a percent; readback-to-label check skipped"
        )
    elif percent is not None and percent != expected_percent:
        phase.warnings.append(
            "readback {} does not match label percent {}".format(
                percent, expected_percent
            )
        )
    return phase


def compare_context(
    baseline: WtpDriverPhase, target: WtpDriverPhase
) -> Tuple[str, ...]:
    errors: List[str] = []
    for field_name in ("ifname", "ssid", "chanspec", "country"):
        if getattr(baseline, field_name) != getattr(target, field_name):
            errors.append("{} mismatch".format(field_name))
    if baseline.bssid.lower() != target.bssid.lower():
        errors.append("bssid mismatch")
    if len(baseline.target_max_dbm) != len(target.target_max_dbm):
        errors.append("RF core count mismatch")
    return tuple(errors)


def compare_phase(
    baseline: WtpDriverPhase,
    target: WtpDriverPhase,
    tolerance_db: float,
) -> WtpDriverDelta:
    context_errors = compare_context(baseline, target)
    observed: Tuple[float, ...] = ()
    expected = 0.0
    max_error = 0.0

    if baseline.percent is not None and target.percent is not None:
        expected = expected_target_delta_db(baseline.percent, target.percent)
    if len(baseline.target_max_dbm) == len(target.target_max_dbm):
        observed = tuple(
            target_value - baseline_value
            for baseline_value, target_value in zip(
                baseline.target_max_dbm, target.target_max_dbm
            )
        )
        if observed:
            max_error = max(abs(value - expected) for value in observed)

    if baseline.parse_errors or target.parse_errors:
        verdict = "PARSE_FAILURE"
    elif context_errors:
        verdict = "INVALID_CONTEXT"
    elif (
        baseline.expected_percent is not None
        and baseline.percent != baseline.expected_percent
    ) or (
        target.expected_percent is not None
        and target.percent != target.expected_percent
    ):
        verdict = "FAIL_READBACK"
    elif not observed:
        verdict = "PARSE_FAILURE"
    elif max_error <= tolerance_db:
        verdict = "PASS"
    else:
        verdict = "FAIL_TARGET_DELTA"

    return WtpDriverDelta(
        baseline_label=baseline.label,
        target_label=target.label,
        baseline_percent=int(baseline.percent or 0),
        target_percent=int(target.percent or 0),
        observed_delta_db=observed,
        expected_delta_db=expected,
        tolerance_db=tolerance_db,
        max_abs_error_db=max_error,
        context_errors=context_errors,
        verdict=verdict,
    )


def phase_status(phase: WtpDriverPhase) -> str:
    if phase.parse_errors:
        return "PARSE_FAILURE"
    if (
        phase.expected_percent is not None
        and phase.percent != phase.expected_percent
    ):
        return "READBACK_MISMATCH"
    return "OK"


def write_outputs(
    output_dir: Path,
    phases: Sequence[WtpDriverPhase],
    deltas: Sequence[WtpDriverDelta],
    baseline: WtpDriverPhase,
) -> None:
    summary_path = output_dir / "wtp_driver_summary.csv"
    delta_path = output_dir / "wtp_driver_delta.csv"
    report_path = output_dir / "wtp_driver_report.md"

    summary_rows = []
    for phase in phases:
        summary_rows.append(
            {
                "label": phase.label,
                "source_file": phase.source_file,
                "percent": "" if phase.percent is None else phase.percent,
                "expected_percent": (
                    "" if phase.expected_percent is None else phase.expected_percent
                ),
                "ifname": phase.ifname,
                "ssid": phase.ssid,
                "bssid": phase.bssid,
                "chanspec": phase.chanspec,
                "country": phase.country,
                "target_max_core0_dbm": (
                    format_float(phase.target_max_dbm[0])
                    if len(phase.target_max_dbm) > 0
                    else ""
                ),
                "target_max_core1_dbm": (
                    format_float(phase.target_max_dbm[1])
                    if len(phase.target_max_dbm) > 1
                    else ""
                ),
                "target_max_all_dbm": format_float_list(phase.target_max_dbm),
                "adj_est_all_dbm": format_float_list(phase.adj_est_dbm),
                "qbss_util_percent": format_float(phase.qbss_util_percent),
                "status": phase_status(phase),
                "parse_errors": "; ".join(phase.parse_errors),
                "warnings": "; ".join(phase.warnings),
            }
        )
    write_csv(
        summary_path,
        (
            "label",
            "source_file",
            "percent",
            "expected_percent",
            "ifname",
            "ssid",
            "bssid",
            "chanspec",
            "country",
            "target_max_core0_dbm",
            "target_max_core1_dbm",
            "target_max_all_dbm",
            "adj_est_all_dbm",
            "qbss_util_percent",
            "status",
            "parse_errors",
            "warnings",
        ),
        summary_rows,
    )

    delta_rows = []
    for delta in deltas:
        delta_rows.append(
            {
                "baseline_label": delta.baseline_label,
                "target_label": delta.target_label,
                "baseline_percent": delta.baseline_percent,
                "target_percent": delta.target_percent,
                "observed_delta_core0_db": (
                    format_float(delta.observed_delta_db[0])
                    if len(delta.observed_delta_db) > 0
                    else ""
                ),
                "observed_delta_core1_db": (
                    format_float(delta.observed_delta_db[1])
                    if len(delta.observed_delta_db) > 1
                    else ""
                ),
                "observed_delta_all_db": format_float_list(delta.observed_delta_db),
                "expected_delta_db": format_float(delta.expected_delta_db),
                "tolerance_db": format_float(delta.tolerance_db),
                "max_abs_error_db": format_float(delta.max_abs_error_db),
                "context_errors": "; ".join(delta.context_errors),
                "verdict": delta.verdict,
            }
        )
    write_csv(
        delta_path,
        (
            "baseline_label",
            "target_label",
            "baseline_percent",
            "target_percent",
            "observed_delta_core0_db",
            "observed_delta_core1_db",
            "observed_delta_all_db",
            "expected_delta_db",
            "tolerance_db",
            "max_abs_error_db",
            "context_errors",
            "verdict",
        ),
        delta_rows,
    )

    lines = [
        "# WTP Driver Validation",
        "",
        "- Baseline: `{}` (readback: {}%)".format(
            markdown_escape(baseline.label), baseline.percent
        ),
        "- Primary metric: `wl txpwr_target_max`",
        "",
        "## Phase summary",
        "",
        "| Label | Readback | Interface | Chanspec | Country | Target max (dBm) | Status |",
        "|---|---:|---|---|---|---|---|",
    ]
    for phase in phases:
        lines.append(
            "| {} | {} | {} | {} | {} | {} | {} |".format(
                markdown_escape(phase.label),
                "" if phase.percent is None else phase.percent,
                markdown_escape(phase.ifname),
                markdown_escape(phase.chanspec),
                markdown_escape(phase.country),
                markdown_escape(format_float_list(phase.target_max_dbm)),
                phase_status(phase),
            )
        )
    lines.extend(
        [
            "",
            "## Delta validation",
            "",
            "| Transition | Observed per core (dB) | Expected (dB) | Max error (dB) | Verdict |",
            "|---|---|---:|---:|---|",
        ]
    )
    for delta in deltas:
        lines.append(
            "| {} → {} | {} | {} | {} | {} |".format(
                markdown_escape(delta.baseline_label),
                markdown_escape(delta.target_label),
                markdown_escape(format_float_list(delta.observed_delta_db)),
                format_float(delta.expected_delta_db),
                format_float(delta.max_abs_error_db),
                delta.verdict,
            )
        )
    lines.extend(
        [
            "",
            "> The expected delta uses the impl107 AC PHY quarter-dB bucket mapping, "
            "not `10*log10(percent/100)`.",
            "",
        ]
    )
    output_dir.mkdir(parents=True, exist_ok=True)
    report_path.write_text("\n".join(lines), encoding="utf-8")


def determine_exit_code(
    phases: Sequence[WtpDriverPhase], deltas: Sequence[WtpDriverDelta]
) -> int:
    if any(phase.parse_errors for phase in phases) or any(
        delta.verdict == "PARSE_FAILURE" for delta in deltas
    ):
        return EXIT_PARSE_FAILURE
    if any(delta.verdict == "INVALID_CONTEXT" for delta in deltas):
        return EXIT_INVALID_CONTEXT
    if any(delta.verdict != "PASS" for delta in deltas):
        return EXIT_DRIVER_FAIL
    return EXIT_OK


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--label",
        action="append",
        required=True,
        metavar="LABEL:PATH",
        help="phase label and wl log path; repeat for each phase",
    )
    parser.add_argument("--baseline-label", help="explicit baseline label")
    parser.add_argument(
        "--tolerance-db", type=float, help="allowed per-core delta error"
    )
    parser.add_argument("--config", help="expected_wtp_map.json path")
    parser.add_argument("--output-dir", default=".", help="report output directory")
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        specs = parse_label_specs(args.label)
        if len(specs) < 2:
            raise ValueError("at least two phases are required")
        config = load_config(args.config)
        tolerance = (
            args.tolerance_db
            if args.tolerance_db is not None
            else float(config.get("tolerance_db", DEFAULT_TOLERANCE_DB))
        )
        if tolerance < 0.0:
            raise ValueError("tolerance must be non-negative")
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

    phases = [parse_wtp_log(label, path) for label, path in specs]
    try:
        baseline_index = select_baseline_index(
            [phase.percent for phase in phases],
            [phase.label for phase in phases],
            args.baseline_label,
        )
    except ValueError as error:
        print("ERROR: {}".format(error), file=sys.stderr)
        return EXIT_INVALID_ARGUMENT

    baseline = phases[baseline_index]
    deltas = [
        compare_phase(baseline, phase, tolerance)
        for index, phase in enumerate(phases)
        if index != baseline_index
    ]
    output_dir = Path(args.output_dir)
    write_outputs(output_dir, phases, deltas, baseline)
    exit_code = determine_exit_code(phases, deltas)
    verdict = {
        EXIT_OK: "PASS",
        EXIT_PARSE_FAILURE: "PARSE_FAILURE",
        EXIT_INVALID_CONTEXT: "INVALID_TEST_CONTEXT",
        EXIT_DRIVER_FAIL: "FAIL_DRIVER_WTP",
    }.get(exit_code, "FAIL")
    print("Driver-side WTP verdict: {}".format(verdict))
    print("Outputs: {}".format(output_dir.resolve()))
    return exit_code


if __name__ == "__main__":
    sys.exit(main())

