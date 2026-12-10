import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(SCRIPTS))
import migration_chain as mc  # noqa: E402


def mig(revision: str, down: str | None, filename: str | None = None) -> Path:
    return Path(filename or f"{revision}.py"), f'revision = "{revision}"\ndown_revision = {f"{chr(34)}{down}{chr(34)}" if down else "None"}\n'


class MigrationChainTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        (self.root / mc.VERSIONS).mkdir(parents=True)
        (self.root / "backend/tests").mkdir(parents=True)

    def tearDown(self):
        self._tmp.cleanup()

    def write(self, *migrations):
        for name, text in migrations:
            (self.root / mc.VERSIONS / name).write_text(text, encoding="utf-8")

    def test_valid_chain_and_next_number(self):
        self.write(mig("0200_a", None), mig("0850_b", "0200_a"))
        chain = mc.read_chain(self.root)
        self.assertEqual(mc.problems(chain), [])
        self.assertEqual(mc.heads(chain), ["0850_b"])
        self.assertEqual(mc.next_number(chain), 860)

    def test_two_heads_and_filename_mismatch(self):
        self.write(mig("0200_a", None), mig("0300_b", "0200_a"), mig("0300_c", "0200_a"), mig("0310_d", "0300_b", "0311_d.py"))
        found = "\n".join(mc.problems(mc.read_chain(self.root)))
        self.assertIn("Verzweigung nach 0200_a", found)
        self.assertIn("Dateiname muss der revision entsprechen", found)
        self.assertIn("genau ein Head", found)

    def test_new_migration_script(self):
        self.write(mig("0200_a", None), mig("0850_b", "0200_a"))
        result = subprocess.run([sys.executable, str(SCRIPTS / "new-migration.py"), "neu_x", "--root", str(self.root)], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        created = (self.root / mc.VERSIONS / "0860_neu_x.py").read_text(encoding="utf-8")
        self.assertIn('down_revision = "0850_b"', created)
        self.assertTrue((self.root / "backend/tests/test_migration_0860_neu_x.py").exists())
        self.assertEqual(mc.problems(mc.read_chain(self.root)), [])


if __name__ == "__main__":
    unittest.main()
