import importlib.util
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "check-lock-ids.py"
REGISTER = '''
A = 909100001
LOCK_NAMESPACES = {"a": A, "b": 909100002}
BACKGROUND_LOCK_IDS = {"x": 202600003}
EXTERNAL_LOCK_IDS = {}
RESERVED_LOCK_IDS = {"y": 202600004}
MIRRORED_CONSTANTS = {"abgabebox-backend/app/db.py": {"UPLOAD": A}}
'''


def load(root: Path):
    spec = importlib.util.spec_from_file_location("check_lock_ids", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.ROOT = root
    return module


class CheckLockIdsTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.write("backend/app/core/lock_ids.py", REGISTER)

    def tearDown(self):
        self._tmp.cleanup()

    def write(self, rel: str, text: str):
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def run_checks(self) -> list[str]:
        module = load(self.root)
        register = module.load_register()
        problems, values = module.check_register(register)
        return problems + module.check_code(register, values)

    def test_clean(self):
        self.write("abgabebox-backend/app/db.py", "UPLOAD = 909100001\n")
        self.write("backend/app/x.py", "# 909100001 im Kommentar\nS = 'text 202600003'\n")
        self.assertEqual(self.run_checks(), [])

    def test_literal_outside_register_and_in_call(self):
        self.write("abgabebox-backend/app/db.py", "UPLOAD = 909100001\n")
        self.write("backend/app/x.py", "LOCK = 202600099\nq = 'SELECT pg_advisory_xact_lock(202600004)'\n")
        found = "\n".join(self.run_checks())
        self.assertIn("backend/app/x.py:1: Literal-Lock-ID 202600099", found)
        self.assertIn("Zahl direkt im Advisory-Lock-Aufruf", found)

    def test_mirror_value_mismatch_and_duplicate(self):
        self.write("abgabebox-backend/app/db.py", "UPLOAD = 909100009\n")
        self.write("backend/app/core/lock_ids.py", REGISTER.replace('"y": 202600004', '"y": 202600003'))
        found = "\n".join(self.run_checks())
        self.assertIn("UPLOAD muss 909100001 sein", found)
        self.assertIn("doppelt", found)


if __name__ == "__main__":
    unittest.main()
