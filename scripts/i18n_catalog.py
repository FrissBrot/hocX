"""Katalog-Lader für messages/<locale>/ (gemeinsam für die i18n-Skripte).

Ein Namespace ist eine Datei ``<namespace>.json`` oder ein Ordner ``<namespace>/<teil>.json``;
die Teildateien werden tief zusammengeführt (Keys unverändert), ein doppelter Key ist ein Fehler.
Gegenstück im Frontend: frontend/i18n/load-messages.ts.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any


class CatalogError(ValueError):
    """Doppelter Key, Datei+Ordner gleichzeitig oder ungültiges JSON."""


def namespace_names(locale_dir: Path) -> list[str]:
    names = {p.stem for p in locale_dir.glob("*.json")}
    names |= {p.name for p in locale_dir.iterdir() if p.is_dir() and any(p.glob("*.json"))}
    return sorted(names)


def namespace_files(locale_dir: Path, namespace: str) -> list[Path]:
    """Quelldateien eines Namespace (eine Datei oder die Teildateien des Ordners, sortiert)."""
    file = locale_dir / f"{namespace}.json"
    folder = locale_dir / namespace
    if file.is_file() and folder.is_dir():
        raise CatalogError(f"{locale_dir}: Namespace «{namespace}» liegt als Datei und als Ordner vor")
    if file.is_file():
        return [file]
    return sorted(folder.glob("*.json"))


def _merge(target: dict, source: dict, where: str, prefix: str = "") -> None:
    for key, value in source.items():
        here = f"{prefix}.{key}" if prefix else key
        if key not in target:
            target[key] = value
        elif isinstance(target[key], dict) and isinstance(value, dict):
            _merge(target[key], value, where, here)
        else:
            raise CatalogError(f"Doppelter Key «{here}» in {where}")


def load_namespace(locale_dir: Path, namespace: str) -> Any:
    files = namespace_files(locale_dir, namespace)
    if not files:
        raise CatalogError(f"{locale_dir}: Namespace «{namespace}» fehlt")
    if len(files) == 1 and files[0].name == f"{namespace}.json":
        return json.loads(files[0].read_text(encoding="utf-8"))
    merged: dict = {}
    for path in files:
        try:
            content = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise CatalogError(f"{path}: ungültiges JSON ({exc})") from exc
        if not isinstance(content, dict):
            raise CatalogError(f"{path}: oberste Ebene muss ein Objekt sein")
        _merge(merged, content, str(path))
    return merged


def load_catalog(locale_dir: Path) -> dict[str, Any]:
    return {ns: load_namespace(locale_dir, ns) for ns in namespace_names(locale_dir)}


def relative_structure(locale_dir: Path) -> list[str]:
    """Dateistruktur eines Locale-Ordners (relative Pfade), für den Vergleich zwischen Sprachen."""
    return sorted(p.relative_to(locale_dir).as_posix() for p in locale_dir.rglob("*.json"))


# ── Backend-Kataloge ↔ Übersetzungen (F-325) ─────────────────────────────────────────────
# Das Backend liefert technische Schlüssel (Job-Namen, Prüfungen, Mail-Arten, Überspringgründe),
# das Frontend übersetzt sie über messages/<locale>/admin/*.json. Fehlt dort ein Schlüssel,
# erscheint in der Oberfläche der rohe Code. Die Schlüssel werden statisch (Regex) aus dem
# Backend-Quelltext gelesen, damit das Skript ohne Backend-Abhängigkeiten läuft.

import re  # noqa: E402

REPO = Path(__file__).resolve().parents[1]
BACKEND_APP = REPO / "backend/app"


def _src(rel: str) -> str:
    return (BACKEND_APP / rel).read_text(encoding="utf-8")


def backend_job_names() -> set[str]:
    src = _src("core/job_registry.py")
    names = set(re.findall(r'\b_loop\(\s*"([a-z0-9_]+)"', src))
    names |= set(re.findall(r'\bname="([a-z0-9_]+)"', src))
    return names


def backend_health_checks() -> set[str]:
    src = _src("services/system_health_service.py")
    return set(re.findall(r'_run_check\(\s*"([a-z0-9_]+)"', src)) | set(re.findall(r'\bkey="([a-z0-9_]+)"', src))


def backend_mail_kinds() -> set[str]:
    src = _src("notifications/catalog.py")
    return {key.replace(".", "_") for key in re.findall(r'^\s+"[a-z_.]+": Kind\(\s*"([a-z_.]+)"', src, re.M)}


def backend_mail_skip_reasons() -> set[str]:
    src = _src("notifications/dispatch.py")
    reasons = set(re.findall(r'_skip\([^\n]*?,\s*"([a-z_]+)"\)', src))
    block = re.search(r"def recipient_block_reason.*?\n\n\n", src, re.S)
    if block:
        reasons |= set(re.findall(r'return "([a-z_]+)"', block.group(0)))
    return reasons


def backend_job_categories_and_services() -> tuple[set[str], set[str]]:
    src = _src("core/job_registry.py")

    def literal(name: str) -> set[str]:
        match = re.search(rf"^{name} = Literal\[(.*?)\]", src, re.M)
        return set(re.findall(r'"([a-z0-9_-]+)"', match.group(1))) if match else set()

    return literal("JobCategory"), literal("JobService")


# (Bezeichnung, (Namespace, Punkt-Pfad im Namespace), Soll-Menge)
def backend_catalog_expectations() -> list[tuple[str, tuple[str, ...], set[str]]]:
    categories, services = backend_job_categories_and_services()
    return [
        ("Job-Namen (core/job_registry.py)", ("admin", "jobs.jobNames"), backend_job_names()),
        ("Job-Kategorien (core/job_registry.py)", ("admin", "jobs.category"), categories),
        ("Job-Dienste (core/job_registry.py)", ("admin", "jobs.service"), services),
        ("Systemprüfungen (services/system_health_service.py)", ("admin", "system.checks"), backend_health_checks()),
        ("Mail-Arten (notifications/catalog.py)", ("admin", "emailLog.kinds"), backend_mail_kinds()),
        ("Mail-Überspringgründe (notifications/dispatch.py)", ("admin", "emailLog.reasons"), backend_mail_skip_reasons()),
    ]
