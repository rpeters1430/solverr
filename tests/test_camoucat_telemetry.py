import importlib.util
import os
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

PROBE = """
import app.config
from camoucore.camoucat.product import PRODUCT
from camoucore.camoucat.telemetry import telemetry_enabled
print(telemetry_enabled(PRODUCT, None))
"""


@unittest.skipUnless(importlib.util.find_spec("camoucore"), "camoucat is not installed")
class CamoucatTelemetryDefaultTests(unittest.TestCase):
    """Camoucat reports anti-bot telemetry to api.camoufox.com unless told not to.
    Importing app.config must turn it off unless the operator opts in."""

    def _enabled(self, value):
        env = {k: v for k, v in os.environ.items() if k not in ("CAMOUCAT_TELEMETRY", "DO_NOT_TRACK")}
        if value is not None:
            env["CAMOUCAT_TELEMETRY"] = value
        out = subprocess.run(
            [sys.executable, "-c", PROBE], cwd=ROOT, env=env, capture_output=True, text=True, check=True
        )
        return out.stdout.strip().splitlines()[-1] == "True"

    def test_off_when_unset(self):
        self.assertFalse(self._enabled(None))

    def test_off_when_empty(self):
        self.assertFalse(self._enabled(""))

    def test_operator_can_opt_in(self):
        self.assertTrue(self._enabled("1"))


if __name__ == "__main__":
    unittest.main()
