"""Skript der Notfallmappe aus der Vorlage ``notfallmappe.sh`` und der Erwartungsliste dieser Installation.

Die Vorlage ist fester Code (im Repo, shellcheck-geprüft); eingesetzt wird nur ein Datenblock in einem
Heredoc mit festem Ende-Marker und ohne Expansion (``<< 'HOCX_MANIFEST_END'``). Jedes Feld wird hier
geprüft: keine Steuerzeichen (Tabulator, Zeilenumbruch), begrenzte Länge, Hostnamen/IDs nach Muster -
so kann kein Wert aus Datenbank oder Umgebung zu Shell-Code werden oder den Datenblock beenden.

Nur Standardbibliothek: ``scripts/tests/test_recovery_kit.sh`` erzeugt das Skript direkt
(``python3 backend/app/services/recovery_kit/script.py <params.json>``).
"""
from __future__ import annotations

import hashlib
import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

if __package__ in (None, ""):  # direkt als Datei gestartet (Skript-Tests)
    sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from app.core.recovery_kit_generated import ENV_KEYS, RETIRED_ENV_KEYS, SECRET_FILES  # noqa: E402
from app.services.recovery_kit.catalog import EXTRA_FILES, FILE_PURPOSES, REQUIRED_RULE, info_for  # noqa: E402

TEMPLATE = Path(__file__).with_name("notfallmappe.sh")
PLACEHOLDER = "# @@HOCX_MANIFEST@@\n"
END_MARKER = "HOCX_MANIFEST_END"
MAX_FIELD = 400

_CONTROL = re.compile(r"[\x00-\x1f\x7f]")
_HOST = re.compile(r"^(?=.{1,253}$)[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)+$")
_HEX64 = re.compile(r"^[0-9a-f]{64}$")
_CODE = re.compile(r"^[a-z][a-z0-9_]{0,40}$")
_VERSION = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}$")
_PROJECT = re.compile(r"^[a-z0-9][a-z0-9_-]{0,62}$")
_REPO_URL = re.compile(r"^ssh://[A-Za-z0-9._-]+@[A-Za-z0-9.-]+(:[0-9]{1,5})?/[A-Za-z0-9._/~-]*$")


class ManifestError(ValueError):
    """Ein Wert passt nicht in den Datenblock (wird nie eingesetzt)."""


def _field(value: object) -> str:
    text = str(value) if value is not None else ""
    if _CONTROL.search(text):
        raise ManifestError("Steuerzeichen im Datenblock")
    if len(text) > MAX_FIELD:
        raise ManifestError("Feld zu lang")
    # Tabulator trennt die Felder und gilt in bash-read als Leerraum: leere Felder würden verrutschen.
    return text if text.strip() else "-"


def _line(*fields: object) -> str:
    line = "\t".join(_field(item) for item in fields)
    if line.startswith(END_MARKER):
        raise ManifestError("Ende-Marker im Datenblock")
    return line


def expected_env_keys() -> tuple[str, ...]:
    return ENV_KEYS


def key_list_fingerprint() -> str:
    """Fingerabdruck der Erwartungsliste (Schlüssel- und Dateinamen, keine Werte): ändert er sich seit der
    letzten bestätigten Mappe, ist sie veraltet (neuer Schlüssel nach Update/Rotation)."""
    names = sorted(ENV_KEYS) + sorted(f"file:{name}" for name, _kind, _key in SECRET_FILES)
    return hashlib.sha256("\n".join(names).encode()).hexdigest()


def key_names() -> list[str]:
    return sorted(ENV_KEYS) + sorted(f"file:{name}" for name, _kind, _key in SECRET_FILES)


@dataclass
class ScriptParams:
    environment: str  # prod | test (Host-Marker)
    version: str
    compose_project: str
    generated_at: str
    features: list[tuple[str, str]] = field(default_factory=list)
    tenant_domains: list[str] = field(default_factory=list)
    repository_url: str = ""
    repository_id: str = ""
    # weitere Ziele (1.14): (Nummer, Repository-URL, Repository-ID), wie sie der backup-worker zuletzt sah
    targets: list[tuple[int, str, str]] = field(default_factory=list)


def manifest_lines(params: ScriptParams) -> list[str]:
    if params.environment not in ("prod", "test"):
        raise ManifestError("Umgebung muss prod oder test sein")
    version = params.version if _VERSION.match(params.version or "") else ""
    project = params.compose_project if _PROJECT.match(params.compose_project or "") else ""
    lines = [
        _line("meta", "schema_version", 1),
        _line("meta", "environment", params.environment),
        _line("meta", "version", version),
        _line("meta", "compose_project", project),
        _line("meta", "generated_at", params.generated_at),
        _line("meta", "key_fingerprint", key_list_fingerprint()),
    ]
    for key in ENV_KEYS:
        info = info_for(key)
        if not REQUIRED_RULE.match(info.required):
            raise ManifestError(f"ungültige Pflicht-Regel bei {key}")
        lines.append(_line("env", key, info.group, 1 if info.secret else 0, info.required, info.purpose, info.loss))
    for key in RETIRED_ENV_KEYS:
        lines.append(_line("retired", key))
    for name, kind, key in SECRET_FILES:
        purpose = FILE_PURPOSES.get(name) or (f"aus {key} (deploy.sh schreibt sie bei jedem Deploy)" if kind == "env" else f"Kopie der Datei aus {key}")
        lines.append(_line("file", name, kind, key, purpose))
    for path, purpose in EXTRA_FILES.items():
        lines.append(_line("extra", path, purpose))
    for code, state in params.features:
        if not _CODE.match(code) or state not in ("on", "off"):
            raise ManifestError("ungültige Funktion")
        lines.append(_line("feature", code, state))
    for domain in params.tenant_domains:
        normalized = (domain or "").strip().lower().rstrip(".")
        if _HOST.match(normalized):
            lines.append(_line("domain", normalized))
    if params.repository_url and _REPO_URL.match(params.repository_url):
        lines.append(_line("backup", "repository", params.repository_url))
    repo_id = (params.repository_id or "").lower()
    if _HEX64.match(repo_id):
        lines.append(_line("backup", "repository_id", repo_id))
    for number, url, target_repo_id in params.targets:
        if not isinstance(number, int) or not 2 <= number <= 9:
            raise ManifestError("ungültiges Backup-Ziel")
        if url and _REPO_URL.match(url):
            lines.append(_line("backup", f"target{number}_repository", url))
        if _HEX64.match((target_repo_id or "").lower()):
            lines.append(_line("backup", f"target{number}_repository_id", target_repo_id.lower()))
    return lines


def render_script(params: ScriptParams) -> str:
    template = TEMPLATE.read_text(encoding="utf-8")
    if template.count(PLACEHOLDER) != 1:
        raise RuntimeError("Vorlage der Notfallmappe ohne Platzhalter")
    block = "".join(f"{line}\n" for line in manifest_lines(params))
    return template.replace(PLACEHOLDER, block)


def main(argv: list[str]) -> int:
    data = json.loads(Path(argv[1]).read_text(encoding="utf-8"))
    data["features"] = [tuple(item) for item in data.get("features", [])]
    data["targets"] = [tuple(item) for item in data.get("targets", [])]
    sys.stdout.write(render_script(ScriptParams(**data)))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
