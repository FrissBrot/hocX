import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path

CI = Path(__file__).resolve().parent.parent / "ci"


def load(name, filename):
    spec = importlib.util.spec_from_file_location(name, CI / filename)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


gate = load("release_gate", "release-gate.py")
sarif = load("audit_to_sarif", "audit-to-sarif.py")
R = (1, 14)

REGISTER = """| ID | Prio | Feststellung | Massnahme | Status | Version / Plan | Beleg |
|---|---|---|---|---|---|---|
| A-01 | P2 | x | M | offen | 1.14 (Prüfung 05.12.2026) | - |
| A-02 | P3 | x | M | geplant (1.15) | – | - |
| A-03 | P3 | x | M | umgesetzt (1.13.0) | – | - |
| A-04 | P1 | x | M | offen | – | - |
| A-05 | P2 | x | M | offen | nicht im Versionsplan | - |
| A-06 | P3 | x | M | akzeptiert (Grund) | 1.14 | - |
"""


class ReleaseGateTest(unittest.TestCase):
    def test_register_rules(self):
        res = gate.collect_register(REGISTER, R)
        by_id = {i.ident: i for i in res.items}
        self.assertTrue(gate.is_blocker(by_id["A-01"], R))  # fällig, Datum 05.12. ist keine Version
        self.assertTrue(gate.is_blocker(by_id["A-04"], R))  # P1 sperrt immer
        self.assertFalse(gate.is_blocker(by_id["A-02"], R))  # verschoben
        self.assertTrue(gate.is_deferred(by_id["A-02"], R))
        self.assertFalse(gate.is_blocker(by_id["A-05"], R))  # ohne Zielversion nicht fällig
        self.assertNotIn("A-03", by_id)
        self.assertNotIn("A-06", by_id)

    def test_pr_labels(self):
        prs = [
            {"number": 1, "ref": "nightly/bug-x", "labels": [], "body": ""},
            {"number": 2, "ref": "nightly/bug-y", "labels": ["schwere:mittel"], "body": ""},
            {"number": 3, "ref": "bug-z", "labels": ["schwere:tief", "zielversion:1.15"], "body": ""},
            {"number": 4, "ref": "feat/x", "labels": [], "body": ""},
            {"number": 5, "ref": "bug-q", "labels": ["schwere:hoch", "zielversion:2.0"], "body": ""},
            {"number": 6, "ref": "bug-w", "labels": ["schwere:mittel"], "body": "Zielversion: 1.16"},
        ]
        res = gate.collect_prs(prs)
        blocked = [i.ident for i in res.items if gate.is_blocker(i, R)]
        self.assertEqual(blocked, ["PR #1", "PR #2", "PR #5"])
        self.assertEqual(len(res.items), 5)

    def test_alerts_and_advisories(self):
        alerts = [{"number": 1, "rule": {"security_severity_level": "critical"}}, {"number": 2, "rule": {"severity": "note"}}]
        dismissed = [{"dismissed_comment": "Zielversion 1.15"}, {"dismissed_comment": "x"}]
        res = gate.collect_alerts("c", alerts, dismissed, R, "code")
        self.assertEqual([gate.is_blocker(i, R) for i in res.items], [True, True])
        self.assertEqual(res.deferred_dismissed, 1)
        adv = gate.collect_advisories([{"ghsa_id": "G", "severity": "low", "description": "Zielversion: 1.15"}])
        self.assertFalse(gate.is_blocker(adv.items[0], R))

    def test_output_has_no_identifiers(self):
        res = gate.collect_prs([{"number": 77, "ref": "bug-a", "labels": [], "body": ""}])
        text, blockers, unchecked = gate.render([res, gate.SourceResult("Advisories", checked=False, note="kein RELEASE_GATE_TOKEN")], R, False)
        self.assertEqual((blockers, unchecked), (1, 1))
        self.assertNotIn("77", text)
        self.assertIn("nicht geprüft", text)

    def test_version_parsing(self):
        for text in ("1.14", "v1.14.0", "release/1.14-int", "1.14.2"):
            self.assertEqual(gate.parse_version(text), (1, 14))
        with self.assertRaises(ValueError):
            gate.parse_version("main")


class SarifTest(unittest.TestCase):
    def test_pip_and_npm(self):
        pip = {"dependencies": [{"name": "a", "version": "1", "vulns": [{"id": "PYSEC-1", "fix_versions": ["2"]}]}]}
        npm = {"vulnerabilities": {"b": {"via": ["c", {"url": "https://github.com/advisories/GHSA-x", "severity": "high", "title": "t"}]}}}
        entries = sarif.from_pip("backend/requirements.txt", pip) + sarif.from_npm("frontend/package-lock.json", npm, set())
        doc = sarif.build(entries)
        self.assertEqual(len(doc["runs"][0]["results"]), 2)
        self.assertEqual(sarif.from_npm("f", npm, {"GHSA-x"}), [])
        json.dumps(doc)


if __name__ == "__main__":
    unittest.main()
