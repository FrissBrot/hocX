import contextlib
import importlib.util
import io
import json
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("check_security_claims", REPO / "scripts/check-security-claims.py")
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)

LOCALES = {"defaultLocale": "de", "locales": {"de": {}, "en": {}}}
CHANGELOG = "# Changelog\n\n## [Unveröffentlicht]\n\n## [1.12.0] - 2026-12-03\n\n### Neu\n\n- **Etwas.**\n"
REGISTER = """# Fundregister

## Übersicht

| Status | Anzahl |
|---|---|
| umgesetzt | 1 |
| teilweise | 0 |
| geplant | 1 |
| akzeptiert | 0 |
| offen | 1 |
| **Summe** | **3** |

## Register (Audit)

| ID | Prio | Feststellung | Massnahme | Status | Version | Beleg |
|---|---|---|---|---|---|---|
| A-01 | P2 | Etwas | M1 | umgesetzt (1.9.1) | – | x |
| A-02 | P2 | Später | M2 | geplant (1.14) | – | – |
| A-03 | P2 | Unklar | M3 | offen | ohne Termin | – |
"""


def text(value="Text"):
    return {"de": value, "en": value}


def claim(cid="X-ONE", *, status="vorhanden", evidence=None, **extra):
    data = {"id": cid, "section": "konten", "slot": "detail", "status": status, "text": text(),
            "evidence": evidence if evidence is not None else [{"type": "code", "path": "app/auth.py", "symbol": "def login"}]}
    data.update(extra)
    return data


class SecurityClaimsTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.write("i18n/locales.json", LOCALES)
        self.write("CHANGELOG.md", CHANGELOG)
        self.write("security-audit/REGISTER.md", REGISTER)
        self.write("app/auth.py", "def login(user):\n    return user\n")
        self.write("tests/test_auth.py", "def test_login_works():\n    assert True\n")
        self.write("RUNBOOK.md", "## 15. Backup\n")

    def write(self, relative, data):
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")

    def source(self, claims, **extra):
        data = {"version": "1.13.0", "reviewed_at": "2026-12-05", "repository_url": "https://github.com/x/y",
                "report_url": "https://github.com/x/y/security/advisories/new", "claims": claims,
                "repository": [{"path": "app", "text": text()}], "resources": [{"id": "r", "page": "privacy", "title": text(), "text": text()}]}
        data.update(extra)
        self.write(module.SOURCE, data)

    def errors(self):
        _, errors = module.build(self.root)
        return errors

    def run_main(self, *args):
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()) as err:
            code = module.main([*args, "--root", str(self.root)])
        return code, err.getvalue()

    def test_valid_claims_pass_and_generate(self):
        self.source([
            claim(),
            claim("X-TWO", evidence=[{"type": "test", "path": "tests/test_auth.py", "test": "test_login_works"}]),
            claim("X-PLAN", status="geplant", planned_version="1.14", evidence=[{"type": "register", "path": module.REGISTER, "symbol": "A-02"}]),
            claim("X-OPS", status="betrieb", evidence=[{"type": "runbook", "path": "RUNBOOK.md", "symbol": "## 15. Backup"}]),
        ])
        self.assertEqual(self.errors(), [])
        code, _ = self.run_main()
        self.assertEqual(code, 0)
        generated = json.loads((self.root / module.OUTPUT).read_text(encoding="utf-8"))
        self.assertEqual(generated["register"], {"umgesetzt": 1, "teilweise": 0, "geplant": 1, "akzeptiert": 0, "offen": 1, "total": 3})
        self.assertNotIn("line", generated["claims"][0]["evidence"][0])
        self.assertEqual(self.run_main("--check")[0], 0)

    def test_release_ref_writes_lines_and_commit(self):
        self.source([
            claim(evidence=[{"type": "code", "path": "app/auth.py", "symbol": "return user"}]),
            claim("X-TWO", evidence=[{"type": "test", "path": "tests/test_auth.py", "test": "test_login_works"}]),
        ])
        code, _ = self.run_main("--release-ref", "abc1234")
        self.assertEqual(code, 0)
        generated = json.loads((self.root / module.OUTPUT).read_text(encoding="utf-8"))
        self.assertEqual(generated["source_ref"], "abc1234")
        self.assertEqual(generated["claims"][0]["evidence"][0]["line"], 2)
        self.assertEqual(generated["claims"][1]["evidence"][0]["line"], 1)
        self.assertEqual(self.run_main("--release-ref", "nicht-hex")[0], 2)
        self.assertEqual(self.run_main("--check", "--release-ref", "abc1234")[0], 2)

    def test_open_register_entries_only_general(self):
        register = REGISTER.replace("| A-03 | P2 | Unklar | M3 | offen | ohne Termin | – |",
                                    "| A-03 | P2 | `_load_flow` liest per GET | M3 | offen | – | `app/x.py` |")
        self.write("security-audit/REGISTER.md", register)
        self.source([claim()])
        errors = "\n".join(self.errors())
        self.assertIn("A-03: Backticks", errors)
        self.assertIn("A-03: offener P2-Eintrag ohne Zielversion", errors)
        # allgemein formuliert und mit «ohne Termin» als Entscheid: ok
        self.write("security-audit/REGISTER.md", REGISTER)
        self.assertEqual(self.errors(), [])

    def test_content_patterns_and_partial_evidence(self):
        register = REGISTER.replace("| A-02 | P2 | Später | M2 | geplant (1.14) | – | – |",
                                    "| A-02 | P2 | Postfach genügt zur Übernahme | M2 | teilweise (1.9) – Rest: Leser in fontTools | 1.14 | Pillow-Pfad, `app/x.py` |")
        self.write("security-audit/REGISTER.md", register.replace("| geplant | 1 |", "| geplant | 0 |").replace("| teilweise | 0 |", "| teilweise | 1 |"))
        self.source([claim()])
        errors = "\n".join(self.errors())
        self.assertIn("A-02: Angriffsweg in «Feststellung»", errors)
        self.assertIn("A-02: Bibliothek eines offenen Rests in «Status»", errors)
        # Beleg bei «teilweise»: Code-Stellen erlaubt, Bibliothek des Rests nicht
        self.assertIn("A-02: Bibliothek eines offenen Rests in «Beleg»", errors)

    def test_security_model_limits_only_general(self):
        self.write(module.SECURITY_MODEL, "| # | Invariante | Durchgesetzt durch | Bekannte Grenze |\n|---|---|---|---|\n"
                                          "| I1 | X | `code` erlaubt | `fontTools` im Backend (C-06) |\n| I2 | Y | Z | weitere Regeln geplant (D-01) |\n")
        self.source([claim()])
        errors = "\n".join(self.errors())
        self.assertIn("SECURITY_MODEL.md › I1: Backticks (Code) in «Bekannte Grenze»", errors)
        self.assertNotIn("› I2:", errors)

    def test_claim_without_evidence_fails(self):
        self.source([claim(evidence=[])])
        self.assertTrue(any("mindestens ein Beleg" in e for e in self.errors()))

    def test_missing_path_symbol_or_test_fails(self):
        self.source([
            claim("X-A", evidence=[{"type": "code", "path": "app/gone.py", "symbol": "x"}]),
            claim("X-B", evidence=[{"type": "code", "path": "app/auth.py", "symbol": "def logout"}]),
            claim("X-C", evidence=[{"type": "test", "path": "tests/test_auth.py", "test": "test_removed"}]),
            claim("X-D", status="betrieb", evidence=[{"type": "register", "path": module.REGISTER, "symbol": "Z-99"}]),
        ])
        errors = "\n".join(self.errors())
        self.assertIn("app/gone.py", errors)
        self.assertIn("def logout", errors)
        self.assertIn("test_removed", errors)
        self.assertIn("Z-99", errors)

    def test_present_needs_code_or_test(self):
        self.source([claim(evidence=[{"type": "runbook", "path": "RUNBOOK.md", "symbol": "## 15. Backup"}])])
        self.assertTrue(any("«vorhanden» braucht einen Beleg im Code" in e for e in self.errors()))

    def test_planned_needs_future_version_and_not_implemented_register(self):
        self.source([claim(status="geplant", planned_version="1.13", evidence=[{"type": "register", "path": module.REGISTER, "symbol": "A-01"}])])
        errors = "\n".join(self.errors())
        self.assertIn("geplant für 1.13", errors)
        self.assertIn("A-01 ist umgesetzt", errors)

    def test_outdated_version_and_register_overview_fail(self):
        self.write("CHANGELOG.md", CHANGELOG + "\n## [1.14.0] - 2027-01-10\n")
        self.write("security-audit/REGISTER.md", REGISTER.replace("| **Summe** | **3** |", "| **Summe** | **4** |"))
        self.source([claim()])
        errors = "\n".join(self.errors())
        self.assertIn("veröffentlicht ist 1.14", errors)
        self.assertIn("Übersicht stimmt nicht", errors)

    def test_missing_locale_and_internal_details_fail(self):
        self.source([claim(text={"de": "Admin unter 10.0.0.5:8443"})])
        errors = "\n".join(self.errors())
        self.assertIn("Text für «en» fehlt", errors)
        self.assertIn("IP-Adresse", errors)
        self.assertIn("Portnummer", errors)

    def test_open_register_entry_never_backs_a_present_or_operational_claim(self):
        open_ref = [{"type": "register", "path": module.REGISTER, "symbol": "A-03"}]
        self.source([
            claim("X-OPS", status="betrieb", evidence=open_ref),
            claim("X-LIMIT", status="grenze", evidence=open_ref),
        ])
        errors = self.errors()
        self.assertTrue(any("X-OPS" in e and "A-03 ist offen" in e for e in errors))
        self.assertFalse(any("X-LIMIT" in e for e in errors))

    def test_paths_must_stay_in_repository(self):
        self.source([claim(evidence=[{"type": "code", "path": "../etc/passwd", "symbol": "root"}])])
        self.assertTrue(any("relativ zum Repository" in e for e in self.errors()))

    def test_check_detects_stale_generated_file(self):
        self.source([claim()])
        self.assertEqual(self.run_main()[0], 0)
        self.source([claim(text=text("Neu"))])
        code, err = self.run_main("--check")
        self.assertEqual(code, 1)
        self.assertIn("nicht aktuell", err)


