#!/usr/bin/env python3
"""pip-audit- und npm-audit-JSON als SARIF für GitHub Code Scanning (wöchentlicher Scan).

    audit-to-sarif.py --pip <requirements.txt> <pip-audit.json> ... --npm <app-dir> <npm-audit.json> ... --output <datei.sarif>

Jedes Advisory wird ein Code-Scanning-Alert an der Lockdatei (kein öffentliches Issue mit Details).
pip-audit nennt keine Schwere: Funde gelten als «hoch» (security-severity 7.5), bis sie bewertet sind.
npm-Advisories mit gültiger Ausnahme aus .github/npm-audit-allowlist.json werden übersprungen.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
NPM_SEVERITY = {"critical": 9.5, "high": 8.0, "moderate": 5.5, "low": 3.0, "info": 1.0}
PIP_SEVERITY = 7.5


def result(rule_id: str, text: str, uri: str, score: float) -> tuple[dict, dict]:
    level = "error" if score >= 7.0 else "warning" if score >= 4.0 else "note"
    rule = {
        "id": rule_id,
        "shortDescription": {"text": text[:200]},
        "properties": {"tags": ["security", "dependency"], "security-severity": f"{score:.1f}"},
    }
    res = {
        "ruleId": rule_id,
        "level": level,
        "message": {"text": text[:500]},
        "locations": [{"physicalLocation": {"artifactLocation": {"uri": uri}, "region": {"startLine": 1}}}],
        "partialFingerprints": {"primaryLocationLineHash": f"{rule_id}:{uri}"},
    }
    return rule, res


def from_pip(uri: str, data: dict) -> list[tuple[dict, dict]]:
    out = []
    for dep in data.get("dependencies", []):
        for vuln in dep.get("vulns", []):
            fixes = ", ".join(vuln.get("fix_versions") or []) or "kein Fix"
            text = f"{dep.get('name')} {dep.get('version')}: {vuln.get('id')} (Fix: {fixes})"
            out.append(result(f"pip-audit/{vuln.get('id')}", text, uri, PIP_SEVERITY))
    return out


def allowed_npm(today: date) -> set[str]:
    path = ROOT / ".github" / "npm-audit-allowlist.json"
    if not path.exists():
        return set()
    ids = set()
    for entry in json.loads(path.read_text(encoding="utf-8")).get("advisories", []):
        try:
            if date.fromisoformat(str(entry.get("until"))) >= today:
                ids.add(str(entry.get("id")))
        except ValueError:
            continue
    return ids


def from_npm(uri: str, data: dict, allowed: set[str]) -> list[tuple[dict, dict]]:
    out = []
    for name, vuln in (data.get("vulnerabilities") or {}).items():
        for via in vuln.get("via", []):
            if not isinstance(via, dict):  # Folgemeldung «Depends on …»
                continue
            url = via.get("url") or ""
            adv_id = url.rsplit("/", 1)[-1] if url else str(via.get("source"))
            if adv_id in allowed:
                continue
            score = NPM_SEVERITY.get(str(via.get("severity")), 5.5)
            out.append(result(f"npm-audit/{adv_id}", f"{name}: {via.get('title')} ({via.get('severity')})", uri, score))
    return out


def build(entries: list[tuple[dict, dict]]) -> dict:
    rules: dict[str, dict] = {}
    results: dict[tuple[str, str], dict] = {}
    for rule, res in entries:
        rules[rule["id"]] = rule
        results[(res["ruleId"], res["locations"][0]["physicalLocation"]["artifactLocation"]["uri"])] = res
    return {
        "version": "2.1.0",
        "$schema": "https://json.schemastore.org/sarif-2.1.0.json",
        "runs": [{"tool": {"driver": {"name": "hocX-dependency-audit", "rules": list(rules.values())}}, "results": list(results.values())}],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--pip", nargs="*", default=[], help="Paare: Lockdatei JSON")
    parser.add_argument("--npm", nargs="*", default=[], help="Paare: Lockdatei JSON")
    parser.add_argument("--output", required=True)
    args = parser.parse_args(argv)
    if len(args.pip) % 2 or len(args.npm) % 2:
        print("--pip/--npm erwarten Paare aus Lockdatei und JSON.", file=sys.stderr)
        return 2
    entries: list[tuple[dict, dict]] = []
    for uri, path in zip(args.pip[::2], args.pip[1::2]):
        entries += from_pip(uri, json.loads(Path(path).read_text(encoding="utf-8") or "{}"))
    allowed = allowed_npm(date.today())
    for uri, path in zip(args.npm[::2], args.npm[1::2]):
        entries += from_npm(uri, json.loads(Path(path).read_text(encoding="utf-8") or "{}"), allowed)
    Path(args.output).write_text(json.dumps(build(entries), indent=1), encoding="utf-8")
    print(f"{len(entries)} Fund(e) nach {args.output} geschrieben.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
