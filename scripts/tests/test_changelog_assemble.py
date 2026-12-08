import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(SCRIPTS))
import changelog_fragments as cf  # noqa: E402
import release_notes  # noqa: E402

CHANGELOG = "# Changelog\n\n## [Unveröffentlicht]\n\n<!-- Hinweis -->\n\n## [1.0.0] - 2026-01-01\n\n### Neu\n\n- Alt\n"


def run(root: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(SCRIPTS / "changelog-assemble.py"), "--root", str(root), *args],
                          capture_output=True, text=True)


class ChangelogAssembleTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        (self.root / "changelog.d").mkdir()
        (self.root / "CHANGELOG.md").write_text(CHANGELOG, encoding="utf-8")

    def tearDown(self):
        self._tmp.cleanup()

    def frag(self, name: str, text: str):
        (self.root / "changelog.d" / name).write_text(text, encoding="utf-8")

    def test_preview_orders_rubriken_and_writes_nothing(self):
        self.frag("b.md", "---\nrubrik: Behoben\n---\n- B\n")
        self.frag("a.md", "### Neu\n\n- A\n")
        result = run(self.root, "--preview")
        self.assertEqual(result.returncode, 0)
        self.assertLess(result.stdout.index("### Neu"), result.stdout.index("### Behoben"))
        self.assertEqual((self.root / "CHANGELOG.md").read_text(encoding="utf-8"), CHANGELOG)

    def test_check_rejects_bad_rubrik_and_empty(self):
        self.frag("x.md", "---\nrubrik: Foo\n---\n- X\n")
        self.frag("y.md", "---\nrubrik: Neu\n---\n")
        result = run(self.root, "--check")
        self.assertEqual(result.returncode, 1)
        self.assertIn("ungültig", result.stderr)
        self.assertIn("leer", result.stderr)

    def test_release_inserts_section_and_deletes_fragments(self):
        self.frag("a.md", "---\nrubrik: Neu\n---\n- A\n")
        self.assertEqual(run(self.root, "--release", "1.1.0", "--date", "2026-02-02").returncode, 0)
        text = (self.root / "CHANGELOG.md").read_text(encoding="utf-8")
        self.assertLess(text.index("## [1.1.0] - 2026-02-02"), text.index("## [1.0.0]"))
        self.assertEqual(cf.fragment_paths(self.root), [])
        self.assertEqual(release_notes.release_version(text, self.root), "v1.1.0")

    def test_fragments_block_release_candidate(self):
        self.frag("a.md", "---\nrubrik: Neu\n---\n- A\n")
        with self.assertRaises(ValueError):
            release_notes.release_version(CHANGELOG.replace("<!-- Hinweis -->", ""), self.root)
        (self.root / "changelog.d" / "a.md").unlink()
        self.assertEqual(release_notes.release_version(CHANGELOG, self.root), "v1.0.0")


if __name__ == "__main__":
    unittest.main()
