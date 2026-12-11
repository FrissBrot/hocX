"""scripts/ci/filter-sarif.py: begründet unterdrückte Funde und enge Ausnahmen vor dem Upload entfernen."""
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "ci" / "filter-sarif.py"
spec = importlib.util.spec_from_file_location("filter_sarif", SCRIPT)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


def _result(rule, path, **extra):
    return {"ruleId": rule, "locations": [{"physicalLocation": {"artifactLocation": {"uri": path}}}], **extra}


def _sarif(*results, rules=None):
    return {"version": "2.1.0", "runs": [{"tool": {"driver": {"name": "x", "rules": rules or []}}, "results": list(results)}]}


EXCLUSION = {"rule": "py/weak-sensitive-data-hashing", "path": "backend/app/core/password_leak.py", "reason": "HIBP k-Anonymität"}


class FilterSarifTest(unittest.TestCase):
    def test_drops_in_source_suppressions_but_keeps_rejected_and_unsuppressed(self):
        sarif = _sarif(
            _result("a", "x.py", suppressions=[{"kind": "inSource"}]),
            _result("a", "y.py", suppressions=[{"kind": "inSource", "status": "accepted"}]),
            _result("a", "z.py", suppressions=[{"kind": "external", "status": "rejected"}]),
            _result("a", "w.py"),
        )
        out, counts, _ = module.filter_sarif(sarif, [])
        self.assertEqual([r["locations"][0]["physicalLocation"]["artifactLocation"]["uri"] for r in out["runs"][0]["results"]], ["z.py", "w.py"])
        self.assertEqual(counts, {"kept": 2, "suppressed": 2, "excluded": 0})

    def test_exclusion_needs_rule_and_exact_path(self):
        sarif = _sarif(
            _result("py/weak-sensitive-data-hashing", "backend/app/core/password_leak.py"),
            _result("py/weak-sensitive-data-hashing", "backend/app/core/other.py"),
            _result("py/other-rule", "backend/app/core/password_leak.py"),
        )
        out, counts, unused = module.filter_sarif(sarif, [EXCLUSION])
        kept = [(r["ruleId"], r["locations"][0]["physicalLocation"]["artifactLocation"]["uri"]) for r in out["runs"][0]["results"]]
        self.assertEqual(kept, [("py/weak-sensitive-data-hashing", "backend/app/core/other.py"), ("py/other-rule", "backend/app/core/password_leak.py")])
        self.assertEqual(counts["excluded"], 1)
        self.assertEqual(unused, [])

    def test_rule_from_index_and_workspace_prefix(self):
        rules = [{"id": "py/weak-sensitive-data-hashing"}]
        sarif = _sarif({"ruleIndex": 0, "locations": [{"physicalLocation": {"artifactLocation": {"uri": "file:///github/workspace/backend/app/core/password_leak.py"}}}]}, rules=rules)
        out, counts, _ = module.filter_sarif(sarif, [EXCLUSION])
        self.assertEqual(out["runs"][0]["results"], [])
        self.assertEqual(counts["excluded"], 1)

    def test_second_finding_in_excluded_file_stays_visible(self):
        sarif = _sarif(
            _result("py/weak-sensitive-data-hashing", "backend/app/core/password_leak.py"),
            _result("py/weak-sensitive-data-hashing", "backend/app/core/password_leak.py"),
        )
        out, counts, _ = module.filter_sarif(sarif, [EXCLUSION])
        self.assertEqual((counts["excluded"], len(out["runs"][0]["results"])), (1, 1))

    def test_with_root_only_reasoned_nosemgrep_comments_suppress(self):
        rule = "python.lang.security.insecure-hash-algorithms.insecure-hash-algorithm-sha1"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "a.py").write_text(
                "x = 1\n"
                f"h = sha1(b)  # nosemgrep: {rule} -- HIBP-Format\n"
                "h = sha1(b)  # nosemgrep\n"
                "h = sha1(b)  # nosemgrep: other-rule -- falsche Regel\n"
                "# nosemgrep: insecure-hash-algorithm-sha1 -- Kurzform, Zeile davor\n"
                "h = sha1(b)\n"
                f"h = sha1(b)  # nosemgrep: {rule}\n"
            )

            def found(line):
                return {"ruleId": rule, "suppressions": [{"kind": "inSource"}],
                        "locations": [{"physicalLocation": {"artifactLocation": {"uri": "a.py"}, "region": {"startLine": line}}}]}

            logged = []
            out, counts, _ = module.filter_sarif(_sarif(*(found(n) for n in (2, 3, 4, 6, 7))), [], root=root, log=logged.append)
            kept = [r["locations"][0]["physicalLocation"]["region"]["startLine"] for r in out["runs"][0]["results"]]
            self.assertEqual(kept, [3, 4, 7])
            self.assertEqual(counts["suppressed"], 2)
            self.assertTrue(all("a.py" in line for line in logged) and len(logged) == 2)

    def test_unused_exclusion_is_reported(self):
        _, _, unused = module.filter_sarif(_sarif(_result("a", "x.py")), [EXCLUSION])
        self.assertEqual(unused, [EXCLUSION])

    def test_exclusions_need_reason_and_no_patterns(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "ex.json"
            for bad in ([{"rule": "a", "path": "x.py"}], [{"rule": "a", "path": "backend/*.py", "reason": "r"}], {"rule": "a"}):
                path.write_text(json.dumps(bad))
                with self.assertRaises(ValueError):
                    module.load_exclusions(path)

    def test_repo_exclusion_file_is_valid(self):
        repo = Path(__file__).resolve().parents[2]
        entries = module.load_exclusions(repo / ".github/codeql/sarif-exclusions.json")
        self.assertTrue(entries)
        for entry in entries:
            self.assertTrue((repo / entry["path"]).is_file(), entry["path"])

    def test_cli_writes_filtered_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            source, target = Path(tmp) / "in.sarif", Path(tmp) / "out.sarif"
            source.write_text(json.dumps(_sarif(_result("a", "x.py", suppressions=[{"kind": "inSource"}]), _result("b", "y.py"))))
            self.assertEqual(module.main([str(source), str(target)]), 0)
            self.assertEqual(len(json.loads(target.read_text())["runs"][0]["results"]), 1)


if __name__ == "__main__":
    unittest.main()
