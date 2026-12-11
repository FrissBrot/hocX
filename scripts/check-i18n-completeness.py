#!/usr/bin/env python3
"""Prueft die Translation Catalogs beider Frontends gegen die zentrale Locale-Konfiguration.

    python3 scripts/check-i18n-completeness.py

Bezieht die unterstuetzten Sprachen AUSSCHLIESSLICH aus i18n/locales.json (Source of Truth,
siehe scripts/sync-i18n-config.py) - keine Sprachliste hier im Skript. Eine neu in
i18n/locales.json registrierte Sprache wird beim naechsten Lauf automatisch geprueft, ohne
dass dieses Skript angepasst werden muss.

Geprueft wird pro App (APP_ROOTS - das sind Verzeichnisse, keine Sprachen, daher bewusst fest):
  1. Jede registrierte Locale hat ein messages/<locale>/-Verzeichnis.
  2. Kein messages/<locale>/-Verzeichnis existiert fuer eine nicht (mehr) registrierte Locale.
  3. Jede Locale hat denselben Satz an Namespaces wie die Default-Locale. Ein Namespace ist eine
     Datei messages/<locale>/<namespace>.json oder ein Ordner messages/<locale>/<namespace>/<teil>.json
     (Teildateien werden tief zusammengefuehrt; doppelte Keys ueber Teildateien sind ein Fehler).
     Die Dateistruktur (auch die Aufteilung in Teildateien) ist in allen Locales identisch.
  4. Jede Namespace-Datei ist gueltiges JSON mit identischer, vollstaendig verschachtelter
     Key-Struktur ueber alle Locales hinweg (fehlende UND zusaetzliche/verwaiste Keys).
  5. Kein Leaf-Wert ist ein leerer String (das waere eine de-facto fehlende Uebersetzung).
  6. Backend-Kataloge <-> Uebersetzungen (F-325): jeder Job-Name, jede Job-Kategorie und jeder
     Job-Dienst, jede Systempruefung, jede Mail-Art und jeder Mail-Ueberspringgrund aus dem
     Backend hat in jeder Locale einen Text (sonst zeigt die Oberflaeche den rohen Code).

Bei jedem Fund: Exit-Code 1 und eine fuer Menschen lesbare Liste, gruppiert wie
"Missing translations in fr: - participants.import.success".
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
from i18n_catalog import CatalogError, backend_catalog_expectations, load_namespace, namespace_names, relative_structure  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
LOCALES_SOURCE = ROOT / "i18n/locales.json"

# Nur Projektstruktur (welche Apps haben ueberhaupt Translation Catalogs), keine Sprachliste.
APP_ROOTS = ["frontend", "abgabebox-frontend"]


def load_registered_locales() -> tuple[str, list[str]]:
    data = json.loads(LOCALES_SOURCE.read_text(encoding="utf-8"))
    locales = sorted(data["locales"].keys())
    return data["defaultLocale"], locales


def flatten(obj: Any, prefix: str = "") -> dict[str, Any]:
    """Platt gezogene dotted-path -> Leaf-Wert Map, z.B. {'participants.delete.confirmTitle': '...'}."""
    out: dict[str, Any] = {}
    if isinstance(obj, dict):
        for key, value in obj.items():
            path = f"{prefix}.{key}" if prefix else key
            out.update(flatten(value, path))
    else:
        out[prefix] = obj
    return out


def rel(p: Path) -> str:
    return str(p.relative_to(ROOT))


def check_app(app: str, default_locale: str, locales: list[str]) -> list[str]:
    problems: list[str] = []
    messages_dir = ROOT / app / "messages"
    if not messages_dir.is_dir():
        # App hat (noch) keine Kataloge - kein Fehler an sich, wird aber nicht geprueft.
        return problems

    present_locale_dirs = sorted(p.name for p in messages_dir.iterdir() if p.is_dir())

    for locale in locales:
        if locale not in present_locale_dirs:
            problems.append(f"{app}: Locale '{locale}' ist registriert, hat aber kein messages/{locale}/-Verzeichnis")

    for present in present_locale_dirs:
        if present not in locales:
            problems.append(f"{app}: messages/{present}/ existiert, aber '{present}' ist in i18n/locales.json nicht (mehr) registriert")

    active_locales = [loc for loc in locales if loc in present_locale_dirs]
    if default_locale not in active_locales:
        # Ohne Default-Katalog ist ein Namespace-Soll-Vergleich sinnlos - oben bereits gemeldet.
        return problems

    default_dir = messages_dir / default_locale
    default_namespaces = namespace_names(default_dir)
    default_structure = relative_structure(default_dir)

    # Pro Namespace: geparste Inhalte aller Locales sammeln, dann Keys vergleichen.
    catalogs: dict[str, dict[str, dict[str, Any]]] = {}  # namespace -> locale -> flattened
    for locale in active_locales:
        locale_dir = messages_dir / locale
        locale_namespaces = namespace_names(locale_dir)

        missing_ns = sorted(set(default_namespaces) - set(locale_namespaces))
        extra_ns = sorted(set(locale_namespaces) - set(default_namespaces))
        for ns in missing_ns:
            problems.append(f"{app}/{locale}: Namespace fehlt: messages/{locale}/{ns}(.json)")
        for ns in extra_ns:
            problems.append(f"{app}/{locale}: verwaister Namespace ohne Entsprechung in {default_locale}: messages/{locale}/{ns}(.json)")

        # Gleiche Dateistruktur (auch die Aufteilung in Teildateien) in jeder Sprache
        if locale != default_locale:
            structure = relative_structure(locale_dir)
            for path in sorted(set(default_structure) - set(structure)):
                problems.append(f"{app}/{locale}: Datei fehlt gegenueber {default_locale}: messages/{locale}/{path}")
            for path in sorted(set(structure) - set(default_structure)):
                problems.append(f"{app}/{locale}: Datei ohne Entsprechung in {default_locale}: messages/{locale}/{path}")

        for ns in locale_namespaces:
            try:
                content = load_namespace(locale_dir, ns)
            except CatalogError as exc:
                problems.append(f"{app}/{locale}: {exc}")
                continue
            except json.JSONDecodeError as exc:
                problems.append(f"{app}/{locale}/{ns}: ungueltiges JSON ({exc})")
                continue
            if not isinstance(content, dict):
                problems.append(f"{app}/{locale}/{ns}: oberste Ebene muss ein Objekt sein")
                continue
            catalogs.setdefault(ns, {})[locale] = flatten(content)

    for ns, by_locale in catalogs.items():
        if default_locale not in by_locale:
            continue  # bereits oben als fehlende Datei gemeldet
        default_keys = set(by_locale[default_locale].keys())
        for locale in active_locales:
            if locale == default_locale or locale not in by_locale:
                continue
            locale_keys = set(by_locale[locale].keys())
            missing = sorted(default_keys - locale_keys)
            extra = sorted(locale_keys - default_keys)
            if missing:
                problems.append(f"Missing translations in {app}/{locale} ({ns}):\n" + "\n".join(f"  - {k}" for k in missing))
            if extra:
                problems.append(f"Extra/verwaiste Keys in {app}/{locale} ({ns}) ohne Entsprechung in {default_locale}:\n" + "\n".join(f"  - {k}" for k in extra))

        # Leere Leaf-Werte (in jeder aktiven Locale, inkl. Default) sind de-facto fehlende
        # Uebersetzungen - ICU-Plural-/Variablen-Strings sind nie leer, ein leerer String ist
        # also immer ein Versehen, kein gueltiger Inhalt.
        for locale in active_locales:
            if locale not in by_locale:
                continue
            empty = sorted(k for k, v in by_locale[locale].items() if isinstance(v, str) and v.strip() == "")
            if empty:
                problems.append(f"Leere Uebersetzung in {app}/{locale} ({ns}):\n" + "\n".join(f"  - {k}" for k in empty))

    return problems


def check_backend_catalogs(locales: list[str]) -> list[str]:
    """Jeder technische Schluessel aus dem Backend braucht in jeder Locale einen Text (F-325)."""
    problems: list[str] = []
    messages_dir = ROOT / "frontend" / "messages"
    for locale in locales:
        locale_dir = messages_dir / locale
        if not locale_dir.is_dir():
            continue  # bereits oben gemeldet
        loaded: dict[str, Any] = {}
        for label, (namespace, path), expected in backend_catalog_expectations():
            if namespace not in loaded:
                try:
                    loaded[namespace] = load_namespace(locale_dir, namespace)
                except (CatalogError, json.JSONDecodeError):
                    loaded[namespace] = {}  # Fehler meldet check_app
            node: Any = loaded[namespace]
            for part in path.split("."):
                node = node.get(part, {}) if isinstance(node, dict) else {}
            present = set(node) if isinstance(node, dict) else set()
            missing = sorted(expected - present)
            if missing:
                problems.append(
                    f"Backend-Katalog ohne Uebersetzung in frontend/{locale} ({namespace}.{path}) - {label}:\n"
                    + "\n".join(f"  - {k}" for k in missing)
                )
    return problems


def main() -> int:
    default_locale, locales = load_registered_locales()
    all_problems: list[str] = []
    all_problems.extend(check_backend_catalogs(locales))
    for app in APP_ROOTS:
        all_problems.extend(check_app(app, default_locale, locales))
    # Der Katalog-Lader existiert je App (eigene Docker-Build-Kontexte) und muss gleich bleiben
    loaders = [ROOT / app / "i18n/load-messages.ts" for app in APP_ROOTS]
    if len({p.read_text(encoding="utf-8") for p in loaders if p.exists()}) > 1:
        all_problems.append("i18n/load-messages.ts weicht zwischen " + " und ".join(rel(p) for p in loaders) + " ab (identisch halten)")

    if all_problems:
        print(f"i18n-Completeness-Check: {len(all_problems)} Problem(e) gefunden\n", file=sys.stderr)
        for problem in all_problems:
            print(problem, file=sys.stderr)
            print(file=sys.stderr)
        return 1

    print(f"i18n-Completeness: ok ({len(locales)} Locales: {', '.join(locales)})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
