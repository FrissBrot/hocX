import contextlib
import importlib.util
import io
import json
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("sync_website_content", REPO / "scripts/sync-website-content.py")
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)

LOCALES = {"defaultLocale": "de", "locales": {"de": {}, "en": {}}}
FEATURES = {"features": [{"code": "abgabebox"}]}
CHANGELOG = """# Changelog

## [Unveröffentlicht]

## [1.3.1] - 2026-03-02

### Behoben

- Fehler.

## [1.3.0] - 2026-03-01

### Neu

- **Etwas.** Text.

## [1.2.0] - 2026-02-01

### Neu

- **Alt.** Text.
"""


def entry(version: str, *, draft: bool = False, feature: str | None = None, en: bool = True) -> dict:
    texts = {"de": "Text", **({"en": "Text"} if en else {})}
    item = {"title": texts, "text": texts}
    if feature:
        item["feature"] = feature
    data = {"version": version, "title": texts, "items": [item]}
    if draft:
        data["draft"] = True
    return data


class WebsiteContentTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.write("i18n/locales.json", LOCALES)
        self.write("permissions/features.json", FEATURES)
        self.write("CHANGELOG.md", CHANGELOG)
        self.write("website/content/config.json", {"since": "1.3.0"})

    def write(self, relative: str, data) -> None:
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(data if isinstance(data, str) else json.dumps(data, ensure_ascii=False), encoding="utf-8")

    def run_sync(self, *args: str) -> tuple[int, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = module.main([*args, "--root", str(self.root)])
        return code, out.getvalue() + err.getvalue()

    def test_feature_release_without_content_blocks(self):
        code, output = self.run_sync("--check")
        self.assertEqual(code, 1)
        self.assertIn("1.3.0 ist im CHANGELOG veröffentlicht", output)
        # Patch-Versionen und Versionen vor «since» brauchen nichts
        self.assertNotIn("1.3.1", output)
        self.assertNotIn("1.2.0", output)

    def test_complete_content_generates_only_released_non_draft_versions(self):
        self.write("website/content/1.3.0.json", entry("1.3.0", feature="abgabebox"))
        self.write("website/content/1.4.0.json", entry("1.4.0", draft=True))
        code, output = self.run_sync()
        self.assertEqual(code, 0, output)
        generated = json.loads((self.root / module.OUTPUT).read_text(encoding="utf-8"))
        self.assertEqual([r["version"] for r in generated["releases"]], ["1.3.0"])
        self.assertEqual(generated["releases"][0]["date"], "2026-03-01")
        self.assertEqual(self.run_sync("--check")[0], 0)

    def test_missing_locale_unknown_feature_and_stale_output(self):
        self.write("website/content/1.3.0.json", entry("1.3.0", feature="gibt_es_nicht", en=False))
        code, output = self.run_sync("--check")
        self.assertEqual(code, 1)
        self.assertIn("Text für «en» fehlt", output)
        self.assertIn("Feature «gibt_es_nicht»", output)
        self.assertIn("nicht aktuell", output)

    def test_draft_of_released_version_and_released_flag_of_unreleased(self):
        self.write("website/content/1.3.0.json", entry("1.3.0", draft=True))
        self.write("website/content/1.4.0.json", entry("1.4.0"))
        code, output = self.run_sync("--check")
        self.assertEqual(code, 1)
        self.assertIn("noch ein Entwurf", output)
        self.assertIn("1.4.0 ist im CHANGELOG nicht veröffentlicht", output)

    def test_patch_version_file_is_rejected(self):
        self.write("website/content/1.3.0.json", entry("1.3.0"))
        self.write("website/content/1.3.1.json", entry("1.3.1"))
        code, output = self.run_sync()
        self.assertEqual(code, 1)
        self.assertIn("x.y.0", output)

    def test_hint_for_unreleased_features_without_draft(self):
        self.write("CHANGELOG.md", CHANGELOG.replace("## [Unveröffentlicht]\n", "## [Unveröffentlicht]\n\n### Neu\n\n- **Neu.** Text.\n"))
        self.write("website/content/1.3.0.json", entry("1.3.0"))
        code, output = self.run_sync()
        self.assertEqual(code, 0, output)
        self.assertIn("Entwurf website/content/1.4.0.json", output)

    def test_repository_content_is_consistent(self):
        code, output = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(code), contextlib.redirect_stderr(output):
            result = module.main(["--check", "--root", str(REPO)])
        self.assertEqual(result, 0, output.getvalue())


if __name__ == "__main__":
    unittest.main()
