import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import i18n_catalog as ic  # noqa: E402


class CatalogTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def put(self, rel: str, data):
        path = self.dir / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data), encoding="utf-8")

    def test_flat_and_folder_namespaces(self):
        self.put("a.json", {"x": "1"})
        self.put("b/one.json", {"p": {"q": "1"}})
        self.put("b/two.json", {"p": {"r": "2"}, "s": "3"})
        self.assertEqual(ic.namespace_names(self.dir), ["a", "b"])
        self.assertEqual(ic.load_catalog(self.dir), {"a": {"x": "1"}, "b": {"p": {"q": "1", "r": "2"}, "s": "3"}})

    def test_duplicate_key_is_error(self):
        self.put("b/one.json", {"p": {"q": "1"}})
        self.put("b/two.json", {"p": {"q": "2"}})
        with self.assertRaises(ic.CatalogError):
            ic.load_namespace(self.dir, "b")

    def test_file_and_folder_is_error(self):
        self.put("b.json", {"x": "1"})
        self.put("b/one.json", {"y": "1"})
        with self.assertRaises(ic.CatalogError):
            ic.load_namespace(self.dir, "b")


if __name__ == "__main__":
    unittest.main()
