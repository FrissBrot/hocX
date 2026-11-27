"""Tests für scripts/check-css-scopes.py (Bereichs-CSS je Route, design/DESIGN.md Abschnitt 10)."""
import importlib.util
import sys
import tempfile
import unittest
from pathlib import Path

spec = importlib.util.spec_from_file_location("check_css_scopes", Path(__file__).resolve().parents[1] / "check-css-scopes.py")
module = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = module
spec.loader.exec_module(module)


class ScopeTreeTests(unittest.TestCase):
    """Kleiner Frontend-Baum wie /protocols: Liste und Editor unter demselben obersten Segment."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def write(self, rel: str, text: str) -> None:
        path = self.root / "frontend" / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    def base_tree(self, list_component: str, editor_css: str, list_css: str = ".list-row { color: inherit; }\n") -> None:
        self.write("app/layout.tsx", 'import "./globals.css";\nexport default function L() { return null; }\n')
        self.write("app/protocols/layout.tsx", 'import "@/app/styles/list.css";\nexport default function L() { return null; }\n')
        self.write("app/protocols/page.tsx", 'import { List } from "@/components/list";\nexport default function P() { return <List />; }\n')
        self.write("app/protocols/[id]/layout.tsx", 'import "@/app/styles/editor.css";\nexport default function L() { return null; }\n')
        self.write("app/protocols/[id]/page.tsx", 'import { Editor } from "@/components/editor";\nexport default function P() { return <Editor />; }\n')
        self.write("components/editor.tsx", 'export function Editor() { return <span className={`status status-${n}`} />; }\n')
        self.write("components/list.tsx", list_component)
        self.write("app/styles/list.css", list_css)
        self.write("app/styles/editor.css", editor_css)

    def test_class_from_nested_layout_bundle_used_on_sibling_page_is_reported(self):
        # Fund 1.6.2: Pillen-Klasse aus dem Editor-CSS (nur protocols/[id]) auch in der Liste.
        self.base_tree(
            'export function List() { return <span className={`list-row status status-${n}`} />; }\n',
            ".status { border-radius: 9px; }\n.status-0 { background: blue; }\n",
        )
        problems = module.check(self.root)
        self.assertEqual(len(problems), 2, problems)
        self.assertTrue(all("editor.css" in p and "greift auch auf protocols" in p for p in problems), problems)
        self.assertTrue(all("protocols/[id]" not in p.split("greift auch auf", 1)[1] for p in problems), problems)

    def test_rule_moved_to_bundle_of_parent_layout_is_ok(self):
        self.base_tree(
            'export function List() { return <span className={`list-row status status-${n}`} />; }\n',
            ".editor-only { color: inherit; }\n",
            list_css=".list-row { color: inherit; }\n.status { border-radius: 9px; }\n.status-0 { background: blue; }\n",
        )
        self.write("components/editor.tsx", 'export function Editor() { return <span className={`editor-only status status-${n}`} />; }\n')
        self.assertEqual(module.check(self.root), [])

    def test_class_only_used_below_nested_layout_is_ok(self):
        self.base_tree('export function List() { return <span className="list-row" />; }\n', ".status { border-radius: 9px; }\n")
        self.assertEqual(module.check(self.root), [])

    def test_bundle_imported_by_no_route_is_reported(self):
        self.base_tree('export function List() { return <span className="list-row" />; }\n', ".status { color: inherit; }\n")
        self.write("app/styles/orphan.css", ".orphan { color: inherit; }\n")
        self.assertEqual(module.check(self.root), ["frontend/app/styles/orphan.css: wird von keiner Route importiert"])

    def test_page_routes_use_every_page_and_its_layout_chain(self):
        self.base_tree('export function List() { return <span className="list-row" />; }\n', ".status { color: inherit; }\n")
        routes = module.page_routes(self.root / "frontend" / "app")
        self.assertEqual(sorted(routes), ["protocols", "protocols/[id]"])
        editor_roots = {p.relative_to(self.root / "frontend" / "app").as_posix() for p in routes["protocols/[id]"][1]}
        self.assertEqual(editor_roots, {"protocols/[id]/page.tsx", "protocols/[id]/layout.tsx", "protocols/layout.tsx"})
        list_roots = {p.relative_to(self.root / "frontend" / "app").as_posix() for p in routes["protocols"][1]}
        self.assertEqual(list_roots, {"protocols/page.tsx", "protocols/layout.tsx"})


if __name__ == "__main__":
    unittest.main()
