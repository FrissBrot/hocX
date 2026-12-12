#!/usr/bin/env python3
"""Hilfe-Landkarte und Doku-Index des KI-Assistenten erzeugen (hocX 1.16, A1).

    python3 scripts/sync-help-map.py          # erzeugen
    python3 scripts/sync-help-map.py --check  # nur prüfen (CI, regen-all.sh)

Quellen:
  - help/map.json: Ziele (Seiten, Einstellungen, Aktionen) mit Recht/Feature, Kurztext und
    Suchbegriffen in allen Sprachen, Titel über vorhandene Übersetzungsschlüssel (wortgleich zur App).
  - docs-site/docs/benutzer/*.md: Benutzerdoku (nur Deutsch, Entscheid 10.12.), in Abschnitte
    zerlegt (Überschrift, Anker, Text). Technik-Seiten gehören nicht in den Index.

Ausgaben (nie von Hand ändern):
  - backend/app/assistant/help_map.generated.json
  - backend/app/assistant/help_docs.generated.json
  - frontend/lib/help/help-map.generated.ts  (Typ HelpId, Ziele für Navigation und Spotlight)

Prüfungen: jedes Recht steht im Katalog, jedes Feature in features.json, jede Doku-Seite und jeder
Anker existiert, jeder Titel-Schlüssel ist in allen Sprachen übersetzt, jede Aktion hat im Frontend
ein Element mit ``data-help-id="<id>"`` (sonst fände der Spotlight nichts).
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import unicodedata
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MAP = ROOT / "help" / "map.json"
DOCS = ROOT / "docs-site" / "docs"
MESSAGES = ROOT / "frontend" / "messages"
OUT_BACKEND_MAP = ROOT / "backend" / "app" / "assistant" / "help_map.generated.json"
OUT_BACKEND_DOCS = ROOT / "backend" / "app" / "assistant" / "help_docs.generated.json"
OUT_FRONTEND = ROOT / "frontend" / "lib" / "help" / "help-map.generated.ts"
FRONTEND_SOURCES = (ROOT / "frontend" / "components", ROOT / "frontend" / "app")

ID_RE = re.compile(r"^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)*$")
KINDS = {"page", "setting", "action"}
# Abschnitte über dieser Länge werden geteilt (Werkzeugergebnis klein halten, Plan 5/6)
SECTION_CHARS = 1200


def locales() -> list[str]:
    data = json.loads((ROOT / "i18n" / "locales.json").read_text(encoding="utf-8"))
    return list(data["locales"])


def load_messages(locale: str) -> dict:
    merged: dict = {}

    def merge(target: dict, source: dict) -> None:
        for key, value in source.items():
            if isinstance(value, dict) and isinstance(target.get(key), dict):
                merge(target[key], value)
            else:
                target[key] = value

    # Namespace = Datei <ns>.json oder Ordner <ns>/<teil>.json (tief zusammengeführt), wie
    # frontend/i18n/load-messages.ts
    base = MESSAGES / locale
    for path in sorted(base.rglob("*.json")):
        namespace = path.relative_to(base).parts[0].removesuffix(".json")
        merge(merged, {namespace: json.loads(path.read_text(encoding="utf-8"))})
    return merged


def lookup(messages: dict, key: str) -> str | None:
    node: object = messages
    for part in key.split("."):
        if not isinstance(node, dict) or part not in node:
            return None
        node = node[part]
    return node if isinstance(node, str) else None


def slugify(text: str) -> str:
    """Wie python-markdown toc (Standard von MkDocs): NFKD, ASCII, klein, Bindestriche."""
    value = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")
    value = re.sub(r"[^\w\s-]", "", value).strip().lower()
    return re.sub(r"[-\s]+", "-", value)


HEADING_RE = re.compile(r"^(#{1,3})\s+(.*?)\s*(\{#([a-z0-9-]+)\})?\s*$")


def clean(text: str) -> str:
    text = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", text)  # Bilder
    text = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", text)  # Links -> Text
    text = re.sub(r"`{3}.*?`{3}", " ", text, flags=re.S)
    text = re.sub(r"^\s*(!!!|\?\?\?)\s*\w+\s*(\"[^\"]*\")?", "", text, flags=re.M)
    text = re.sub(r"[*_`]", "", text)
    text = re.sub(r"^\s*\|?[-:| ]+\|?\s*$", "", text, flags=re.M)  # Tabellentrenner
    text = text.replace("|", " · ")
    text = re.sub(r"\{#[a-z0-9-]+\}", "", text)
    text = re.sub(r"[ \t]+", " ", text)
    return re.sub(r"\n{2,}", "\n", text).strip()


def doc_sections(path: Path) -> tuple[str, list[dict], set[str]]:
    page = f"benutzer/{path.stem}/"
    title = path.stem
    sections: list[dict] = []
    anchors: set[str] = set()
    current = {"heading": None, "anchor": None, "lines": []}

    def flush() -> None:
        body = clean("\n".join(current["lines"]))
        if not body:
            return
        heading = current["heading"] or title
        chunks = [body[i:i + SECTION_CHARS] for i in range(0, len(body), SECTION_CHARS)] or [body]
        for index, chunk in enumerate(chunks):
            sections.append({
                "id": f"{path.stem}#{current['anchor'] or ''}#{len(sections)}",
                "page": page, "anchor": current["anchor"], "page_title": title, "heading": heading,
                "text": chunk, "part": index,
            })

    in_code = False
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip().startswith("```"):
            in_code = not in_code
        match = None if in_code else HEADING_RE.match(line)
        if match:
            level, heading, _, anchor = match.groups()
            heading = re.sub(r"[*_`]", "", heading)
            if level == "#":
                title = heading
                current = {"heading": None, "anchor": None, "lines": current["lines"]}
                continue
            flush()
            anchor = anchor or slugify(heading)
            anchors.add(anchor)
            current = {"heading": heading, "anchor": anchor, "lines": []}
            continue
        current["lines"].append(line)
    flush()
    for section in sections:
        section["page_title"] = title
    return title, sections, anchors


def frontend_help_ids() -> set[str]:
    found: set[str] = set()
    pattern = re.compile(r'data-help-id="([a-z0-9_.]+)"')
    for base in FRONTEND_SOURCES:
        for path in base.rglob("*.tsx"):
            found.update(pattern.findall(path.read_text(encoding="utf-8")))
    return found


def build() -> tuple[dict[Path, str], list[str]]:
    errors: list[str] = []
    langs = locales()
    source = json.loads(MAP.read_text(encoding="utf-8"))
    catalog = {item["key"] for item in json.loads((ROOT / "permissions" / "catalog.json").read_text(encoding="utf-8"))["permissions"]}
    features = {item["code"] for item in json.loads((ROOT / "permissions" / "features.json").read_text(encoding="utf-8"))["features"]}
    messages = {locale: load_messages(locale) for locale in langs}

    docs_sections: list[dict] = []
    docs_anchors: dict[str, set[str]] = {}
    docs_titles: dict[str, str] = {}
    for path in sorted((DOCS / "benutzer").glob("*.md")):
        if path.stem == "index":
            continue
        title, sections, anchors = doc_sections(path)
        docs_sections.extend(sections)
        docs_anchors[f"benutzer/{path.stem}/"] = anchors
        docs_titles[f"benutzer/{path.stem}/"] = title

    help_ids = frontend_help_ids()
    seen: set[str] = set()
    entries: list[dict] = []
    for raw in source["entries"]:
        entry_id = raw.get("id", "")
        where = f"help/map.json {entry_id or '?'}"
        if not ID_RE.match(entry_id) or entry_id in seen:
            errors.append(f"{where}: ungültige oder doppelte id")
            continue
        seen.add(entry_id)
        if raw.get("kind") not in KINDS:
            errors.append(f"{where}: kind muss page|setting|action sein")
        route = raw.get("route", "")
        if not isinstance(route, str) or not route.startswith("/") or "//" in route or ".." in route:
            errors.append(f"{where}: route muss ein relativer App-Pfad sein")
        if raw.get("permission") is not None and raw["permission"] not in catalog:
            errors.append(f"{where}: unbekanntes Recht {raw['permission']}")
        if raw.get("feature") is not None and raw["feature"] not in features:
            errors.append(f"{where}: unbekanntes Feature {raw['feature']}")
        docs = raw.get("docs") or {}
        if docs.get("page") not in docs_anchors:
            errors.append(f"{where}: Doku-Seite {docs.get('page')} fehlt")
        elif docs.get("anchor") and docs["anchor"] not in docs_anchors[docs["page"]]:
            errors.append(f"{where}: Anker {docs['anchor']} fehlt in {docs['page']}")
        if raw.get("kind") == "action" and entry_id not in help_ids:
            errors.append(f'{where}: kein Element mit data-help-id="{entry_id}" im Frontend')
        titles = {}
        for locale in langs:
            title = lookup(messages[locale], raw.get("title_key", ""))
            if not title:
                errors.append(f"{where}: Titel {raw.get('title_key')} fehlt in {locale}")
            titles[locale] = (title or "").lstrip("+ ").strip()
            for field in ("hint", "keywords"):
                if not str((raw.get(field) or {}).get(locale, "")).strip():
                    errors.append(f"{where}: {field} fehlt in {locale}")
        permission_label = {}
        if raw.get("permission"):
            for locale in langs:
                label = lookup(messages[locale], f"roles.permissions.{raw['permission']}.label")
                if not label:
                    errors.append(f"{where}: Rechte-Name {raw['permission']} fehlt in {locale}")
                permission_label[locale] = label or ""
        entries.append({
            "id": entry_id, "kind": raw.get("kind"), "route": route, "permission": raw.get("permission"),
            "feature": raw.get("feature"), "permission_label": permission_label, "title": titles, "hint": raw.get("hint", {}), "keywords": raw.get("keywords", {}),
            "docs": {"page": docs.get("page"), "anchor": docs.get("anchor"), "title": docs_titles.get(docs.get("page"), "")},
        })

    def dumps(data: object) -> str:
        return json.dumps(data, ensure_ascii=False, indent=1, sort_keys=False) + "\n"

    outputs = {
        OUT_BACKEND_MAP: dumps({"_generated": "scripts/sync-help-map.py aus help/map.json - nicht von Hand ändern", "entries": entries}),
        OUT_BACKEND_DOCS: dumps({"_generated": "scripts/sync-help-map.py aus docs-site/docs/benutzer - nicht von Hand ändern",
                                 "sections": docs_sections}),
    }
    ts_entries = ",\n".join(
        f'  "{entry["id"]}": {{ kind: "{entry["kind"]}", route: {json.dumps(entry["route"])} }}' for entry in entries
    )
    outputs[OUT_FRONTEND] = (
        "// Generiert von scripts/sync-help-map.py aus help/map.json - nicht von Hand ändern.\n"
        "// Ziele des KI-Assistenten (Navigation «Hierhin», Spotlight über data-help-id).\n\n"
        f"export const HELP_TARGETS = {{\n{ts_entries},\n}} as const;\n\n"
        "export type HelpId = keyof typeof HELP_TARGETS;\n\n"
        "export function isHelpId(value: unknown): value is HelpId {\n"
        "  return typeof value === \"string\" && Object.prototype.hasOwnProperty.call(HELP_TARGETS, value);\n"
        "}\n"
    )
    return outputs, errors


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    outputs, errors = build()
    for error in errors:
        print(f"FEHLER {error}", file=sys.stderr)
    if errors:
        return 1
    stale = [path for path, content in outputs.items() if not path.exists() or path.read_text(encoding="utf-8") != content]
    if args.check:
        for path in stale:
            print(f"veraltet: {path.relative_to(ROOT)} (python3 scripts/sync-help-map.py)", file=sys.stderr)
        return 1 if stale else 0
    for path in stale:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(outputs[path], encoding="utf-8")
    print(f"Hilfe-Landkarte: {len(outputs)} Dateien, {len(stale)} geändert")
    return 0


if __name__ == "__main__":
    sys.exit(main())
