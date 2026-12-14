import json
import re
import unittest
from pathlib import Path


class TestRenovateConfig(unittest.TestCase):
    def test_solverr_image_updates_are_disabled(self):
        renovate_config = Path(__file__).resolve().parents[1] / "renovate.json"
        data = json.loads(renovate_config.read_text(encoding="utf-8"))

        self.assertIn("packageRules", data)
        matching_rules = [
            rule
            for rule in data["packageRules"]
            if "ghcr.io/rpeters1430/solverr" in rule.get("matchPackageNames", [])
        ]
        self.assertTrue(matching_rules, "Missing Renovate rule for solverr image")
        self.assertTrue(
            any(rule.get("enabled") is False for rule in matching_rules),
            "Renovate should ignore updates to ghcr.io/rpeters1430/solverr",
        )

    def test_python_version_is_restricted_below_3_15(self):
        renovate_config = Path(__file__).resolve().parents[1] / "renovate.json"
        data = json.loads(renovate_config.read_text(encoding="utf-8"))

        cases = {
            "python": (
                ("3.14.8", "3.14.11", "3.14.11-slim-trixie"),
                ("3.15.0", "3.15.3", "3.15.3-slim-trixie", "3.16.0", "4.0.0"),
            ),
            "actions/python-versions": (
                ("3.14.8", "3.14.11"),
                ("3.15.0", "3.15.3", "3.16.0", "4.0.0"),
            ),
        }
        for package, (permitted, blocked) in cases.items():
            with self.subTest(package=package):
                matching_rules = [
                    rule
                    for rule in data.get("packageRules", [])
                    if package in rule.get("matchPackageNames", [])
                    and "allowedVersions" in rule
                ]
                self.assertTrue(matching_rules, f"Missing version restriction for {package}")
                allowed = matching_rules[-1]["allowedVersions"]
                self.assertTrue(
                    allowed.startswith("/") and allowed.endswith("/"),
                    f"Expected a Renovate version regex for {package}",
                )
                pattern = re.compile(allowed[1:-1])
                for version in permitted:
                    self.assertIsNotNone(pattern.search(version), f"{package}: should allow {version}")
                for version in blocked:
                    self.assertIsNone(pattern.search(version), f"{package}: should block {version}")


if __name__ == "__main__":
    unittest.main()
