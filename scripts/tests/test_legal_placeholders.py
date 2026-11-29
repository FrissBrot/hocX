import contextlib
import importlib.util
import io
import json
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("check_legal_placeholders", REPO / "scripts/check-legal-placeholders.py")
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)

FILLED = {"privacy": {"title": "Datenschutz", "sections": [{"body": "Betreiberin ist die Muster GmbH."}]}}
OPEN = {"privacy": {"title": "Datenschutz", "sections": [{"body": "Hosting: [[BITTE ERGÄNZEN: Anbieter und Standort]] und [[BITTE ERGÄNZEN: SMTP]]."}]}}


class LegalPlaceholderTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)

    def write(self, relative: str, data) -> None:
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(data if isinstance(data, str) else json.dumps(data, ensure_ascii=False), encoding="utf-8")

    def run_check(self, *, release: bool) -> tuple[int, str]:
        out = io.StringIO()
        with contextlib.redirect_stdout(io.StringIO()):
            code = module.run(self.root, release=release, out=out)
        return code, out.getvalue()

    def test_filled_texts_pass_in_both_modes(self):
        self.write("frontend/messages/de/legal.json", FILLED)
        for release in (False, True):
            code, output = self.run_check(release=release)
            self.assertEqual(code, 0)
            self.assertIn("ok", output)

    def test_ci_mode_only_warns(self):
        self.write("frontend/messages/de/legal.json", OPEN)
        code, output = self.run_check(release=False)
        self.assertEqual(code, 0)
        self.assertIn("WARNUNG - 2 Platzhalter in 1 Datei(en)", output)
        self.assertIn("privacy.sections[0].body: [[BITTE ERGÄNZEN: Anbieter und Standort]]", output)

    def test_release_blocks_once_the_switch_file_is_gone(self):
        self.write("frontend/messages/de/legal.json", FILLED)
        self.write("frontend/messages/fr/legal.json", OPEN)
        code, output = self.run_check(release=True)
        self.assertEqual(code, 1)
        self.assertIn("FEHLER", output)
        self.assertIn("frontend/messages/fr/legal.json: 2 Platzhalter", output)

    def test_release_only_warns_while_the_switch_file_exists(self):
        self.write("frontend/messages/de/legal.json", OPEN)
        self.write(module.ALLOW_FILE, "noch offen")
        code, output = self.run_check(release=True)
        self.assertEqual(code, 0)
        self.assertIn("WARNUNG", output)
        self.assertIn(module.ALLOW_FILE, output)

    def test_every_locale_is_checked_not_only_the_default(self):
        self.write("frontend/messages/de/legal.json", FILLED)
        self.write("frontend/messages/it/legal.json", OPEN)
        findings = module.find_placeholders(self.root)
        self.assertEqual({finding.file for finding in findings}, {"frontend/messages/it/legal.json"})

    def test_other_namespaces_of_the_main_frontend_are_not_legal_texts(self):
        self.write("frontend/messages/de/legal.json", FILLED)
        self.write("frontend/messages/de/common.json", {"hint": "Matrix [[1, 2], [3, 4]]"})
        self.assertEqual(module.find_placeholders(self.root), [])

    def test_abgabebox_texts_are_checked(self):
        self.write("abgabebox-frontend/messages/de/abgabebox.json", {"privacy": {"notice": "Kontakt: [[BITTE ERGÄNZEN: E-Mail]]"}})
        findings = module.find_placeholders(self.root)
        self.assertEqual([(f.file, f.key, f.placeholder) for f in findings],
                         [("abgabebox-frontend/messages/de/abgabebox.json", "privacy.notice", "BITTE ERGÄNZEN: E-Mail")])

    def test_unclosed_marker_and_broken_file_count_as_findings(self):
        self.write("frontend/messages/de/legal.json", {"terms": {"body": "Gerichtsstand [[BITTE ERGÄNZEN"}})
        self.write("frontend/messages/en/legal.json", "{ kaputt")
        findings = module.find_placeholders(self.root)
        self.assertEqual(len(findings), 2)
        self.assertEqual(self.run_check(release=True)[0], 1)

    def test_main_reads_root_and_release_flag(self):
        self.write("frontend/messages/de/legal.json", OPEN)
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(module.main(["--root", str(self.root)]), 0)
            self.assertEqual(module.main(["--root", str(self.root), "--release"]), 1)

    def test_repository_has_no_placeholders_and_the_lock_is_armed(self):
        """Im Repo selbst (seit 2026-11-28): alle Rechtstexte gefüllt, der Schalter ist entfernt -
        die Release-Sperre ist scharf, und ein neuer Platzhalter liesse diesen Test scheitern."""
        self.assertEqual(module.find_placeholders(REPO), [])
        self.assertFalse(module.allowed(REPO), f"{module.ALLOW_FILE} darf nicht mehr existieren")
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(module.run(REPO, release=True, out=io.StringIO()), 0)


if __name__ == "__main__":
    unittest.main()
