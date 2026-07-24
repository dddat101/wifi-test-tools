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


if __name__ == "__main__":
    unittest.main()

