import sys
import csv
import tempfile
import unittest
from pathlib import Path


TOOLS_DIR = Path(__file__).resolve().parents[1] / "tools"
sys.path.insert(0, str(TOOLS_DIR))

import generate_wtp_report as report  # noqa: E402


class ReportTest(unittest.TestCase):
    def test_driver_pass_rssi_fail_is_inconclusive(self):
        driver_summary = [{"status": "OK"}]
        driver_delta = [{"verdict": "PASS"}]
        rssi_summary = [{"status": "OK"}]
        rssi_delta = [{"verdict": "FAIL_RSSI_NOT_DROPPED_ENOUGH"}]
        driver_state = report.determine_driver_state(
            driver_summary, driver_delta
        )
        rssi_state = report.determine_rssi_state(rssi_summary, rssi_delta)
        self.assertEqual(
            report.overall_verdict(driver_state, rssi_state),
            "DRIVER_PASS_OTA_INCONCLUSIVE",
        )

    def test_driver_fail_dominates(self):
        self.assertEqual(
            report.overall_verdict("FAIL_DRIVER_WTP", "PASS"),
            "FAIL_DRIVER_WTP",
        )

    def test_end_to_end_report_main(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            inputs = {
                "driver_summary.csv": (
                    [
                        "label",
                        "percent",
                        "ifname",
                        "bssid",
                        "chanspec",
                        "country",
                        "target_max_all_dbm",
                        "status",
                    ],
                    [["100", "100", "wl1", "aa:bb:cc:dd:ee:ff", "149/80",
                      "KR/909", "20.50;20.50", "OK"]],
                ),
                "driver_delta.csv": (
                    [
                        "baseline_label",
                        "target_label",
                        "observed_delta_all_db",
                        "expected_delta_db",
                        "tolerance_db",
                        "verdict",
                    ],
                    [["100", "25", "-5.25;-5.25", "-5.25", "0.25", "PASS"]],
                ),
                "rssi_summary.csv": (
                    [
                        "label",
                        "n_valid",
                        "n_invalid",
                        "median_dbm",
                        "p10_dbm",
                        "p90_dbm",
                        "status",
                    ],
                    [["100", "30", "0", "-50.00", "-51.00", "-49.00", "OK"]],
                ),
                "rssi_delta.csv": (
                    [
                        "baseline_label",
                        "target_label",
                        "observed_drop_db",
                        "minimum_drop_db",
                        "verdict",
                    ],
                    [["100", "25", "4.00", "3.00", "PASS_RSSI_DROPPED"]],
                ),
            }
            for filename, (header, rows) in inputs.items():
                with (root / filename).open(
                    "w", encoding="utf-8", newline=""
                ) as stream:
                    writer = csv.writer(stream, lineterminator="\n")
                    writer.writerow(header)
                    writer.writerows(rows)

            output = root / "wtp_validation_report.md"
            rc = report.main(
                [
                    "--driver-summary",
                    str(root / "driver_summary.csv"),
                    "--driver-delta",
                    str(root / "driver_delta.csv"),
                    "--rssi-summary",
                    str(root / "rssi_summary.csv"),
                    "--rssi-delta",
                    str(root / "rssi_delta.csv"),
                    "--out",
                    str(output),
                ]
            )
            self.assertEqual(rc, 0)
            self.assertIn("| Overall | PASS |", output.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