class LiveAssistantAccessClaimsTest(unittest.TestCase):
    """Bug-Bounty 1.19: Aussagen «KI-Assistent ohne Zugriff» müssen zum Code passen (Regel «Sicherheitsseite
    wahr halten»). Projekte (2200, Werkzeuge projects_list/project_get) und Geschäftspartner samt Zahler-Zuordnung
    (2180, Werkzeug finance_partners) liest der Assistent seit 1.19 - die Seite darf das nicht verneinen."""

    def claims(self):
        found = {}

        def walk(node):
            if isinstance(node, dict):
                if "id" in node and "text" in node:
                    found[node["id"]] = node
                for value in node.values():
                    walk(value)
            elif isinstance(node, list):
                for value in node:
                    walk(value)

        walk(json.loads((REPO / module.SOURCE).read_text(encoding="utf-8")))
        return found

    def test_assistant_access_is_not_denied_where_the_assistant_reads(self):
        tools = (REPO / "backend/app/claude_access/tools/projects.py").read_text(encoding="utf-8")
        sources = (REPO / "backend/app/claude_access/sources/finance.py").read_text(encoding="utf-8")
        self.assertIn('channels=("assistant",)', tools)
        self.assertIn("v_assistant_business_partner", sources)
        self.assertIn("v_assistant_partner_payer_link", sources)
        claims = self.claims()
        denials = {
            "MT-D-PROJECTS": ("KI-Assistent, Abgabebox und Foto-Dienst haben keinen Zugriff",),
            "MT-D-BUSINESS-PARTNERS": ("KI-Assistent und Abgabebox haben keinen Zugriff",),
            "MT-D-PAYER-LINKS": ("geht an keine KI",),
        }
        for claim_id, phrases in denials.items():
            text_de = claims[claim_id]["text"]["de"]
            for phrase in phrases:
                self.assertNotIn(phrase, text_de, claim_id)
            self.assertIn("KI-Assistent", text_de, claim_id)


if __name__ == "__main__":
    unittest.main()
