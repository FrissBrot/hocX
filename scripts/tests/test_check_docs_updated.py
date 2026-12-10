import importlib.util
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(SCRIPTS))
spec = importlib.util.spec_from_file_location("check_docs_updated", SCRIPTS / "check-docs-updated.py")
cdu = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cdu)

NEU = "---\nrubrik: Neu\n---\n- **Titel.** Text.\n"
FIX = "---\nrubrik: Behoben\n---\n- **Titel.** Text.\n"
DOC = "docs-site/docs/benutzer/todos.md"


class EvaluateTest(unittest.TestCase):
    def test_neu_ohne_doku_warnt(self):
        msgs = cdu.evaluate({"changelog.d/x.md": NEU}, ["changelog.d/x.md"])
        self.assertEqual(len(msgs), 1)
        self.assertIn("changelog.d/x.md", msgs[0])

    def test_neu_mit_doku_ok(self):
        self.assertEqual(cdu.evaluate({"changelog.d/x.md": NEU}, ["changelog.d/x.md", DOC]), [])

    def test_andere_rubrik_ok(self):
        self.assertEqual(cdu.evaluate({"changelog.d/x.md": FIX}, ["changelog.d/x.md"]), [])

    def test_begruendete_ausnahme_ok(self):
        text = NEU + "- Doku: nicht nötig – reine Betriebsfunktion\n"
        self.assertEqual(cdu.evaluate({"changelog.d/x.md": text}, []), [])

    def test_ausnahme_ohne_grund_gilt_nicht(self):
        text = NEU + "Doku: nicht nötig\n"
        self.assertEqual(len(cdu.evaluate({"changelog.d/x.md": text}, [])), 1)

    def test_ueberschrift_format(self):
        self.assertEqual(len(cdu.evaluate({"changelog.d/x.md": "### Neu\n- Text\n"}, [])), 1)


def git(root, *args):
    subprocess.run(["git", *args], cwd=root, check=True, capture_output=True)


class CliTest(unittest.TestCase):
    def test_diff_gegen_basis_exit_0_mit_warnung(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            git(root, "init", "-q", "-b", "main")
            git(root, "config", "user.email", "t@example.org")
            git(root, "config", "user.name", "t")
            (root / "changelog.d").mkdir()
            (root / "changelog.d" / "README.md").write_text("x")
            git(root, "add", "-A")
            git(root, "commit", "-qm", "base")
            git(root, "checkout", "-qb", "feat")
            (root / "changelog.d" / "neu.md").write_text(NEU, encoding="utf-8")
            git(root, "add", "-A")
            git(root, "commit", "-qm", "feat")
            run = subprocess.run([sys.executable, str(SCRIPTS / "check-docs-updated.py"), "--base", "main",
                                  "--root", str(root)], capture_output=True, text=True)
            self.assertEqual(run.returncode, 0)
            self.assertIn("::warning::changelog.d/neu.md", run.stdout)


if __name__ == "__main__":
    unittest.main()
