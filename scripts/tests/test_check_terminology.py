"""Tests für scripts/check-terminology.py (Begriffsliste i18n/terminology.json, «Organisation» statt «Verein»)."""
import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path

spec = importlib.util.spec_from_file_location("check_terminology", Path(__file__).resolve().parents[1] / "check-terminology.py")
module = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = module
spec.loader.exec_module(module)

CONFIG = {
    "terms": {
        "de": [{"pattern": "\\b\\w*?verein(?:s\\w*|e[ns]?)?\\b", "replacement": "Organisation"}],
        "en": [{"pattern": "\\bclubs?\\b", "replacement": "organisation"}],
    },
    "exceptions": {
        "keys": [{"file": "frontend/messages/*/legal.json", "keys": ["privacy.*"]}],
        "phrases": ["Scharjahr (Jugendverband)"],
    },
}


class TerminologyTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.write("i18n/terminology.json", json.dumps(CONFIG))

    def tearDown(self):
        self._tmp.cleanup()

    def write(self, rel: str, text: str) -> None:
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def findings(self, only=None):
        return [(f.path, f.where, f.word) for f in module.check(self.root, only)]

    def test_messages_report_file_key_and_word_with_word_boundaries(self):
        self.write("frontend/messages/de/settings.json", json.dumps({
            "a": {"b": "Daten deines Vereins", "c": "Vereinsdaten exportieren"},
            "ok": "Vereinbarung, vereinheitlichen, vereint, Organisation",
            "partner": "Partnerverein",
        }))
        self.assertEqual(self.findings(), [
            ("frontend/messages/de/settings.json", "a.b", "Vereins"),
            ("frontend/messages/de/settings.json", "a.c", "Vereinsdaten"),
            ("frontend/messages/de/settings.json", "partner", "Partnerverein"),
        ])

    def test_locale_specific_terms(self):
        self.write("frontend/messages/en/common.json", json.dumps({"x": "Your club", "y": "Clubhouse"}))
        self.write("frontend/messages/fr/common.json", json.dumps({"x": "club"}))  # keine fr-Regel
        self.assertEqual(self.findings(), [("frontend/messages/en/common.json", "x", "club")])

    def test_legal_body_and_phrases_are_exempt(self):
        self.write("frontend/messages/de/legal.json", json.dumps({"privacy": {"p": "der Verein"}, "nav": {"t": "Verein"}}))
        self.write("frontend/messages/de/cycles.json", json.dumps({"preset": "Scharjahr (Jugendverband)"}))
        self.assertEqual(self.findings(), [("frontend/messages/de/legal.json", "nav.t", "Verein")])

    def test_python_only_string_literals_not_comments_or_docstrings(self):
        self.write("backend/app/notifications/x.py", '"""Modul für Vereine."""\n# Kommentar zum Verein\nTITLE = "Neuer Verein"\n')
        self.assertEqual(self.findings(), [("backend/app/notifications/x.py", "3", "Verein")])

    def test_markdown_skips_code_and_link_targets(self):
        self.write("docs-site/docs/benutzer/a.md", "Text zum Verein\n```\nVerein\n```\n[Link](/ihr-verein) `Verein`\n")
        self.assertEqual(self.findings(), [("docs-site/docs/benutzer/a.md", "1", "Verein")])

    def test_website_content_uses_locale_of_the_key(self):
        self.write("website/content/1.0.0.json", json.dumps({"title": {"de": "Für jeden Verein", "en": "For every club"}}))
        self.assertEqual(self.findings(), [
            ("website/content/1.0.0.json", "title.de", "Verein"),
            ("website/content/1.0.0.json", "title.en", "club"),
        ])

    def test_only_given_files_and_exit_code(self):
        self.write("frontend/messages/de/a.json", json.dumps({"x": "Verein"}))
        self.write("frontend/messages/de/b.json", json.dumps({"x": "Organisation"}))
        self.assertEqual(module.main(["--root", str(self.root), "frontend/messages/de/b.json"]), 0)
        self.assertEqual(module.main(["--root", str(self.root)]), 1)


if __name__ == "__main__":
    unittest.main()
