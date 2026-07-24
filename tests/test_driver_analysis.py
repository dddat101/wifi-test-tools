import csv
import sys
import tempfile
import unittest
from pathlib import Path


TOOLS_DIR = Path(__file__).resolve().parents[1] / "tools"
sys.path.insert(0, str(TOOLS_DIR))

import analyze_wtp_driver_logs as driver  # noqa: E402


def make_log(
    path: Path,
    percent: int,
    target: str,
    bssid: str = "ca:fe:01:02:03:06",
) -> None:
    sections = {
        "ssid": 'Current SSID: "U+Net0304"',
        "bssid": bssid,
        "chanspec": "6 (0x1006)",
        "country": "KR/909",
        "status": (
            'SSID: "U+Net0304"\n'
            "Mode: Managed Channel: 6\n"
            "BSSID: {}".format(bssid)
        ),
        "txpwr_percent": str(percent),
        "txpwr_target_max": (
            "Maximum Tx Power Target (chanspec:0x1006):      {}".format(target)
        ),
        "txpwr_adj_est": (
            "Last adjusted est. power (chanspec:0x1006):     20.00 20.00"
        ),
    }
    lines = [
        "meta.format_version=1",
        "meta.ifname=wl2",
        "meta.label={}".format(percent),
    ]
    for name, body in sections.items():
        lines.extend(
            (
                "### BEGIN: {}".format(name),
                "### COMMAND: wl -i wl2 {}".format(name),
                body,
                "### RC: 0",
                "### END: {}".format(name),
            )
        )
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


class DriverAnalysisTest(unittest.TestCase):
    def test_parser_reads_structured_log(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "wtp.log"
            make_log(path, 25, "13.25 13.25")
            phase = driver.parse_wtp_log("25", path)
            self.assertEqual(phase.ifname, "wl2")
            self.assertEqual(phase.ssid, "U+Net0304")
            self.assertEqual(phase.bssid, "ca:fe:01:02:03:06")
            self.assertEqual(phase.percent, 25)
            self.assertEqual(phase.target_max_dbm, (13.25, 13.25))
            self.assertEqual(phase.parse_errors, [])

    def test_parser_reads_legacy_command_markers(self):
        text = """\
### wl -i wl1 ssid
Current SSID: "U+NetAAAA_5G"
### RC: 0
### wl -i wl1 bssid
ca:fe:ba:be:aa:b0
### RC: 0
### wl -i wl1 chanspec
149/80 (0xe09b)
### RC: 0
### wl -i wl1 country
KR/909
### RC: 0
### wl -i wl1 txpwr_percent
25
### RC: 0
### wl -i wl1 txpwr_target_max
Maximum Tx Power Target (chanspec:0xe09b): 15.25 15.25
### RC: 0
"""
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "legacy.log"
            path.write_text(text, encoding="utf-8")
            phase = driver.parse_wtp_log("25", path)
            self.assertEqual(phase.ifname, "wl1")
            self.assertEqual(phase.percent, 25)
            self.assertEqual(phase.target_max_dbm, (15.25, 15.25))
            self.assertEqual(phase.parse_errors, [])

    def test_integration_pass_and_csv(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            baseline = root / "100.log"
            target = root / "25.log"
            output = root / "out"
            make_log(baseline, 100, "18.50 18.50")
            make_log(target, 25, "13.25 13.25")
            rc = driver.main(
                [
                    "--label",
                    "100:{}".format(baseline),
                    "--label",
                    "25:{}".format(target),
                    "--output-dir",
                    str(output),
                ]
            )
            self.assertEqual(rc, 0)
            with (output / "wtp_driver_delta.csv").open(
                encoding="utf-8", newline=""
            ) as stream:
                row = next(csv.DictReader(stream))
            self.assertEqual(row["observed_delta_all_db"], "-5.25;-5.25")
            self.assertEqual(row["expected_delta_db"], "-5.25")
            self.assertEqual(row["verdict"], "PASS")

    def test_context_mismatch_exit_code(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            baseline = root / "100.log"
            target = root / "25.log"
            make_log(baseline, 100, "18.50 18.50")
            make_log(target, 25, "13.25 13.25", bssid="ca:fe:01:02:03:07")
            rc = driver.main(
                [
                    "--label",
                    "100:{}".format(baseline),
                    "--label",
                    "25:{}".format(target),
                    "--output-dir",
                    str(root / "out"),
                ]
            )
            self.assertEqual(rc, 4)

    def test_readback_mismatch_is_driver_fail(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            baseline = root / "100.log"
            target = root / "25.log"
            make_log(baseline, 100, "18.50 18.50")
            make_log(target, 50, "15.50 15.50")
            rc = driver.main(
                [
                    "--label",
                    "100:{}".format(baseline),
                    "--label",
                    "25:{}".format(target),
                    "--output-dir",
                    str(root / "out"),
                ]
            )
            self.assertEqual(rc, 5)


if __name__ == "__main__":
    unittest.main()
