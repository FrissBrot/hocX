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
