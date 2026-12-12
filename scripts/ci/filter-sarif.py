#!/usr/bin/env python3
"""SARIF vor dem Upload in GitHub Code Scanning bereinigen (1.15).

    python3 scripts/ci/filter-sarif.py <eingabe.sarif> <ausgabe.sarif> [--exclusions <datei.json>]

Entfernt zwei Arten von Ergebnissen, damit begründet markierte Fehlalarme nicht als neue PR-Alerts
erscheinen:

1. Ergebnisse mit SARIF-``suppressions`` (z. B. Semgrep ``# nosemgrep: <regel> -- <Begründung>``),
   deren Status fehlt oder ``accepted`` ist. ``underReview``/``rejected`` bleiben drin. Mit ``--root``
   (Repo-Checkout) zählt eine Unterdrückung nur, wenn in der Fundzeile oder der Zeile davor
   ``nosemgrep: <regel-id>`` mit `` -- <Begründung>`` steht - ein nacktes ``# nosemgrep`` versteckt
   nichts (Security-Review 1.15).
2. Ergebnisse, die einer Ausnahme in der Ausnahmedatei entsprechen (Regel-ID UND genauer Dateipfad,
   nie nur nach Regel), höchstens ``max`` Treffer je Ausnahme (Standard 1) - ein weiterer Fund derselben
   Regel in derselben Datei bleibt sichtbar. Jede Ausnahme braucht eine Begründung; eine Ausnahme ohne
   Treffer wird gemeldet (veraltet), bricht aber nicht ab - die Prüfung kann sich ändern.

Jeder entfernte Fund steht mit Regel, Datei und Zeile im Log (Review im PR).

Ausnahmedatei: ``[{"rule": "<regel-id>", "path": "<pfad relativ zum Repo>", "reason": "<warum>", "max": 1}]``.
Nur Standardbibliothek (läuft auch im Semgrep-Container).
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ACCEPTED_STATES = {None, "accepted"}


def _normalize_uri(uri: str) -> str:
    """Pfad relativ zum Repo (Semgrep im Container meldet teils absolute Pfade unter dem Workspace)."""
    value = uri.strip()
    for prefix in ("file://", "/github/workspace/", "/__w/hocX/hocX/", "./"):
        if value.startswith(prefix):
            value = value[len(prefix):]
    return value


def _rule_id(result: dict, run: dict) -> str | None:
    if result.get("ruleId"):
        return str(result["ruleId"])
    rule = result.get("rule") or {}
    if rule.get("id"):
        return str(rule["id"])
    index = result.get("ruleIndex", rule.get("index"))
    rules = ((run.get("tool") or {}).get("driver") or {}).get("rules") or []
    if isinstance(index, int) and 0 <= index < len(rules):
        return rules[index].get("id")
    return None


def _paths(result: dict) -> set[str]:
    paths = set()
    for location in result.get("locations") or []:
        uri = (((location.get("physicalLocation") or {}).get("artifactLocation")) or {}).get("uri")
        if uri:
            paths.add(_normalize_uri(str(uri)))
    return paths


def _line(result: dict) -> int | None:
    for location in result.get("locations") or []:
        line = (((location.get("physicalLocation") or {}).get("region")) or {}).get("startLine")
        if isinstance(line, int):
            return line
    return None


def _reasoned_comment(root: Path, result: dict, rule: str | None) -> bool:
    """Steht in der Fundzeile oder der Zeile davor ``nosemgrep: ...<regel>... -- <Begründung>``?"""
    line, paths = _line(result), _paths(result)
    if line is None or not paths or not rule:
        return False
    short = rule.rsplit(".", 1)[-1]
    for path in paths:
        source = (root / path).resolve()
        if root.resolve() not in source.parents or not source.is_file():
            continue
        lines = source.read_text(encoding="utf-8", errors="replace").splitlines()
        candidates = lines[line - 1:line]
        # Zeile davor nur, wenn sie ein reiner Kommentar ist (wie Semgrep selbst)
        if line >= 2 and lines[line - 2].lstrip().startswith(("#", "//", "/*", "{/*")):
            candidates.append(lines[line - 2])
        for text in candidates:
            marker = text.find("nosemgrep:")
            if marker < 0:
                continue
            ids, _sep, reason = text[marker + len("nosemgrep:"):].partition(" -- ")
            named = {part.strip() for part in ids.split(",")}
            if (rule in named or short in named) and reason.strip():
                return True
    return False


def is_suppressed(result: dict) -> bool:
    suppressions = result.get("suppressions")
    if not suppressions:
        return False
    return any(entry.get("status") in ACCEPTED_STATES for entry in suppressions if isinstance(entry, dict))


def load_exclusions(path: Path | None) -> list[dict]:
    if path is None:
        return []
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, list):
        raise ValueError("Ausnahmedatei: Liste erwartet")
    for entry in data:
        if not isinstance(entry, dict) or not all(str(entry.get(key) or "").strip() for key in ("rule", "path", "reason")):
            raise ValueError(f"Ausnahme braucht rule, path und reason: {entry!r}")
        if any(char in entry["path"] for char in "*?["):
            raise ValueError(f"Ausnahme nur für einen genauen Pfad, keine Muster: {entry['path']}")
        if not isinstance(entry.get("max", 1), int) or entry.get("max", 1) < 1:
            raise ValueError(f"Ausnahme: max muss eine positive Zahl sein: {entry!r}")
    return data


def filter_sarif(sarif: dict, exclusions: list[dict], *, root: Path | None = None, log=None) -> tuple[dict, dict[str, int], list[dict]]:
    """Gibt (bereinigtes SARIF, Zähler, Ausnahmen ohne Treffer) zurück; verändert die Eingabe.
    ``root``: Repo-Checkout, gegen den unterdrückte Funde auf einen begründeten Kommentar geprüft werden."""
    counts = {"kept": 0, "suppressed": 0, "excluded": 0}
    used: dict[int, int] = {}
    for run in sarif.get("runs") or []:
        kept = []
        for result in run.get("results") or []:
            rule, paths = _rule_id(result, run), _paths(result)
            where = f"{rule} in {', '.join(sorted(paths)) or '?'}:{_line(result) or '?'}"
            if is_suppressed(result) and (root is None or _reasoned_comment(root, result, rule)):
                counts["suppressed"] += 1
                if log:
                    log(f"unterdrückt (begründet markiert): {where}")
                continue
            match = next(
                (
                    index for index, entry in enumerate(exclusions)
                    if entry["rule"] == rule and _normalize_uri(entry["path"]) in paths and used.get(index, 0) < entry.get("max", 1)
                ),
                None,
            )
            if match is not None:
                used[match] = used.get(match, 0) + 1
                counts["excluded"] += 1
                if log:
                    log(f"Ausnahme ({exclusions[match]['reason'][:80]}): {where}")
                continue
            kept.append(result)
        counts["kept"] += len(kept)
        if "results" in run:
            run["results"] = kept
    unused = [entry for index, entry in enumerate(exclusions) if index not in used]
    return sarif, counts, unused


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("input", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--exclusions", type=Path)
    parser.add_argument("--root", type=Path, help="Repo-Checkout: Unterdrückungen nur mit begründetem nosemgrep-Kommentar")
    args = parser.parse_args(argv)
    exclusions = load_exclusions(args.exclusions)
    sarif = json.loads(args.input.read_text(encoding="utf-8"))
    sarif, counts, unused = filter_sarif(sarif, exclusions, root=args.root, log=print)
    args.output.write_text(json.dumps(sarif), encoding="utf-8")
    print(f"SARIF: {counts['kept']} behalten, {counts['suppressed']} begründet unterdrückt, {counts['excluded']} per Ausnahme entfernt")
    for entry in unused:
        print(f"Hinweis: Ausnahme ohne Treffer ({entry['rule']} in {entry['path']}) - noch nötig?", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
