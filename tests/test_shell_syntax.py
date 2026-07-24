import subprocess
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class ShellSyntaxTest(unittest.TestCase):
    def test_posix_shell_syntax(self):
        scripts = sorted((ROOT / "dut").glob("*.sh"))
        scripts += sorted((ROOT / "client").glob("*.sh"))
        self.assertTrue(scripts)
        for script in scripts:
            with self.subTest(script=script.name):
                result = subprocess.run(
                    ["/bin/sh", "-n", str(script)],
                    check=False,
                    capture_output=True,
                    text=True,
                )
                self.assertEqual(result.returncode, 0, result.stderr)

    def test_common_client_logging(self):
        import tempfile

        common_client = ROOT / "client" / "common_client.sh"
        with tempfile.NamedTemporaryFile(mode="w+", delete=False) as tf:
            log_file_path = tf.name

        cmd = f""". "{common_client}"
log "Connecting band=2g"
log "ERROR: invalid frequency: 5200"
log_warn "Low signal"
log_debug "Hidden debug"
LOG_LEVEL=DEBUG log_debug "Visible debug"
CLIENT_LOG_FILE="{log_file_path}" log_error "File test error"
"""
        try:
            result = subprocess.run(
                ["/bin/sh", "-c", cmd],
                check=False,
                capture_output=True,
                text=True,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("[INFO] Connecting band=2g", result.stderr)
            self.assertIn("[ERROR] invalid frequency: 5200", result.stderr)
            self.assertIn("[WARN] Low signal", result.stderr)
            self.assertNotIn("[DEBUG] Hidden debug", result.stderr)
            self.assertIn("[DEBUG] Visible debug", result.stderr)
            self.assertIn("[ERROR] File test error", result.stderr)

            with open(log_file_path, "r") as f:
                content = f.read()
            self.assertIn("[ERROR] File test error", content)
        finally:
            Path(log_file_path).unlink(missing_ok=True)

    def test_collect_client_rssi_logging(self):
        script = ROOT / "client" / "collect_client_rssi.sh"
        result = subprocess.run(
            ["/bin/sh", str(script), "wlan0", "invalid_mac", "2412", "/tmp/out.csv"],
            check=False,
            capture_output=True,
            text=True,
        )
        self.assertEqual(result.returncode, 1)
        self.assertIn("[ERROR] invalid expected BSSID: invalid_mac", result.stderr)

    def test_collect_3band_rssi_phase_logging(self):
        script = ROOT / "client" / "collect_3band_rssi_phase.sh"
        result = subprocess.run(
            ["/bin/sh", str(script)],
            env={"PHASE": ""},
            check=False,
            capture_output=True,
            text=True,
        )
        self.assertEqual(result.returncode, 1)
        self.assertIn("[ERROR] PHASE is required", result.stderr)


if __name__ == "__main__":
    unittest.main()

