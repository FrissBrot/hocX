#!/usr/bin/env python3
"""Prüft sichtbare Texte gegen die Begriffsliste ``i18n/terminology.json``.

Nutzer-Entscheid 1.11: Sichtbare Texte sagen «Organisation», nicht «Verein» (en organisation,
fr organisation, it organizzazione). Die Liste nennt je Locale verbotene Wörter bzw. Wortstämme
(reguläre Ausdrücke mit Wortgrenzen) und den empfohlenen Ersatz, dazu Ausnahmen (Rechtstexte,
Beispiele für Jugendverbände, Zitate/Eigennamen).

Nutzer-Entscheid 03.12.2026 (1.12): Sichtbare Texte sagen nie «hitobito», sondern den Namen der
verbundenen Datenbank (MiData, jubla.db, cevi.db bzw. Verbindungsname, ICU ``{source}``).

Eine Regel kann mit ``files`` (Globs) auf bestimmte Quellen beschränkt sein und mit ``id`` benannt
werden; Ausnahmen (``exceptions.keys``) mit ``rules`` gelten dann nur für diese Regeln, Wendungen
(``exceptions.phrases``) dürfen statt eines Texts ``{"phrase": …, "file": <Glob>}`` sein.

Geprüft werden
- ``frontend/messages/<locale>/*.json`` und ``abgabebox-frontend/messages/<locale>/*.json``
  (Werte; Fundstelle ``Datei:Schlüssel``),
- ``backend/app/documents/i18n/<locale>.json`` (Kopie von documentPdf, Mail- und Dokumenttexte),
- ``website/content/*.json`` (Texte je Locale),
- ``backend/app/notifications/*.py`` (nur String-Literale, keine Kommentare/Docstrings; Locale de),
- ``docs-site/docs/**/*.md`` (Benutzerdoku; Locale de, Code-Blöcke ausgenommen).

Aufruf:
  python3 scripts/check-terminology.py              # alles prüfen, Exit 1 bei Funden
  python3 scripts/check-terminology.py <dateien…>   # nur diese Dateien (Pre-Commit)
  python3 scripts/check-terminology.py --root <dir> # anderen Stand prüfen (Tests)
"""
from __future__ import annotations

import argparse
import ast
import fnmatch
import io
import json
import re
import sys
import tokenize
from pathlib import Path
from typing import Iterator, NamedTuple

CONFIG = "i18n/terminology.json"


class Finding(NamedTuple):
    path: str
    where: str
    word: str
    replacement: str

    def format(self) -> str:
        return f"{self.path}:{self.where}: «{self.word}» → {self.replacement}"


class Rule(NamedTuple):
    pattern: re.Pattern[str]
    replacement: str
    # Name der Regel (für Ausnahmen mit «rules») und Dateien, für die sie gilt (leer: alle)
    id: str = ""
    files: tuple[str, ...] = ()

    def applies_to(self, rel: str) -> bool:
        return not self.files or any(fnmatch.fnmatch(rel, pattern) for pattern in self.files)


def load_config(root: Path) -> tuple[dict[str, list[Rule]], list[dict], list]:
    data = json.loads((root / CONFIG).read_text(encoding="utf-8"))
    rules = {
        locale: [
            Rule(re.compile(entry["pattern"], re.IGNORECASE), entry["replacement"], entry.get("id", ""), tuple(entry.get("files", ())))
            for entry in entries
        ]
        for locale, entries in data["terms"].items()
    }
    return rules, data.get("exceptions", {}).get("keys", []), data.get("exceptions", {}).get("phrases", [])


def _flatten(value, prefix: str = "") -> Iterator[tuple[str, str]]:
    if isinstance(value, dict):
        for key, child in value.items():
            yield from _flatten(child, f"{prefix}.{key}" if prefix else key)
    elif isinstance(value, list):
        for index, child in enumerate(value):
            yield from _flatten(child, f"{prefix}[{index}]")
    elif isinstance(value, str):
        yield prefix, value


def _excepted(rel: str, key: str, exceptions: list[dict], rule: Rule) -> bool:
    for entry in exceptions:
        if "rules" in entry and rule.id not in entry["rules"]:
            continue
        if fnmatch.fnmatch(rel, entry["file"]) and any(fnmatch.fnmatch(key, pattern) for pattern in entry.get("keys", ["*"])):
            return True
    return False


def _phrases_for(rel: str, phrases: list) -> list[str]:
    result = []
    for phrase in phrases:
        if isinstance(phrase, str):
            result.append(phrase)
        elif fnmatch.fnmatch(rel, phrase.get("file", "*")):
            result.append(phrase["phrase"])
    return result


