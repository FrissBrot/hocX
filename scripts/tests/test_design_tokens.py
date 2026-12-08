"""Tests fuer scripts/export-design-tokens.py und scripts/check-design-contrast.py (hocX 2.0)."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def run(*args):
    return subprocess.run([sys.executable, *args], cwd=ROOT, capture_output=True, text=True)


class DesignTokensTests(unittest.TestCase):
    def test_export_vollstaendig(self):
        r = run("scripts/export-design-tokens.py", "--check")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_export_struktur(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "tokens.json"
            r = run("scripts/export-design-tokens.py", str(out))
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            data = json.loads(out.read_text())
        names = {t["name"]: t["value"] for t in data["color"]["tokens"]}
        self.assertEqual(names["accent"]["light"], "#2563eb")
        self.assertEqual(names["info"], {"light": "{accent}"})
        self.assertEqual(names["on-solid"]["dark"], "#0b1626")
        self.assertEqual([t["value"] for t in data["leading"]["tokens"]], [1, 1.15, 1.3, 1.5, 1.65])
        self.assertIn("Source Serif 4", data["type"]["families"]["serif"])

    def test_diff_gegen_sich_selbst_leer(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "tokens.json"
            run("scripts/export-design-tokens.py", str(out))
            r = run("scripts/export-design-tokens.py", "--diff", str(out))
            self.assertEqual(r.returncode, 0, r.stdout)

    def test_kontrast(self):
        r = run("scripts/check-design-contrast.py")
        self.assertEqual(r.returncode, 0, r.stdout)


if __name__ == "__main__":
    unittest.main()
