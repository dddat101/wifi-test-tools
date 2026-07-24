import sys
import unittest
from pathlib import Path


TOOLS_DIR = Path(__file__).resolve().parents[1] / "tools"
sys.path.insert(0, str(TOOLS_DIR))

from common_wtp import (  # noqa: E402
    broadcom_percent_backoff_db,
    expected_percent_from_label,
    expected_target_delta_db,
    linear_percentile,
)


class CommonWtpTest(unittest.TestCase):
    def test_documented_bucket_values(self):
        expected = {
            100: 0.0,
            90: 0.5,
            80: 1.0,
            75: 1.0,
            70: 1.5,
            60: 2.25,
            50: 3.0,
            40: 4.0,
            30: 5.25,
            25: 5.25,
            20: 7.0,
            10: 10.0,
            0: 10.0,
        }
        for percent, backoff in expected.items():
            with self.subTest(percent=percent):
                self.assertEqual(broadcom_percent_backoff_db(percent), backoff)

    def test_bucket_boundaries(self):
        self.assertEqual(broadcom_percent_backoff_db(91), 0.0)
        self.assertEqual(broadcom_percent_backoff_db(90), 0.5)
        self.assertEqual(broadcom_percent_backoff_db(81), 0.5)
        self.assertEqual(broadcom_percent_backoff_db(80), 1.0)
        self.assertEqual(broadcom_percent_backoff_db(21), 5.25)
        self.assertEqual(broadcom_percent_backoff_db(20), 7.0)

    def test_invalid_percent(self):
        with self.assertRaises(ValueError):
            broadcom_percent_backoff_db(-1)
        with self.assertRaises(ValueError):
            broadcom_percent_backoff_db(101)
        with self.assertRaises(TypeError):
            broadcom_percent_backoff_db(25.0)

    def test_relative_delta(self):
        self.assertEqual(expected_target_delta_db(100, 25), -5.25)
        self.assertEqual(expected_target_delta_db(25, 100), 5.25)
        self.assertEqual(expected_target_delta_db(100, 100), 0.0)

    def test_label_percent(self):
        self.assertEqual(expected_percent_from_label("100"), 100)
        self.assertEqual(expected_percent_from_label("100_restore"), 100)
        self.assertEqual(expected_percent_from_label("25-kr"), 25)
        self.assertIsNone(expected_percent_from_label("restore"))
        self.assertIsNone(expected_percent_from_label("125_bad"))

    def test_linear_percentile(self):
        values = [1.0, 2.0, 3.0, 4.0, 5.0]
        self.assertEqual(linear_percentile(values, 0), 1.0)
        self.assertEqual(linear_percentile(values, 50), 3.0)
        self.assertEqual(linear_percentile(values, 100), 5.0)


if __name__ == "__main__":
    unittest.main()

