import contextlib
import importlib.util
import io
import json
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("sync_roadmap", REPO / "scripts/sync-roadmap.py")
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)

LOCALES = {"defaultLocale": "de", "locales": {"de": {}, "en": {}}}
CHANGELOG = "# Changelog\n\n## [Unveröffentlicht]\n\n## [1.13.0] - 2026-12-05\n"


def text(value="Etwas Neues"):
    return {"de": value, "en": value}


def item(iid="x", column="next", **extra):
    data = {"id": iid, "column": column, "area": "sitzungen", "icon": "doc", "title": text(), "text": text()}
    if column == "now":
        data.update({"target_version": "1.14", "progress": "development"})
    data.update(extra)
    return data


class RoadmapTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.write("i18n/locales.json", LOCALES)
        self.write("CHANGELOG.md", CHANGELOG)

    def write(self, relative, data):
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")

    def source(self, items, **extra):
        data = {"published": False, "updated": "2026-12", "contact_email": "info@example.org", "items": items}
        data.update(extra)
        self.write(module.SOURCE, data)

    def run_main(self, *args):
        with contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()) as err:
            code = module.main([*args, "--root", str(self.root)])
        return code, out.getvalue() + err.getvalue()

    def test_valid_roadmap_generates_without_internal_target(self):
        self.source([item("a", "now"), item("b"), item("c", "later")])
        self.assertEqual(self.run_main()[0], 0)
        generated = json.loads((self.root / module.OUTPUT).read_text(encoding="utf-8"))
        self.assertFalse(generated["published"])
        self.assertEqual([i["id"] for i in generated["columns"]["now"]], ["a"])
        self.assertNotIn("target_version", generated["columns"]["now"][0])
        self.assertEqual(generated["columns"]["now"][0]["progress"], "development")
        self.assertEqual(self.run_main("--check")[0], 0)

    def test_released_target_leaves_now_with_reminder(self):
        self.source([item("a", "now", target_version="1.13"), item("b", "now")])
        code, output = self.run_main()
        self.assertEqual(code, 0)
        self.assertIn("a: 1.13 ist erschienen", output)
        generated = json.loads((self.root / module.OUTPUT).read_text(encoding="utf-8"))
        self.assertEqual([i["id"] for i in generated["columns"]["now"]], ["b"])

    def test_versions_dates_security_and_internals_are_rejected(self):
        self.source([
            item("a", title=text("Kommt mit 1.15")),
            item("b", text=text("Ab März 2027")),
            item("c", text=text("Schwachstelle beim Login schliessen")),
            item("d", text=text("Siehe backend/app/x.py und REGISTER.md")),
        ])
        _, errors = module.build(self.root)[:2]
        joined = "\n".join(errors)
        for label in ("Versionsnummer", "Jahr oder Datum", "Sicherheitsdetail", "interne Angabe"):
            self.assertIn(label, joined)

    def test_column_rules(self):
        self.source([
            item("a", "now", target_version=None),
            item("b", target_version="1.15"),
            item("c", area="sicherheit"),
            item("c"),
        ])
        joined = "\n".join(module.build(self.root)[1])
        self.assertIn("«now» braucht «target_version»", joined)
        self.assertIn("«target_version» nur in der Spalte «now»", joined)
        self.assertIn("«area» muss", joined)
        self.assertIn("«id» doppelt", joined)

    def test_missing_locale_fails(self):
        self.source([item(title={"de": "Nur Deutsch"})])
        self.assertTrue(any("Text für «en» fehlt" in e for e in module.build(self.root)[1]))


if __name__ == "__main__":
    unittest.main()
