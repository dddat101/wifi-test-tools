import csv
import sys
import tempfile
import unittest
from pathlib import Path


TOOLS_DIR = Path(__file__).resolve().parents[1] / "tools"
sys.path.insert(0, str(TOOLS_DIR))

import analyze_rssi as rssi  # noqa: E402


FIELDS = (
    "timestamp",
    "ifname",
    "valid",
    "validation_error",
    "bssid",
    "ssid",
    "freq_mhz",
    "signal_dbm",
)


def make_csv(
    path: Path,
    signals,
    bssid: str = "ca:fe:01:02:03:06",
    frequency: str = "2412",
) -> None:
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=FIELDS, lineterminator="\n")
        writer.writeheader()
        for index, signal in enumerate(signals):
            writer.writerow(
                {
                    "timestamp": str(index),
                    "ifname": "wlp3s0",
                    "valid": "1",
                    "validation_error": "",
                    "bssid": bssid,
                    "ssid": "U+Net0304",
                    "freq_mhz": frequency,
                    "signal_dbm": signal,
                }
            )


class RssiAnalysisTest(unittest.TestCase):
    def test_statistics_and_pass(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            baseline = root / "100.csv"
            target = root / "25.csv"
            make_csv(baseline, [-50] * 30)
            make_csv(target, [-54] * 30)
            rc = rssi.main(
                [
                    "--label",
                    "100:{}".format(baseline),
                    "--label",
                    "25:{}".format(target),
                    "--strict",
                    "--output-dir",
                    str(root / "out"),
                ]
            )
            self.assertEqual(rc, 0)
            phase = rssi.parse_rssi_csv("100", baseline)
            self.assertEqual(phase.n_valid, 30)
            self.assertEqual(phase.median_dbm, -50)

    def test_ota_fail_only_fails_in_strict_mode(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            baseline = root / "100.csv"
            target = root / "25.csv"
            make_csv(baseline, [-50] * 30)
            make_csv(target, [-51] * 30)
            common_args = [
                "--label",
                "100:{}".format(baseline),
                "--label",
                "25:{}".format(target),
                "--output-dir",
                str(root / "out"),
            ]
            self.assertEqual(rssi.main(common_args), 0)
            self.assertEqual(rssi.main(common_args + ["--strict"]), 6)

    def test_cross_phase_bssid_mismatch(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            baseline = root / "100.csv"
            target = root / "25.csv"
            make_csv(baseline, [-50] * 30)
            make_csv(target, [-54] * 30, bssid="ca:fe:01:02:03:07")
            rc = rssi.main(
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

    def test_insufficient_samples_strict(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            baseline = root / "100.csv"
            target = root / "25.csv"
            make_csv(baseline, [-50] * 5)
            make_csv(target, [-54] * 5)
            rc = rssi.main(
                [
                    "--label",
                    "100:{}".format(baseline),
                    "--label",
                    "25:{}".format(target),
                    "--strict",
                    "--output-dir",
                    str(root / "out"),
                ]
            )
            self.assertEqual(rc, 6)


if __name__ == "__main__":
    unittest.main()