def _scan_text(text: str, rules: list[Rule], phrases: list[str]) -> Iterator[tuple[Rule, str]]:
    for phrase in phrases:
        text = re.sub(re.escape(phrase), " ", text, flags=re.IGNORECASE)
    for rule in rules:
        for match in rule.pattern.finditer(text):
            yield rule, match.group(0)


def _locale_of_messages(rel: str) -> str:
    return rel.split("/")[-2]


def _json_strings(path: Path, rel: str, locale_for) -> Iterator[tuple[str, str, str]]:
    data = json.loads(path.read_text(encoding="utf-8"))
    for key, value in _flatten(data):
        locale = locale_for(key)
        if locale:
            yield locale, key, value


def _website_locale(key: str) -> str | None:
    # website/content/<version>.json: title.de, items[0].text.fr …
    last = key.rsplit(".", 1)[-1]
    return last if re.fullmatch(r"[a-z]{2}", last) else None


def _python_strings(path: Path) -> Iterator[tuple[str, str, str]]:
    source = path.read_text(encoding="utf-8")
    docstrings: set[int] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and node.body:
            first = node.body[0]
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant) and isinstance(first.value.value, str):
                docstrings.add(first.lineno)
    for token in tokenize.generate_tokens(io.StringIO(source).readline):
        if token.type == tokenize.STRING and token.start[0] not in docstrings:
            yield "de", f"{token.start[0]}", token.string


def _markdown_lines(path: Path) -> Iterator[tuple[str, str, str]]:
    fenced = False
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if line.lstrip().startswith(("```", "~~~")):
            fenced = not fenced
            continue
        if not fenced:
            # Inline-Code, Link-Ziele und Überschriften-Anker ({#id}) sind keine sichtbaren Texte
            yield "de", f"{number}", re.sub(r"`[^`]*`|\]\([^)]*\)|\{#[^}]*\}", " ", line)


def sources(root: Path) -> Iterator[tuple[Path, str]]:
    patterns = (
        "frontend/messages/*/*.json",
        "frontend/messages/*/*/*.json",
        "abgabebox-frontend/messages/*/*.json",
        "abgabebox-frontend/messages/*/*/*.json",
        "backend/app/documents/i18n/*.json",
        "website/content/*.json",
        "backend/app/notifications/*.py",
        "docs-site/docs/**/*.md",
    )
    for pattern in patterns:
        for path in sorted(root.glob(pattern)):
            yield path, path.relative_to(root).as_posix()


def strings_of(path: Path, rel: str) -> Iterator[tuple[str, str, str]]:
    if rel.startswith(("frontend/messages/", "abgabebox-frontend/messages/")):
        locale = _locale_of_messages(rel)
        yield from _json_strings(path, rel, lambda _key: locale)
    elif rel.startswith("backend/app/documents/i18n/"):
        locale = path.stem
        yield from _json_strings(path, rel, lambda _key: locale)
    elif rel.startswith("website/content/"):
        yield from _json_strings(path, rel, _website_locale)
    elif rel.endswith(".py"):
        yield from _python_strings(path)
    elif rel.endswith(".md"):
        yield from _markdown_lines(path)


def check(root: Path, only: set[str] | None = None) -> list[Finding]:
    rules, exceptions, phrases = load_config(root)
    findings: list[Finding] = []
    for path, rel in sources(root):
        if only is not None and rel not in only:
            continue
        # Teildatei messages/<locale>/<ns>/<teil>.json zählt für Regeln/Ausnahmen als <ns>.json
        shown = re.sub(r"(messages/[^/]+/[^/]+)/[^/]+\.json$", r"\1.json", rel)
        file_rules = {locale: [rule for rule in entries if rule.applies_to(shown)] for locale, entries in rules.items()}
        file_phrases = _phrases_for(shown, phrases)
        for locale, where, text in strings_of(path, shown):
            active = [rule for rule in file_rules.get(locale, []) if not _excepted(shown, where, exceptions, rule)]
            for rule, word in _scan_text(text, active, file_phrases):
                findings.append(Finding(shown, where, word, rule.replacement))
    return findings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("files", nargs="*", help="nur diese Dateien (relativ zum Repo)")
    parser.add_argument("--root", default=str(Path(__file__).resolve().parents[1]))
    args = parser.parse_args(argv)
    root = Path(args.root)
    only = {Path(name).as_posix() for name in args.files} if args.files else None
    findings = check(root, only)
    for finding in findings:
        print(finding.format())
    if findings:
        print(
            f"\nBegriffe: {len(findings)} Fundstelle(n). Sichtbare Texte sagen «Organisation», nicht «Verein», und "
            f"nennen die Datenbank (MiData, jubla.db, cevi.db, ICU {{source}}) statt «hitobito» (Liste und Ausnahmen: {CONFIG}).",
            file=sys.stderr,
        )
        return 1
    print("Begriffe: ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
