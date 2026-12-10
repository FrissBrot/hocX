#!/usr/bin/env python3
"""Aussagen der öffentlichen Sicherheitsseite prüfen und für das Frontend erzeugen.

Quelle: ``website/content/security-claims.json`` - jede Aussage der Seite /security mit Text in
allen Sprachen aus ``i18n/locales.json``, Status und Belegen (Nutzer-Regel «Sicherheitsseite wahr
halten»: jede Aussage belegt und aktuell, Geplantes nie als vorhanden).

Status
- ``vorhanden``: technisch umgesetzt - mindestens ein Beleg vom Typ ``code`` oder ``test``.
- ``geplant``: ``planned_version`` (x.y, nach der geprüften Version) und mindestens ein Beleg vom
  Typ ``register`` oder ``runbook``; ein verwiesener Registereintrag darf nicht «umgesetzt» sein.
- ``betrieb``: Betriebsangabe (Standort, Abläufe, Regeln) - mindestens ein Beleg vom Typ
  ``runbook``, ``config`` oder ``register``.
- Ein Registereintrag mit Status «offen» belegt nie eine «vorhanden»- oder «betrieb»-Aussage.
- ``grenze``: ehrliche Einschränkung - mindestens ein Beleg beliebigen Typs.

Belege (``evidence``): ``{"type": code|test|runbook|config|register, "path": …}`` plus
- ``symbol`` (code, config, runbook): Text, der in der Datei vorkommen muss,
- ``test`` (test): Name des Tests (Python: ``def <name>(``, sonst Text in der Datei),
- ``symbol`` (register): ID einer Zeile in ``security-audit/REGISTER.md``.
Pfade sind relativ zum Repository, ohne ``..``; Verzeichnisse sind als Pfad erlaubt.

Weiter geprüft: Repository-Liste und Unterlagen (Pfade existieren), keine internen Adressen in
den Texten, die Version ist nicht älter als die zuletzt veröffentlichte Feature-Version im
``CHANGELOG.md`` (sonst: Seite für die neue Version neu prüfen), und die Übersicht im Register
stimmt mit den gezählten Einträgen überein (die Seite zeigt diese Zahlen).

Öffentliches Register (Plan 1.14 E, «Transparenz ohne Risiko»): Einträge, die noch nicht erledigt
sind (offen/geplant/teilweise), stehen nur allgemein im Register - keine Code-Stellen, Dateipfade,
Bezeichner oder Backticks (bei «teilweise» darf der Beleg den umgesetzten Teil nennen); Einzelheiten
liegen im privaten Register. P1/P2 nennen zusätzlich eine
Zielversion (x.y), «Betrieb» oder ausdrücklich «ohne Termin».

Zeilenanker (Plan 1.14 D): Die eingecheckte Datei enthält bewusst keine Zeilennummern. Beim Bau des
Frontend-Images (build-test-images.yml) schreibt ``--release-ref <commit>`` zusätzlich je Beleg die
Zeile, in der das Symbol bzw. der Test im gebauten Stand steht, und den Commit; die Seite verlinkt
dann das Release-Tag bzw. diesen Commit mit Zeile. Ohne Zeile (lokal, E2E) verlinkt sie die Datei.

Ziel: ``frontend/lib/website/security-claims.generated.json`` (das Frontend-Image enthält nur
``frontend/``, darum eingecheckt). Nie von Hand bearbeiten.

Aufruf:
  python3 scripts/check-security-claims.py                  # prüfen und Datei schreiben
  python3 scripts/check-security-claims.py --check          # CI/Pre-Commit: nur prüfen
  python3 scripts/check-security-claims.py --check --root D # anderen Stand prüfen
  python3 scripts/check-security-claims.py --release-ref SHA # Image-Bau: mit Zeilen und Commit
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

SOURCE = "website/content/security-claims.json"
OUTPUT = "frontend/lib/website/security-claims.generated.json"
REGISTER = "security-audit/REGISTER.md"

SECTIONS = ("hero", "transparenz", "ki", "releases", "konten", "mandanten", "infrastruktur", "daten", "meldungen", "fragen")
SLOTS = ("lead", "bullet", "fact", "vault", "limit", "card", "text", "stack", "stack-caption", "separation", "step", "detail",
         "times", "confirm", "layer", "caption", "planned", "note", "stat", "report", "faq")
STATUSES = ("vorhanden", "geplant", "betrieb", "grenze")
EVIDENCE_TYPES = ("code", "test", "runbook", "config", "register")
TONES = ("stop", "ok", "info")
WEBSITE_PAGES = ("privacy", "terms", "subprocessors", "changes", "nonprofit", "security")
REGISTER_STATUSES = ("umgesetzt", "teilweise", "geplant", "akzeptiert", "offen")
# Gezählt werden die Tabellen dieser Abschnitte (Übersicht im Register = Summe daraus)
REGISTER_COUNTED = ("## Register (", "## Bedrohungsmodell-Review")
_ID = re.compile(r"^[A-Z][A-Z0-9]*(?:-[A-Z0-9]+)+$")
_VERSION = re.compile(r"^(\d+)\.(\d+)\.0$")
_PLANNED = re.compile(r"^(\d+)\.(\d+)$")
_RELEASED = re.compile(r"(?m)^## \[(\d+)\.(\d+)\.(\d+)\]")
# Interne Details, die Angriffe erleichtern: IP-Adressen, interne Hostnamen, Ports
_FORBIDDEN = (
    (re.compile(r"\b\d{1,3}(?:\.\d{1,3}){3}\b"), "IP-Adresse"),
    (re.compile(r"\blocalhost\b|\.internal\b|\.local\b|\.ziti\b", re.I), "interner Hostname"),
    (re.compile(r":\d{2,5}\b"), "Portnummer"),
)
_MAX_TEXT = 600


def _localized(value: object, locales: list[str], where: str, errors: list[str]) -> dict[str, str]:
    if not isinstance(value, dict):
        errors.append(f"{where}: Texte je Sprache fehlen ({', '.join(locales)})")
        return {}
    result: dict[str, str] = {}
    for locale in locales:
        text = value.get(locale)
        if not isinstance(text, str) or not text.strip():
            errors.append(f"{where}: Text für «{locale}» fehlt")
            continue
        if len(text) > _MAX_TEXT:
            errors.append(f"{where}: Text für «{locale}» länger als {_MAX_TEXT} Zeichen")
        if "[[" in text or "TODO" in text:
            errors.append(f"{where}: Platzhalter im Text für «{locale}»")
        for pattern, label in _FORBIDDEN:
            if pattern.search(text):
                errors.append(f"{where}: {label} im Text für «{locale}» (keine internen Details auf der Website)")
        result[locale] = text.strip()
    unknown = sorted(set(value) - set(locales))
    if unknown:
        errors.append(f"{where}: unbekannte Sprache(n) {', '.join(unknown)}")
    return result


def _safe_path(root: Path, raw: object, where: str, errors: list[str], *, allow_empty: bool = False) -> Path | None:
    if not isinstance(raw, str) or (not raw and not allow_empty):
        errors.append(f"{where}: Pfad fehlt")
        return None
    if raw.startswith("/") or ".." in Path(raw).parts:
        errors.append(f"{where}: Pfad «{raw}» muss relativ zum Repository sein (ohne ..)")
        return None
    path = root / raw
    if not path.exists():
        errors.append(f"{where}: «{raw}» gibt es nicht (Beleg veraltet - Aussage prüfen)")
        return None
    return path


def parse_register(text: str) -> tuple[dict[str, str], dict[str, int], dict[str, int]]:
    """IDs mit Status (alle Tabellen), gezählte Status (REGISTER_COUNTED) und die Übersichtstabelle."""
    rows: dict[str, str] = {}
    counts = {status: 0 for status in REGISTER_STATUSES}
    overview: dict[str, int] = {}
    section = ""
    header: list[str] = []
    for line in text.splitlines():
        if line.startswith("## "):
            section = line
            header = []
            continue
        if not line.startswith("|"):
            header = []
            continue
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if not header:
            header = cells
            continue
        if set(line.replace("|", "").strip()) <= set("-: "):
            continue
        if section.startswith("## Übersicht") and len(cells) >= 2:
            label = cells[0].strip("* ")
            number = cells[1].strip("* ")
            if number.isdigit():
                overview[label] = int(number)
            continue
        if "Status" not in header or "ID" not in header:
            continue
        rid = cells[header.index("ID")]
        status = cells[header.index("Status")] if len(cells) > header.index("Status") else ""
        rows[rid] = status
        if section.startswith(REGISTER_COUNTED):
            kind = next((s for s in REGISTER_STATUSES if status.startswith(s)), None)
            if kind:
                counts[kind] += 1
    return rows, counts, overview


_OPEN_STATUSES = ("offen", "geplant", "teilweise")
_DETAIL_PATTERNS = (
    (re.compile(r"`"), "Backticks (Code)"),
    (re.compile(r"\b[\w.-]+/[\w./-]*\.(?:py|tsx?|m?js|json|ya?ml|sh|sql|md|toml|conf)\b|\b\w+\.(?:py|tsx?|sh|sql)\b"), "Dateipfad"),
    (re.compile(r"\b[a-z][a-z0-9]*_[a-z0-9_]+\b|\b[A-Z][A-Z0-9]*_[A-Z0-9_]+\b"), "Bezeichner aus dem Code"),
    (re.compile(r"\b\w+\(\)"), "Funktionsname"),
)
# Inhalt, der auch ohne Code-Stellen eine Lücke beschreibt: konkrete Bibliotheken eines offenen
# Rests und Formulierungen, die Weg oder Wirkung eines Angriffs nennen.
_CONTENT_PATTERNS = (
    (re.compile(r"\b(?:fontTools|Pillow|OpenCV|onnxruntime|pyclamd|ImageMagick|PyMuPDF|libvips|ffmpeg|exiftool)\b", re.I), "Bibliothek eines offenen Rests"),
    (re.compile(r"Sperrliste|Positivliste|genügt zur|genügt für|reicht zur|reicht aus, um|umgehbar|\bbypass|fail-open|im Klartext", re.I), "Angriffsweg"),
)
# Übergang 1.14: diese Einträge ändert der parallele Betriebs-Fix-PR (#301, fix/1.14-review-betrieb).
# Um Konflikte zu vermeiden, werden sie erst nach dessen Merge allgemein gefasst - danach hier entfernen.
_PENDING_GENERALIZE = frozenset({"A-05", "B-03", "B-04", "B-08", "B-09", "TM-17", "C-06", "TM-06"})
_TARGET = re.compile(r"(?<![\d.])\d+\.\d+(?![\d])|\bBetrieb\b|ohne Termin", re.I)


def check_register_public(text: str) -> list[str]:
    """Nicht erledigte Einträge nur allgemein (Transparenz ohne Risiko), P1/P2 mit Zielversion."""
    errors: list[str] = []
    header: list[str] = []
    for line in text.splitlines():
        if not line.startswith("|"):
            header = []
            continue
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if not header:
            header = cells
            continue
        if set(line.replace("|", "").strip()) <= set("-: ") or "Status" not in header or "ID" not in header:
            continue
        row = dict(zip(header, cells))
        status = row.get("Status", "")
        if not status.startswith(_OPEN_STATUSES):
            continue
        rid = row.get("ID", "?")
        if rid in _PENDING_GENERALIZE:
            continue
        for column, value in row.items():
            if column == "ID":
                continue
            # «teilweise»: der Beleg darf Code-Stellen des umgesetzten Teils nennen, aber keine Lücke beschreiben
            patterns = _CONTENT_PATTERNS if column == "Beleg" and status.startswith("teilweise") else _DETAIL_PATTERNS + _CONTENT_PATTERNS
            for pattern, label in patterns:
                if pattern.search(value):
                    errors.append(f"{REGISTER} › {rid}: {label} in «{column}» - nicht erledigte Einträge öffentlich nur allgemein, Einzelheiten ins private Register")
                    break
        if row.get("Prio") in ("P1", "P2") and not _TARGET.search(" ".join([status, *(v for k, v in row.items() if k.startswith("Version"))])):
            errors.append(f"{REGISTER} › {rid}: offener {row.get('Prio')}-Eintrag ohne Zielversion («Version / Plan»: x.y, «Betrieb» oder «ohne Termin»)")
    return errors


SECURITY_MODEL = "security-audit/SECURITY_MODEL.md"


def check_model_public(text: str) -> list[str]:
    """Sicherheitsmodell: die Spalte «Bekannte Grenze» nennt Grenzen nur allgemein (wie das Register)."""
    errors: list[str] = []
    header: list[str] = []
    for line in text.splitlines():
        if not line.startswith("|"):
            header = []
            continue
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if not header:
            header = cells
            continue
        if "Bekannte Grenze" not in header or set(line.replace("|", "").strip()) <= set("-: "):
            continue
        value = cells[header.index("Bekannte Grenze")] if len(cells) > header.index("Bekannte Grenze") else ""
        for pattern, label in _DETAIL_PATTERNS + _CONTENT_PATTERNS:
            if pattern.search(value):
                errors.append(f"{SECURITY_MODEL} › {cells[0]}: {label} in «Bekannte Grenze» - Grenzen öffentlich nur allgemein")
                break
    return errors


def _symbol_line(content: str, needle: str, *, python_test: bool = False) -> int | None:
    """Erste Zeile (1-basiert), in der der Beleg steht - Grundlage für den Zeilenanker."""
    pattern = re.compile(rf"\bdef {re.escape(needle)}\(") if python_test else None
    for number, line in enumerate(content.splitlines(), start=1):
        if (pattern.search(line) if pattern else needle in line):
            return number
    return None


def _check_evidence(root: Path, evidence: object, where: str, register_rows: dict[str, str], errors: list[str], *, lines: bool = False) -> list[dict]:
    if not isinstance(evidence, list) or not evidence:
        errors.append(f"{where}: mindestens ein Beleg nötig («evidence»)")
        return []
    checked: list[dict] = []
    for index, item in enumerate(evidence):
        ewhere = f"{where} › evidence[{index}]"
        if not isinstance(item, dict) or item.get("type") not in EVIDENCE_TYPES:
            errors.append(f"{ewhere}: «type» muss eines von {', '.join(EVIDENCE_TYPES)} sein")
            continue
        kind = item["type"]
        path = _safe_path(root, item.get("path"), ewhere, errors)
        if path is None:
            continue
        if kind == "register":
            if item["path"] != REGISTER:
                errors.append(f"{ewhere}: Register-Belege verweisen auf {REGISTER}")
                continue
            rid = item.get("symbol")
            if rid not in register_rows:
                errors.append(f"{ewhere}: Registereintrag «{rid}» gibt es nicht")
                continue
            checked.append({"type": kind, "path": item["path"], "label": rid, "register_status": register_rows[rid]})
            continue
        if path.is_dir():
            if kind == "test" or item.get("symbol"):
                errors.append(f"{ewhere}: «{item['path']}» ist ein Verzeichnis - Test/Symbol braucht eine Datei")
                continue
            checked.append({"type": kind, "path": item["path"], "label": item["path"]})
            continue
        content = path.read_text(encoding="utf-8", errors="replace")
        if kind == "test":
            name = item.get("test")
            if not isinstance(name, str) or not name:
                errors.append(f"{ewhere}: «test» (Name des Tests) fehlt")
                continue
            found = re.search(rf"\bdef {re.escape(name)}\(", content) if path.suffix == ".py" and name.startswith("test_") else name in content
            if not found:
                errors.append(f"{ewhere}: Test «{name}» gibt es in {item['path']} nicht (mehr)")
                continue
            entry = {"type": kind, "path": item["path"], "label": name}
            if lines:
                entry["line"] = _symbol_line(content, name, python_test=path.suffix == ".py" and name.startswith("test_"))
            checked.append(entry)
            continue
        symbol = item.get("symbol")
        if not isinstance(symbol, str) or not symbol:
            errors.append(f"{ewhere}: «symbol» (Text in der Datei) fehlt")
            continue
        if symbol not in content:
            errors.append(f"{ewhere}: «{symbol}» steht nicht (mehr) in {item['path']} - Aussage prüfen")
            continue
        # Im Repo bewusst keine Zeilennummer: sie änderte sich mit jeder Bearbeitung der fremden Datei.
        # Markdown-Belege verlinken die Überschrift (Anker); die Zeile der übrigen schreibt nur der
        # Image-Bau (--release-ref), passend zum gebauten Commit.
        entry = {"type": kind, "path": item["path"], "label": symbol}
        anchor = _heading_anchor(content, symbol) if path.suffix == ".md" else None
        if anchor:
            entry["anchor"] = anchor
        elif lines:
            entry["line"] = _symbol_line(content, symbol)
        checked.append(entry)
    return checked


def _heading_anchor(content: str, symbol: str) -> str | None:
    """GitHub-Anker der ersten Markdown-Überschrift, die `symbol` enthält (None, wenn keine)."""
    for line in content.splitlines():
        match = re.match(r"#{1,6}\s+(.*?)\s*#*\s*$", line)
        if match and symbol in match.group(1):
            text = re.sub(r"[`*_\[\]]", "", match.group(1)).lower()
            text = re.sub(r"[^\w\- ]", "", text, flags=re.UNICODE).strip().replace(" ", "-")
            return text or None
    return None


def build(root: Path, release_ref: str | None = None) -> tuple[dict, list[str]]:
    errors: list[str] = []
    locales = list(json.loads((root / "i18n/locales.json").read_text(encoding="utf-8"))["locales"])
    try:
        data = json.loads((root / SOURCE).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return {}, [f"{SOURCE}: nicht lesbar ({exc})"]
    register_text = (root / REGISTER).read_text(encoding="utf-8")
    register_rows, register_counts, overview = parse_register(register_text)

    # Register-Übersicht = gezählte Einträge (die Seite zeigt diese Zahlen)
    total = sum(register_counts.values())
    if overview.get("Summe") != total or any(overview.get(status) != count for status, count in register_counts.items()):
        errors.append(f"{REGISTER}: Übersicht stimmt nicht mit den Einträgen überein (gezählt: {register_counts}, Summe {total})")
    errors.extend(check_register_public(register_text))
    model = root / SECURITY_MODEL
    if model.exists():
        errors.extend(check_model_public(model.read_text(encoding="utf-8")))

    version_text = str(data.get("version", ""))
    version_match = _VERSION.fullmatch(version_text)
    if not version_match:
        errors.append(f"{SOURCE}: «version» muss x.y.0 sein")
        version = (0, 0)
    else:
        version = (int(version_match.group(1)), int(version_match.group(2)))
        changelog = (root / "CHANGELOG.md").read_text(encoding="utf-8")
        released = [(int(a), int(b)) for a, b, _ in _RELEASED.findall(changelog)]
        if released and max(released) > version:
            latest = ".".join(map(str, max(released)))
            errors.append(f"{SOURCE}: geprüft für {version_text}, veröffentlicht ist {latest} - alle Aussagen gegen den neuen Stand prüfen und «version»/«reviewed_at» nachführen")
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(data.get("reviewed_at", ""))):
        errors.append(f"{SOURCE}: «reviewed_at» (JJJJ-MM-TT) fehlt")
    for key in ("repository_url", "report_url"):
        if not str(data.get(key, "")).startswith("https://github.com/"):
            errors.append(f"{SOURCE}: «{key}» muss auf github.com zeigen")

    claims_out = []
    seen: set[str] = set()
    raw_claims = data.get("claims")
    if not isinstance(raw_claims, list) or not raw_claims:
        errors.append(f"{SOURCE}: «claims» ist leer")
        raw_claims = []
    for index, claim in enumerate(raw_claims):
        cid = claim.get("id") if isinstance(claim, dict) else None
        where = f"{SOURCE} › {cid or f'claims[{index}]'}"
        if not isinstance(cid, str) or not _ID.fullmatch(cid):
            errors.append(f"{where}: «id» fehlt oder ist ungültig (z. B. ACC-S1)")
            continue
        if cid in seen:
            errors.append(f"{where}: «id» doppelt")
        seen.add(cid)
        section, slot, status = claim.get("section"), claim.get("slot"), claim.get("status")
        if section not in SECTIONS:
            errors.append(f"{where}: unbekannter Abschnitt «{section}»")
        if slot not in SLOTS:
            errors.append(f"{where}: unbekannter Platz «{slot}»")
        if status not in STATUSES:
            errors.append(f"{where}: «status» muss eines von {', '.join(STATUSES)} sein")
            continue
        out: dict = {"id": cid, "section": section, "slot": slot, "status": status}
        if claim.get("group") is not None:
            out["group"] = str(claim["group"])
        for key in ("label", "title", "outcome"):
            if key in claim:
                out[key] = _localized(claim[key], locales, f"{where} › {key}", errors)
        out["text"] = _localized(claim.get("text"), locales, f"{where} › text", errors)
        if "outcome" in claim:
            if claim.get("tone") not in TONES:
                errors.append(f"{where}: «tone» muss eines von {', '.join(TONES)} sein")
            out["tone"] = claim.get("tone")
        if "values" in claim:
            values = claim["values"]
            if not isinstance(values, dict) or not all(isinstance(v, (int, float)) for v in values.values()):
                errors.append(f"{where}: «values» muss Zahlen enthalten")
            out["values"] = values
        evidence = _check_evidence(root, claim.get("evidence"), where, register_rows, errors, lines=release_ref is not None)
        kinds = {item["type"] for item in evidence}
        if status == "vorhanden" and not kinds & {"code", "test"}:
            errors.append(f"{where}: «vorhanden» braucht einen Beleg im Code oder in einem Test (sonst «betrieb» oder «geplant»)")
        if status == "betrieb" and not kinds & {"runbook", "config", "register"}:
            errors.append(f"{where}: «betrieb» braucht einen Beleg im Betriebshandbuch, in der Konfiguration oder im Register")
        if status in ("vorhanden", "betrieb"):
            for item in evidence:
                if item["type"] == "register" and item["register_status"].startswith("offen"):
                    errors.append(f"{where}: Registereintrag {item['label']} ist offen - eine offene Feststellung belegt keine «{status}»-Aussage (Aussage einschränken oder als «grenze» führen)")
        if status == "geplant":
            planned = str(claim.get("planned_version", ""))
            match = _PLANNED.fullmatch(planned)
            if not match:
                errors.append(f"{where}: «geplant» braucht «planned_version» (x.y)")
            elif (int(match.group(1)), int(match.group(2))) <= version:
                errors.append(f"{where}: geplant für {planned}, die Seite gilt schon für {version_text} - umgesetzt (dann «vorhanden» mit Beleg) oder Plan nachführen")
            if not kinds & {"register", "runbook"}:
                errors.append(f"{where}: «geplant» braucht einen Beleg im Register oder Betriebshandbuch")
            for item in evidence:
                if item["type"] == "register" and item["register_status"].startswith("umgesetzt"):
                    errors.append(f"{where}: Registereintrag {item['label']} ist umgesetzt - Aussage auf «vorhanden» umstellen")
            out["planned_version"] = planned
        elif "planned_version" in claim:
            errors.append(f"{where}: «planned_version» nur bei «geplant»")
        out["evidence"] = [{k: v for k, v in item.items() if k != "register_status"} for item in evidence]
        claims_out.append(out)

    repository = []
    for index, item in enumerate(data.get("repository") or []):
        where = f"{SOURCE} › repository[{index}]"
        if _safe_path(root, item.get("path"), where, errors):
            repository.append({"path": item["path"], "is_dir": (root / item["path"]).is_dir(),
                               "text": _localized(item.get("text"), locales, f"{where} › text", errors)})
    resources = []
    for index, item in enumerate(data.get("resources") or []):
        where = f"{SOURCE} › resources[{index}]"
        targets = [key for key in ("repo_path", "page", "anchor") if key in item]
        if len(targets) != 1:
            errors.append(f"{where}: genau eines von repo_path, page, anchor")
            continue
        if "repo_path" in item:
            _safe_path(root, item["repo_path"], where, errors, allow_empty=True)
        elif "page" in item and item["page"] not in WEBSITE_PAGES:
            errors.append(f"{where}: unbekannte Website-Seite «{item['page']}»")
        elif "anchor" in item and item["anchor"] not in SECTIONS:
            errors.append(f"{where}: Anker «{item['anchor']}» ist kein Abschnitt")
        resources.append({**{key: item[key] for key in ("id", *targets)},
                          "title": _localized(item.get("title"), locales, f"{where} › title", errors),
                          "text": _localized(item.get("text"), locales, f"{where} › text", errors)})

    generated = {
        "_hinweis": f"Generiert von scripts/check-security-claims.py aus {SOURCE} und {REGISTER} - nicht von Hand bearbeiten.",
        "version": version_text,
        "reviewed_at": data.get("reviewed_at"),
        "repository_url": data.get("repository_url"),
        "report_url": data.get("report_url"),
        "register": {**register_counts, "total": total},
        **({"source_ref": release_ref} if release_ref else {}),
        "repository": repository,
        "resources": resources,
        "claims": claims_out,
    }
    return generated, errors


def render(generated: dict) -> str:
    return json.dumps(generated, ensure_ascii=False, indent=2) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--check", action="store_true", help="nur prüfen, nichts schreiben")
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--release-ref", help="Commit des Image-Baus: Belege mit Zeilennummer und Commit schreiben (nur im Build, nie einchecken)")
    args = parser.parse_args(argv)
    root: Path = args.root
    if args.release_ref is not None and (args.check or not re.fullmatch(r"[0-9a-f]{7,40}", args.release_ref)):
        print("Sicherheitsseite: --release-ref braucht einen Commit (hex) und schliesst --check aus", file=sys.stderr)
        return 2
    generated, errors = build(root, args.release_ref)
    output = root / OUTPUT
    if args.check and not errors:
        current = output.read_text(encoding="utf-8") if output.exists() else None
        if current != render(generated):
            errors.append(f"{OUTPUT} ist nicht aktuell: python3 scripts/check-security-claims.py ausführen")
    if errors:
        for error in errors:
            print(f"Sicherheitsseite: {error}", file=sys.stderr)
        return 1
    if not args.check:
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(render(generated), encoding="utf-8")
    counts = {status: sum(1 for claim in generated["claims"] if claim["status"] == status) for status in STATUSES}
    print(f"Sicherheitsseite: ok ({len(generated['claims'])} Aussagen: " + ", ".join(f"{n} {s}" for s, n in counts.items()) + ")")
    return 0


if __name__ == "__main__":
    sys.exit(main())
