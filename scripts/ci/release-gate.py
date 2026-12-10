#!/usr/bin/env python3
"""Release-Sperre für offene Funde (Plan «Nachtlauf/GitHub», Abschnitt C; RUNBOOK 49).

    release-gate.py --version 1.14 [--strict-sources] [--summary-file DATEI] [--details]

Sammelt für ein Release (X.Y, X.Y.Z, vX.Y.Z oder release/X.Y-int):
  - offene Pull Requests aus dem Nachtlauf (Zweig `nightly/…` oder `bug-…`),
  - offene Dependabot-Sicherheitswarnungen (braucht RELEASE_GATE_TOKEN),
  - offene Code-Scanning-Warnungen (CodeQL, Semgrep, Trivy, pip-audit/npm audit),
  - offene private Security Advisories (Entwurf/Sichtung; braucht RELEASE_GATE_TOKEN),
  - Einträge des Fundregisters (security-audit/REGISTER.md) mit Zielversion <= Release.

Regeln: kritisch/hoch sperren immer. Mittel/tief müssen entschieden sein:
  - PR: Label `zielversion:X.Y` (X.Y > Release) oder Zeile `Zielversion: X.Y` in der Beschreibung,
  - Advisory: Zeile `Zielversion: X.Y` in der Beschreibung,
  - Warnung: verworfen (dismissed) mit Kommentar `Zielversion X.Y` (erscheint dann nur als «verschoben»),
  - REGISTER: Status umgesetzt/akzeptiert oder Zielversion > Release.
Schwere eines PR: Label `schwere:kritisch|hoch|mittel|tief`; ohne Label gilt «hoch».
REGISTER: P1 = hoch, P2 = mittel, P3/INFO/VERIFY = tief.

Öffentliche Ausgabe (CI-Log, Step-Summary) enthält nur Zahlen, nie Nummern, IDs oder Titel. `--details`
(nur lokal, mit eigenem `gh`-Login) nennt zusätzlich die Kennungen. Ohne Token für Dependabot-Warnungen
und private Advisories gelten diese Quellen als «nicht geprüft» (Hinweis; mit --strict-sources Exit 2).

Exit: 0 frei, 1 gesperrt, 2 nicht geprüfte Quellen bei --strict-sources.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
REGISTER = ROOT / "security-audit" / "REGISTER.md"

SEVERITIES = ("critical", "high", "medium", "low")
BLOCKING = {"critical", "high"}
LABELS_DE = {"critical": "kritisch", "high": "hoch", "medium": "mittel", "low": "tief"}
PR_LABEL_SEVERITY = {"kritisch": "critical", "hoch": "high", "mittel": "medium", "tief": "low"}
TARGET_RE = re.compile(r"Zielversion:?\s*v?(\d+)\.(\d+)", re.IGNORECASE)
LABEL_TARGET_RE = re.compile(r"^zielversion:\s*v?(\d+)\.(\d+)$", re.IGNORECASE)
DATE_RE = re.compile(r"\d{1,2}\.\d{1,2}\.\d{4}")
VERSION_RE = re.compile(r"(?<![\d.])(\d+)\.(\d+)(?:\.\d+)?(?![\d])")
NIGHTLY_REF_RE = re.compile(r"^(nightly/|bug-)")

Version = tuple[int, int]


class SourceUnavailable(Exception):
    """Quelle nicht abrufbar (Token fehlt, Rechte fehlen, Netz)."""


@dataclass
class Item:
    ident: str
    severity: str  # critical|high|medium|low
    target: Version | None = None  # beschlossene Zielversion, falls vorhanden
    due: bool = True  # False: Eintrag ist nicht fällig (nur REGISTER, Zielversion > Release/ohne)


@dataclass
class SourceResult:
    name: str
    checked: bool = True
    note: str = ""
    items: list[Item] = field(default_factory=list)
    deferred_dismissed: int = 0  # verworfene Warnungen mit Zielversion > Release


def parse_version(text: str) -> Version:
    m = re.search(r"(\d+)\.(\d+)", text)
    if not m:
        raise ValueError("keine Version erkannt")
    return int(m.group(1)), int(m.group(2))


def find_target(text: str) -> Version | None:
    m = TARGET_RE.search(text or "")
    return (int(m.group(1)), int(m.group(2))) if m else None


def is_blocker(item: Item, release: Version) -> bool:
    """Sperrt dieser Fund das Release?"""
    if not item.due:
        return False
    if item.severity in BLOCKING:
        return True
    # mittel/tief: nur entschieden, wenn bewusst auf eine spätere Version verschoben
    return not (item.target is not None and item.target > release)


def is_deferred(item: Item, release: Version) -> bool:
    return item.severity not in BLOCKING and item.target is not None and item.target > release


# ---------------------------------------------------------------- Quellen


def normalize_severity(value: str | None, fallback: str = "high") -> str:
    value = (value or "").lower()
    if value in SEVERITIES:
        return value
    return {"error": "high", "warning": "medium", "note": "low", "moderate": "medium"}.get(value, fallback)


def collect_prs(prs: list[dict], repo: str = "") -> SourceResult:
    result = SourceResult("Nachtlauf-/Bug-Pull-Requests")
    for pr in prs:
        # Fork-PRs zählen nicht (sonst könnte jeder mit einem Zweig `bug-x` das Release sperren).
        if repo and pr.get("head_repo") != repo:
            continue
        if not NIGHTLY_REF_RE.match(pr.get("ref") or ""):
            continue
        labels = [str(name) for name in pr.get("labels") or []]
        severity = "high"  # ohne Schwere-Label unklassifiziert = hoch
        target = find_target(pr.get("body") or "")
        for label in labels:
            if label.lower().startswith("schwere:"):
                severity = PR_LABEL_SEVERITY.get(label.split(":", 1)[1].strip().lower(), severity)
            m = LABEL_TARGET_RE.match(label.strip())
            if m:
                target = (int(m.group(1)), int(m.group(2)))
        result.items.append(Item(f"PR #{pr.get('number')}", severity, target))
    return result


def collect_alerts(name: str, alerts: list[dict], dismissed: list[dict], release: Version, kind: str) -> SourceResult:
    result = SourceResult(name)
    for alert in alerts:
        if kind == "dependabot":
            severity = normalize_severity((alert.get("security_advisory") or {}).get("severity"))
        else:
            rule = alert.get("rule") or {}
            severity = normalize_severity(rule.get("security_severity_level") or rule.get("severity"))
        result.items.append(Item(f"Warnung #{alert.get('number')}", severity))
    for alert in dismissed:
        target = find_target(alert.get("dismissed_comment") or "")
        if target is not None and target > release:
            result.deferred_dismissed += 1
    return result


def collect_advisories(advisories: list[dict]) -> SourceResult:
    result = SourceResult("Private Security Advisories")
    for adv in advisories:
        result.items.append(
            Item(
                f"Advisory {adv.get('ghsa_id')}",
                normalize_severity(adv.get("severity")),
                find_target(adv.get("description") or ""),
            )
        )
    return result


def split_row(line: str) -> list[str]:
    return [cell.strip() for cell in line.strip().strip("|").split("|")]


def collect_register(text: str, release: Version) -> SourceResult:
    """Offene Einträge (offen/geplant/teilweise) der REGISTER-Tabellen."""
    result = SourceResult("Fundregister (REGISTER.md)")
    columns: list[str] | None = None
    for line in text.splitlines():
        if not line.startswith("|"):
            columns = None
            continue
        cells = split_row(line)
        if cells and cells[0] == "ID":
            columns = cells
            continue
        if columns is None or set(line.replace("|", "").strip()) <= {"-", " "} or len(cells) < len(columns):
            continue
        row = dict(zip(columns, cells))
        status = row.get("Status", "").lower()
        if not re.match(r"(offen|geplant|teilweise)", status):
            continue
        prio = row.get("Prio", "").upper()
        severity = {"P1": "high", "P2": "medium"}.get(prio, "low")
        # Zielversion: höchste Version in «Version / Plan»; bei «geplant (X.Y)» die im Status.
        plan = row.get("Version / Plan", "")
        versions = [(int(a), int(b)) for a, b in VERSION_RE.findall(DATE_RE.sub("", plan))]
        if status.startswith("geplant"):
            versions += [(int(a), int(b)) for a, b in VERSION_RE.findall(DATE_RE.sub("", row.get("Status", "")))]
        target = max(versions) if versions else None
        # P1 sperrt immer; sonst nur, wenn die Zielversion <= Release (fällig, aber nicht erledigt)
        due = severity in BLOCKING or (target is not None and target <= release)
        # fällige mittel/tief gelten als unentschieden: kein beschlossener Aufschub (target bleibt None)
        item_target = target if (target is not None and target > release) else None
        result.items.append(Item(row.get("ID", "?"), severity, item_target, due))
    return result


# ---------------------------------------------------------------- gh-Zugriff


def gh_lines(path: str, jq: str, token: str | None) -> list[dict]:
    env = dict(os.environ)
    if token:
        env["GH_TOKEN"] = token
    try:
        proc = subprocess.run(
            ["gh", "api", "--paginate", path, "--jq", jq],
            capture_output=True,
            text=True,
            env=env,
            timeout=300,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise SourceUnavailable("gh nicht ausführbar") from exc
    if proc.returncode != 0:
        raise SourceUnavailable("Abruf abgelehnt oder fehlgeschlagen")
    return [json.loads(line) for line in proc.stdout.splitlines() if line.strip()]


def gather(repo: str, release: Version, gate_token: str | None, register_text: str | None) -> list[SourceResult]:
    results: list[SourceResult] = []

    def guarded(name: str, build) -> None:
        try:
            results.append(build())
        except SourceUnavailable as exc:
            results.append(SourceResult(name, checked=False, note=str(exc)))

    guarded(
        "Nachtlauf-/Bug-Pull-Requests",
        lambda: collect_prs(
            gh_lines(
                f"repos/{repo}/pulls?state=open&per_page=100",
                ".[] | {number, ref: .head.ref, head_repo: .head.repo.full_name, labels: [.labels[].name], body: (.body // \"\")}",
                None,
            ),
            repo,
        ),
    )
    guarded(
        "Code-Scanning-Warnungen",
        lambda: collect_alerts(
            "Code-Scanning-Warnungen",
            gh_lines(f"repos/{repo}/code-scanning/alerts?state=open&per_page=100", ".[] | {number, rule: {severity: .rule.severity, security_severity_level: .rule.security_severity_level}}", None),
            gh_lines(f"repos/{repo}/code-scanning/alerts?state=dismissed&per_page=100", ".[] | {dismissed_comment}", None),
            release,
            "code",
        ),
    )
    if gate_token:
        guarded(
            "Dependabot-Sicherheitswarnungen",
            lambda: collect_alerts(
                "Dependabot-Sicherheitswarnungen",
                gh_lines(f"repos/{repo}/dependabot/alerts?state=open&per_page=100", ".[] | {number, security_advisory: {severity: .security_advisory.severity}}", gate_token),
                gh_lines(f"repos/{repo}/dependabot/alerts?state=dismissed&per_page=100", ".[] | {dismissed_comment}", gate_token),
                release,
                "dependabot",
            ),
        )

        def advisories() -> SourceResult:
            found: list[dict] = []
            for state in ("draft", "triage"):
                found += gh_lines(
                    f"repos/{repo}/security-advisories?state={state}&per_page=100",
                    ".[] | {ghsa_id, severity, description: (.description // \"\")}",
                    gate_token,
                )
            return collect_advisories(found)

        guarded("Private Security Advisories", advisories)
    else:
        for name in ("Dependabot-Sicherheitswarnungen", "Private Security Advisories"):
            results.append(SourceResult(name, checked=False, note="kein RELEASE_GATE_TOKEN"))
    if register_text is not None:
        results.append(collect_register(register_text, release))
    else:
        results.append(SourceResult("Fundregister (REGISTER.md)", checked=False, note="Datei fehlt"))
    return results


# ---------------------------------------------------------------- Ausgabe


def render(results: list[SourceResult], release: Version, details: bool, public: bool = False) -> tuple[str, int, int]:
    lines = [f"## Release-Sperre für {release[0]}.{release[1]}", ""]
    # Öffentliche Ausgabe (CI): nur sperrend/verschoben, keine Aufschlüsselung nach Schwere
    # (Transparenz ohne Risiko: Zahl ungefixter kritischer Lücken nicht veröffentlichen).
    if public:
        lines += ["| Quelle | sperrend | verschoben |", "|---|---|---|"]
    else:
        lines += ["| Quelle | kritisch | hoch | mittel | tief | davon sperrend | verschoben |", "|---|---|---|---|---|---|---|"]
    blockers = 0
    unchecked = 0
    detail_lines: list[str] = []
    for res in results:
        if not res.checked:
            unchecked += 1
            lines.append(f"| {res.name} | nicht geprüft ({res.note}) |" + (" |" if public else " | | | | |"))
            continue
        counts = {sev: 0 for sev in SEVERITIES}
        for item in res.items:
            if item.due or item.severity in BLOCKING:
                counts[item.severity] += 1
        blocking = [i for i in res.items if is_blocker(i, release)]
        deferred = sum(1 for i in res.items if is_deferred(i, release)) + res.deferred_dismissed
        blockers += len(blocking)
        if public:
            lines.append(f"| {res.name} | {len(blocking)} | {deferred} |")
        else:
            lines.append(
            f"| {res.name} | {counts['critical']} | {counts['high']} | {counts['medium']} | {counts['low']} "
            f"| {len(blocking)} | {deferred} |"
        )
        for item in blocking:
            detail_lines.append(f"- {res.name}: {item.ident} ({LABELS_DE[item.severity]})")
    lines.append("")
    if blockers:
        lines.append(f"**Release gesperrt:** {blockers} offene(r) Fund(e). Kritisch/hoch müssen behoben, mittel/tief behoben oder mit Zielversion verschoben sein (RUNBOOK 49).")
    else:
        lines.append("Keine sperrenden Funde.")
    if unchecked:
        lines.append(f"**Hinweis:** {unchecked} Quelle(n) nicht geprüft; ohne RELEASE_GATE_TOKEN sind Dependabot-Warnungen und private Advisories nicht lesbar (RUNBOOK 49).")
    if details and detail_lines:
        lines += ["", "### Einzelheiten (nur lokal)", *detail_lines]
    return "\n".join(lines) + "\n", blockers, unchecked


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--version", required=True)
    parser.add_argument("--repo", default=os.environ.get("GITHUB_REPOSITORY", ""))
    parser.add_argument("--register", default=str(REGISTER))
    parser.add_argument("--strict-sources", action="store_true")
    parser.add_argument("--summary-file", default=os.environ.get("GITHUB_STEP_SUMMARY", ""))
    parser.add_argument("--details", action="store_true", help="Kennungen nennen (nur lokal, nicht in CI)")
    args = parser.parse_args(argv)

    try:
        release = parse_version(args.version)
    except ValueError:
        print("Ungültige Version (erwartet X.Y, X.Y.Z, vX.Y.Z oder release/X.Y-int).", file=sys.stderr)
        return 2
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", args.repo):
        print("--repo (owner/name) fehlt oder ist ungültig.", file=sys.stderr)
        return 2
    if args.details and os.environ.get("GITHUB_ACTIONS"):
        print("--details ist in CI nicht erlaubt (öffentliches Log).", file=sys.stderr)
        return 2

    register_path = Path(args.register)
    register_text = register_path.read_text(encoding="utf-8") if register_path.exists() else None
    results = gather(args.repo, release, os.environ.get("GATE_TOKEN") or None, register_text)
    text, blockers, unchecked = render(results, release, args.details, public=bool(os.environ.get("GITHUB_ACTIONS")))
    print(text)
    if args.summary_file:
        with open(args.summary_file, "a", encoding="utf-8") as handle:
            handle.write(text)
    if blockers:
        return 1
    if unchecked and args.strict_sources:
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
