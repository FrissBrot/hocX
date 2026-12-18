"""Mitglieder-Abgleich hitobito → hocX (Plan 2026-11-29, Abschnitte 3, 4, 6 und 13.7).

Richtung: nur hitobito → hocX, nur lesend. Felder (Entscheid E3a): Vorname, Nachname, E-Mail,
Ein- und Austritt. Anzeigename immer «Vorname Nachname» (E5b). Gruppen nur als Filter (E6).

Datenhoheit (1.12, Nutzer-Entscheid 03.12.2026, ``ownership.py``): bei verknüpften Personen
gehören die übernommenen Felder hitobito. In hocX sind sie gesperrt, der Abgleich übernimmt den
hitobito-Wert immer (keine Feldkonflikte, keine Übersteuerung ``overrides`` mehr - Altbestand löst
der nächste Abgleich auf, im Audit nur als Zähler ``ownership_resolved``).

- Leere Werte aus hitobito überschreiben nie einen Wert in hocX (der Wert bleibt, gesperrt).
- E-Mail einer Person ohne Login: direkt übernehmen. Mit Login (Nutzer-Entscheid 03.12.2026, ersetzt
  die frühere Regel nach Rechten): eine abweichende hitobito-Adresse ändert die Login-Adresse NIE
  automatisch und löst keinen Bestätigungslink aus. Sie ist nur ein Vorschlag
  (``applied_values.email_suggested``, Hinweis ``email_login`` in den Entscheidungen), sichtbar für die
  Person unter «Mein Konto» und für die Verwaltung auf der Personenseite. «Übernehmen»
  (``accept_email_suggestion``: die Person selbst oder die Verwaltung mit ``access.manage``,
  Schutzregel 1 und frischer Anmeldung) startet den Bestätigungsweg (``notifications/account.py``:
  Link an die neue Adresse, Hinweis an die bisherige; bis zur Bestätigung gilt die alte, offene
  Anfrage in ``email_requested``). «Ignorieren» blendet nur den Hinweis für genau diese Adresse aus
  (``email_ignored``); sie bleibt über eine dezente Aktion übernehmbar, eine andere Adresse aus
  hitobito erscheint wieder als Hinweis. Kehrt
  hitobito zur Login-Adresse zurück, verfallen Vorschlag und offene Anfrage. Ob eine Adresse auf hocX
  frei ist, erfährt niemand vor der Bestätigung (kein Orakel).
- Eintritt: beim ersten Abgleich füllen, danach nur nach vorne (früher) korrigieren - Jubla-Leute
  wechseln jedes Schuljahr die Rolle (Plan 13.7 a). Neu nur bei einem echten Wiedereintritt.
- Austritt (Entscheid E4a): keine gezählte Rolle mehr → ``left_at``, automatisch; bei Personen
  mit Verwaltungsrecht (``access.manage``, Schutz letzter Administrator) erst nach Bestätigung
  (Konflikt ``exit``). Seit 1.12 gilt der Austritt auch bei Personen mit Login automatisch.
  Datum: ``end_on`` der Rollen über die gezielte Nachfrage ``filter[active][eq]=<zuletzt
  gesehen>``, sonst nach zwei vollständigen Läufen ohne die Person der letzte Tag, an dem sie noch
  da war. Nie löschen, ``is_active`` bleibt.
- Wiedereintritt innert 30 Tagen nach dem Austritt gilt als Rollenwechsel: Austritt zurück,
  Eintritt bleibt. Bei Personen mit Login oder Verwaltungsrecht erst nach Bestätigung (``return``,
  ein Wiedereintritt schaltet den Login wieder frei).
- Neue hitobito-Personen: sichere Zuordnung (gleiche E-Mail und gleicher Vor- und Nachname, genau
  ein Treffer) verknüpft, ohne jeden Treffer wird die Person angelegt (ohne Login,
  Standardrolle), sonst wartet sie als ``pending`` auf eine Entscheidung (``match``). Geschwister
  teilen oft die Eltern-E-Mail: gleiche E-Mail allein ist nie sicher (Plan 13.7 b).
- In hocX gelöscht → Link ``ignored`` (Trigger der Migration 0520), die Person wird nicht neu
  angelegt. Ebenso «Verknüpfung aufheben» (``unlink_person``, 1.12): Link ``ignored`` mit Verweis
  auf das bisherige Mitglied (``unlinked_user_id``), das Mitglied bleibt mit seinen Werten und ist
  wieder frei bearbeitbar; «wieder verknüpfen» (``relink``) sperrt die Felder erneut.

Personenänderungen laufen über ``ParticipantService.update_participant`` (Seiteneffekte: Links
widerrufen, Sitzungen beenden, letzter Administrator, Zugriffe) mit einem Savepoint je Person.
Audit nur mit Zählern, nie mit Namen. Der Token steht nie in Antworten, Logs oder Audit.
"""

from __future__ import annotations

import hashlib
import unicodedata
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any

from fastapi import HTTPException
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.core.locale_config_generated import DEFAULT_LOCALE
from app.core.permissions import P
from app.models.connection_entities import IntegrationConflict, IntegrationConnection, IntegrationPersonLink, IntegrationSource
from app.models.entities import AppUser
from app.schemas.participant import ParticipantUpdate
from app.services.audit_service import AuditService
from app.services.cloud_import.http import ProviderError
from app.services.connections import providers, secrets
from app.services.connections import sync as base_sync
from app.services.connections.hitobito import api, instances, ownership, roles_to_function
from app.services.connections.providers.base import InvalidSourceData

PROVIDER_KEY = "hitobito"
SOURCE_MODE = "people"
DEFAULT_INTERVAL_MINUTES = 24 * 60
MIN_INTERVAL_MINUTES = 6 * 60
MAX_INTERVAL_MINUTES = 24 * 60
MAX_CONNECTIONS_PER_TENANT = 3
MISSING_RUNS_BEFORE_EXIT = 2
RETURN_GRACE_DAYS = 30
# Nachfragen je Abgleich (je Sichttag zwei: letzter Sichttag und Vortag, siehe _exit_dates)
MAX_EXIT_LOOKUPS = 40
# Obergrenze aller Nachfragen je Abgleich (Security-Review 1.12.2); der Rest fällt auf MISSING_RUNS zurück
MAX_EXIT_REQUESTS = 40
DUE_BATCH = 10
# Job: Mandant im Assistenten-Modus ohne angenommenen AVV - später erneut prüfen (process_due)
DPA_RETRY = timedelta(hours=1)
FIELDS = ("first_name", "last_name", "display_name", "email", "joined_at", "left_at")
DATE_FIELDS = frozenset({"joined_at", "left_at"})
_MISSING = object()


def _now() -> datetime:
    return datetime.now(UTC)


@contextmanager
def savepoint(db: Session) -> Iterator[None]:
    """Savepoint wie ``role_service.admin_guard`` (ausdrücklich freigeben bzw. zurückrollen statt
    ``with db.begin_nested()``): verschachtelt sich sauber mit dem Savepoint von admin_guard."""
    point = db.begin_nested()
    try:
        yield
    except BaseException:
        point.rollback()
        raise
    point.commit()


# --- Einstellung ----------------------------------------------------------------------------------


@dataclass
class Selection:
    layer_group_id: str
    group_ids: list[str]
    role_types: list[str]

    def as_config(self, *, layer_name: str, profile: str, role_types_hash: str) -> dict:
        return {
            "layer_group_id": self.layer_group_id, "layer_name": layer_name[:200], "group_ids": self.group_ids,
            "role_types": self.role_types, "profile": profile, "profile_version": instances.profile_for("").version,
            "role_types_hash": role_types_hash,
        }

    @classmethod
    def parse(cls, config: dict | None) -> Selection:
        config = config or {}
        layer = str(config.get("layer_group_id") or "")
        group_ids = [str(item) for item in config.get("group_ids") or [] if api.ID_RE.match(str(item))]
        role_types = [str(item) for item in config.get("role_types") or [] if api.TYPE_RE.match(str(item))]
        if not api.ID_RE.match(layer) or not group_ids or not role_types:
            raise InvalidSourceData("invalid_config")
        return cls(layer, sorted(set(group_ids))[:200], sorted(set(role_types))[:200])

    def counted(self, host: str) -> Selection:
        """Nur Rollentypen, die als aktive Mitgliedschaft zählen dürfen (Fix 1.12.2): eine
        gespeicherte Auswahl mit Austritt-/Ehemaligen-Rollen (Jubla legt beim Löschen der letzten
        Rolle ``…::Alumnus`` in derselben Gruppe an, hitobito_jubla ``alumnus_manager.rb``) hielte
        Ausgetretene sonst für immer im Abruf. Die Auswahl wird beim Speichern geprüft, hier noch
        einmal unabhängig von Metadaten (Typname/Gruppentyp genügen)."""
        profile = instances.profile_for(host)
        types = [
            kind for kind in self.role_types
            if instances.classify(profile, instances.RoleType(kind, "", None, instances.group_type_of(kind))) not in instances.NEVER_CATEGORIES
        ]
        if not types:
            raise InvalidSourceData("invalid_config")
        return Selection(self.layer_group_id, self.group_ids, types)


def role_types_hash(types: dict) -> str:
    return hashlib.sha256("\n".join(sorted(types)).encode("utf-8")).hexdigest()[:32]


@dataclass
class Options:
    layers: list[api.Layer]
    layer: api.Layer | None
    groups: list[dict]
    role_types: list[dict]
    profile: str
    instance: str
    warnings: list[str]


def _group_kind(profile: instances.Profile, group: api.Group, layer_id: str) -> str:
    if group.id == layer_id:
        return "layer"
    if profile.alumni_group_suffixes and instances._suffix(group.type, profile.alumni_group_suffixes):
        return "alumni"
    if group.type in profile.simple_group_types:
        return "simple"
    return "child"


def _role_type_rows(profile: instances.Profile, types: dict[str, instances.RoleType], group_types: set[str]) -> list[dict]:
    rows = []
    for role in types.values():
        if role.group_type not in group_types:
            continue
        category = instances.classify(profile, role)
        rows.append({
            "type": role.type, "label": role.label, "group_type": role.group_type, "category": category,
            "selectable": instances.selectable(profile, category, role), "default_on": instances.default_on(profile, category)
            and instances.selectable(profile, category, role),
        })
    order = {name: index for index, name in enumerate(instances.CATEGORIES)}
    return sorted(rows, key=lambda row: (order.get(row["category"], 99), row["label"].lower(), row["type"]))


def options(host: str, token: str, layer_group_id: str | None = None) -> Options:
    """Ebenen des Tokens, Gruppen der gewählten Ebene und Rollentypen mit Kategorie (für den
    Schritt «Gruppen und Rollen»). Holt keine Personendaten."""
    _ensure_enabled(host)
    client = api.client_for(host)
    profile = instances.profile_for(host)
    try:
        types = api.role_types(client, host)
    except ProviderError as exc:
        if exc.code == "not_found":
            # /api/role_types gibt es erst ab hitobito 2.11 (CHANGELOG «Die JSON:API stellt die
            # verfügbaren Rollen- und Gruppentypen der Instanz zur Verfügung»)
            raise InvalidSourceData("instance_outdated") from None
        raise
    found = api.layers(client, host, token)
    if not found:
        # Rollen-Index leer: Schlüssel ohne «Personen»/«Gruppen» (ältere hitobito liefern dann eine
        # leere Liste statt 403) oder auf einer Ebene ohne Rollen angelegt
        raise InvalidSourceData("no_layers")
    warnings: list[str] = []
    candidates = [layer for layer in found if not profile.layer_types or layer.type in profile.layer_types] or found
    if profile.layer_types and len([layer for layer in found if layer.type in profile.layer_types]) > 1:
        warnings.append("several_layers")
    if profile.known and found and not any(layer.type in profile.layer_types for layer in found):
        warnings.append("not_club_layer")
    if sum(layer.role_count for layer in found) > api.MANY_ROLES:
        warnings.append("many_roles")
    layer = next((item for item in candidates if item.id == layer_group_id), None) if layer_group_id else None
    if layer is None and len(candidates) == 1:
        layer = candidates[0]
    groups: list[dict] = []
    rows: list[dict] = []
    if layer is not None:
        found_groups = api.groups(client, host, token, layer.id)
        for group in found_groups:
            kind = _group_kind(profile, group, layer.id)
            groups.append({
                "id": group.id, "name": group.name, "type": group.type, "parent_id": group.parent_id, "kind": kind,
                "selectable": kind != "alumni", "default_on": kind in ("layer", "child"),
            })
        rows = _role_type_rows(profile, types, {group.type for group in found_groups})
    return Options(
        layers=candidates, layer=layer, groups=groups, role_types=rows, profile=profile.key, instance=instances.instance_key(host),
        warnings=warnings,
    )


def validate_selection(host: str, token: str, selection: Selection) -> tuple[Options, Selection]:
    """Prüft die Auswahl gegen hitobito: nur Gruppen der Ebene (nie Ehemalige), nur wählbare Rollentypen."""
    found = options(host, token, selection.layer_group_id)
    if found.layer is None:
        raise InvalidSourceData("invalid_layer")
    groups = {group["id"] for group in found.groups if group["selectable"]}
    types = {row["type"] for row in found.role_types if row["selectable"]}
    if not set(selection.group_ids) <= groups:
        raise InvalidSourceData("invalid_groups")
    if not set(selection.role_types) <= types:
        raise InvalidSourceData("invalid_role_types")
    return found, selection


def _ensure_enabled(host: str) -> None:
    if not providers.is_enabled(PROVIDER_KEY):
        raise base_sync.SyncFailure("provider_disabled", 409)
    if not instances.is_allowed(host):
        raise base_sync.SyncFailure("instance_not_allowed", 400)


# --- Zuordnung ------------------------------------------------------------------------------------


def fold(value: str | None) -> str:
    """Vergleichsform: ohne Akzente, ohne Gross-/Kleinschreibung, Leerraum zusammengefasst."""
    text = unicodedata.normalize("NFKD", value or "")
    text = "".join(char for char in text if not unicodedata.combining(char))
    return " ".join(text.casefold().split())


@dataclass
class Candidate:
    id: int
    public_id: uuid.UUID
    display_name: str
    first: str
    last: str
    full: str
    email: str | None
    login: bool
    has_left: bool


def _candidates(db: Session, tenant_id: int) -> list[Candidate]:
    """hocX-Personen, die noch keiner hitobito-Person zugeordnet sind (in keiner Verbindung)."""
    taken = select(IntegrationPersonLink.app_user_id).where(
        IntegrationPersonLink.tenant_id == tenant_id, IntegrationPersonLink.app_user_id.is_not(None),
    )
    people = db.scalars(select(AppUser).where(AppUser.tenant_id == tenant_id, AppUser.id.not_in(taken)).order_by(AppUser.id))
    return [
        Candidate(
            id=person.id, public_id=person.public_id, display_name=person.display_name, first=fold(person.first_name),
            last=fold(person.last_name), full=fold(person.display_name), email=(person.email or "").strip().lower() or None,
            login=person.login_enabled, has_left=person.has_left,
        )
        for person in people
    ]


@dataclass
class Match:
    level: str  # sure | suggestion | ambiguous | new
    candidates: list[Candidate]
    shared_email: bool = False


def match_people(records: list[api.PersonRecord], candidates: list[Candidate]) -> dict[str, Match]:
    """Zuordnung je hitobito-Person. «Sicher» nur mit gleicher E-Mail **und** gleichem Vor- und
    Nachnamen und genau einem Treffer; dieselbe hocX-Person ist nie für zwei sicher."""
    email_counts: dict[str, int] = {}
    for record in records:
        if record.email:
            email_counts[record.email] = email_counts.get(record.email, 0) + 1
    result: dict[str, Match] = {}
    sure_owner: dict[int, list[str]] = {}
    for record in records:
        first, last = fold(record.first_name), fold(record.last_name)
        full = fold(" ".join(part for part in (record.first_name, record.last_name) if part))
        named = bool(first and last)
        sure = [c for c in candidates if record.email and c.email == record.email and named and c.first == first and c.last == last]
        by_name = [c for c in candidates if named and ((c.first == first and c.last == last) or c.full == full)]
        by_email = [c for c in candidates if record.email and c.email == record.email]
        combined: list[Candidate] = []
        for candidate in [*sure, *by_name, *by_email]:
            if candidate not in combined:
                combined.append(candidate)
        shared = bool(record.email and email_counts.get(record.email, 0) > 1)
        if len(sure) == 1:
            result[record.external_id] = Match("sure", sure, shared)
            sure_owner.setdefault(sure[0].id, []).append(record.external_id)
        elif not combined:
            result[record.external_id] = Match("new", [], shared)
        else:
            result[record.external_id] = Match("suggestion" if len(combined) == 1 else "ambiguous", combined[:5], shared)
    for owners in sure_owner.values():
        if len(owners) > 1:
            for external_id in owners:
                result[external_id].level = "ambiguous"
    return result


# --- Wunschwerte aus hitobito ---------------------------------------------------------------------


@dataclass
class Desired:
    first_name: str | None
    last_name: str | None
    display_name: str | None
    email: str | None
    joined_at: date | None
    left_at: date | None
    roles: list[dict]
    # Person fehlt im Abruf: nur der Austritt wird bewertet, alle übrigen Felder bleiben unberührt
    absent: bool = False


def desired_for(record: api.PersonRecord, roles: list[api.Membership]) -> Desired:
    display = " ".join(part for part in (record.first_name, record.last_name) if part)[:200] or None
    starts = [role.start_on for role in roles if role.start_on is not None]
    ends = [role.end_on for role in roles]
    # Haben alle gezählten Rollen ein Enddatum, ist der Austritt schon bekannt (auch künftig)
    left = max(ends) if roles and all(end is not None for end in ends) else None  # type: ignore[type-var]
    return Desired(
        first_name=record.first_name, last_name=record.last_name, display_name=display, email=record.email,
        joined_at=min(starts) if starts else None, left_at=left,
        roles=[
            {"group_id": role.group_id, "type": role.type, "start_on": role.start_on.isoformat() if role.start_on else None,
             "end_on": role.end_on.isoformat() if role.end_on else None}
            for role in roles[:30]
        ],
    )


def _iso(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, date):
        return value.isoformat()
    return str(value)


def _as_date(value: Any) -> date | None:
    if value is None or isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value))
    except ValueError:
        return None


# --- Ergebnis -------------------------------------------------------------------------------------


@dataclass
class PeopleResult:
    created: int = 0
    linked: int = 0
    updated: int = 0
    exited: int = 0
    returned: int = 0
    unchanged: int = 0
    pending: int = 0
    conflicts: int = 0
    errors: int = 0
    ignored: int = 0
    # 1.12: Login-Adressen aus hitobito, für die ein Bestätigungslink angefordert wurde
    email_requests: int = 0
    # 1.12: aufgelöste Übersteuerungen/Feldkonflikte aus der Zeit vor der Datenhoheit
    ownership_resolved: int = 0
    # P6 (1.18): Personen, bei denen Kontaktfelder aus hitobito übernommen wurden
    contact_updated: int = 0
    # P6 (1.18): Rollen → Funktion (Einträge der Funktions-Liste und zurückgehaltene Kreis-Abgleiche)
    role_entries: int = 0
    circle_held: int = 0

    def history_counts(self) -> dict[str, int]:
        """Zähler für den Verlauf (integration_sync_run): neu, geändert, ausgetreten, unverändert,
        offen (Konflikte und wartende Zuordnungen)."""
        return {
            "created": self.created, "updated": self.updated + self.linked + self.returned, "deleted": self.exited,
            "unchanged": self.unchanged, "kept": self.conflicts + self.pending,
        }

    def as_dict(self) -> dict[str, int]:
        return dict(self.__dict__)


# --- Konflikte -----------------------------------------------------------------------------------


def _set_conflict(
    db: Session, link: IntegrationPersonLink, field_name: str, kind: str, hocx_value: Any, external_value: Any,
    *, candidate_user_id: int | None = None,
) -> None:
    conflict = db.scalar(select(IntegrationConflict).where(
        IntegrationConflict.tenant_id == link.tenant_id, IntegrationConflict.link_id == link.id, IntegrationConflict.field == field_name,
    ))
    hocx_text, external_text = (_iso(hocx_value) or None), (_iso(external_value) or None)
    if conflict is None:
        db.add(IntegrationConflict(
            tenant_id=link.tenant_id, connection_id=link.connection_id, link_id=link.id, field=field_name, kind=kind,
            hocx_value=hocx_text[:400] if hocx_text else None, external_value=external_text[:400] if external_text else None,
            candidate_user_id=candidate_user_id,
        ))
        return
    conflict.kind = kind
    conflict.hocx_value = hocx_text[:400] if hocx_text else None
    conflict.external_value = external_text[:400] if external_text else None
    conflict.candidate_user_id = candidate_user_id
    conflict.updated_at = _now()


def _clear_conflict(db: Session, link: IntegrationPersonLink, field_name: str) -> None:
    db.execute(delete(IntegrationConflict).where(
        IntegrationConflict.tenant_id == link.tenant_id, IntegrationConflict.link_id == link.id, IntegrationConflict.field == field_name,
    ))


def needs_confirmation(db: Session, person: AppUser) -> bool:
    """Austritt/Wiedereintritt (und eine Login-Adresse aus hitobito) nur nach Bestätigung durch die
    Verwaltung: Personen mit Verwaltungsrecht (``access.manage``, Schutz letzter Administrator)."""
    from app.core.security import load_role_permissions

    return P.ACCESS_MANAGE in load_role_permissions(db, person.id)[0]


def _update_person(db: Session, person: AppUser, values: dict) -> None:
    from app.services.participant_service import ParticipantService

    ParticipantService().update_participant(
        db, person.id, ParticipantUpdate(**values), tenant_id=person.tenant_id, actor=None, commit=False, source="hitobito",
    )


# --- Abgleich einer verknüpften Person -----------------------------------------------------------


def _apply_linked(
    db: Session, link: IntegrationPersonLink, person: AppUser, desired: Desired, result: PeopleResult, *, today: date,
) -> None:
    """Felder nach der Datenhoheit (siehe Modul) - Änderungen in einem Savepoint; scheitert die
    Änderung (z. B. Benutzerlimit), bleibt die Person unverändert und es zählt als Fehler."""
    applied = dict(link.applied_values or {})
    _resolve_legacy(db, link, result)
    values: dict[str, Any] = {}
    current = {
        "first_name": person.first_name, "last_name": person.last_name, "display_name": person.display_name,
        "email": (person.email or "").strip().lower() or None, "joined_at": person.joined_at, "left_at": person.left_at,
    }
    wanted = {
        "first_name": desired.first_name, "last_name": desired.last_name, "display_name": desired.display_name,
        "email": desired.email, "joined_at": desired.joined_at, "left_at": desired.left_at,
    }
    exit_changed = False
    email_request: str | None = None
    for name in (("left_at",) if desired.absent else FIELDS):
        new, cur = wanted[name], current[name]
        if name == "left_at":
            exit_changed = _apply_exit(db, link, person, new, cur, values, desired, today=today) or exit_changed
            applied[name] = _iso(new)
            continue
        if name == "joined_at":
            # Plan 13.7 a: nur nach vorne (früher) korrigieren - Rollenwechsel verschieben den Beginn
            if new is not None and (cur is None or new < cur) and "joined_at" not in values:
                values["joined_at"] = new
            applied[name] = _iso(new)
            continue
        if name == "email" and person.login_enabled:
            email_request = _login_email(db, link, person, new, cur, applied)
            continue
        if new is None:
            continue  # leerer Wert aus hitobito: hocX-Wert bleibt (gesperrt)
        applied[name] = new
        if new != cur:
            values[name] = new
    if values:
        try:
            with savepoint(db):
                _update_person(db, person, values)
        except (ValueError, HTTPException):
            result.errors += 1
            return
        if "left_at" in values:
            if values["left_at"] is None:
                result.returned += 1
            else:
                result.exited += 1
        if set(values) - {"left_at"}:
            result.updated += 1
    elif not exit_changed and email_request is None:
        result.unchanged += 1
    if email_request is not None:
        # Neuer Vorschlag für die Login-Adresse (nie automatisch übernommen, kein Link)
        result.email_requests += 1
    link.applied_values = applied
    link.roles_json = desired.roles
    link.updated_at = _now()


def _resolve_legacy(db: Session, link: IntegrationPersonLink, result: PeopleResult) -> None:
    """Altbestand vor 1.12: Übersteuerungen («hocX behalten») und Feldkonflikte entfallen, der
    hitobito-Wert gilt ab diesem Abgleich (Audit nur als Zähler)."""
    if link.overrides:
        result.ownership_resolved += len(link.overrides)
        link.overrides = []
    removed = db.execute(delete(IntegrationConflict).where(
        IntegrationConflict.tenant_id == link.tenant_id, IntegrationConflict.link_id == link.id, IntegrationConflict.kind == "field",
    ))
    result.ownership_resolved += int(removed.rowcount or 0)


def _login_email(
    db: Session, link: IntegrationPersonLink, person: AppUser, new: str | None, cur: str | None, applied: dict,
) -> str | None:
    """Login-Adresse aus hitobito nur als Vorschlag (siehe Modul). Rückgabe: Adresse, die in diesem
    Lauf neu vorgeschlagen wird (für den Zähler), sonst None. Verschickt nie etwas."""
    requested = applied.get("email_requested")
    if not new or new == cur:
        # hitobito wieder auf der Login-Adresse bzw. leer: Vorschlag und eine offene, übernommene
        # Anfrage verfallen (sonst bliebe ein Link an eine zwischenzeitlich eingetragene Adresse gültig)
        _cancel_hitobito_request(db, person, requested)
        _clear_conflict(db, link, "email")
        for key in ("email_requested", "email_suggested", "email_ignored"):
            applied.pop(key, None)
        if new:
            applied["email"] = new
        return None
    applied["email"] = new
    if requested == new:
        from app.notifications import account as account_notifications

        pending = account_notifications.pending_email_change(db, person.id)
        if pending is not None and (pending.new_email or "").strip().lower() == new:
            # schon übernommen: wartet auf die Bestätigung durch die Person
            _set_conflict(db, link, "email", "email_login", cur, new)
            return None
        # Link abgelaufen oder verworfen: wieder ein Vorschlag, den man erneut übernehmen kann
        applied.pop("email_requested", None)
    # Andere Adresse als die übernommene: die alte Anfrage verfällt in jedem Fall
    _cancel_hitobito_request(db, person, requested)
    applied.pop("email_requested", None)
    fresh = applied.get("email_suggested") != new
    applied["email_suggested"] = new
    if applied.get("email_ignored") == new:
        # ausgeblendet («Ignorieren»): bleibt übernehmbar, aber ohne Hinweis
        _clear_conflict(db, link, "email")
        return None
    applied.pop("email_ignored", None)
    _set_conflict(db, link, "email", "email_login", cur, new)
    return new if fresh else None


def _cancel_hitobito_request(db: Session, person: AppUser, requested: Any) -> None:
    """Offene Login-Adresse aus hitobito verwerfen (nur, wenn der offene Link genau ihr gilt)."""
    if not isinstance(requested, str) or not requested:
        return
    from app.notifications import account as account_notifications

    pending = account_notifications.pending_email_change(db, person.id)
    if pending is not None and (pending.new_email or "").strip().lower() == requested:
        account_notifications.cancel_email_change(db, person.id)


def _request_login_email(
    db: Session, person: AppUser, email: str, *, actor_user_id: int | None, link: IntegrationPersonLink,
) -> None:
    from app.notifications import account as account_notifications

    # Name der Datenbank für den Hinweis an die bisherige Adresse (MiData, jubla.db, cevi.db bzw. Verbindungsname)
    connection = db.get(IntegrationConnection, link.connection_id)
    source_name = instances.display_name(connection.instance_host, connection.display_name) if connection else None
    account_notifications.request_email_change(
        db, person, email, actor_user_id=actor_user_id, source="hitobito", source_name=source_name,
    )


def email_suggestion(link: IntegrationPersonLink | None) -> str | None:
    """Abweichende Login-Adresse aus hitobito, die übernommen werden kann (auch wenn ausgeblendet)."""
    if link is None or link.state != "linked":
        return None
    value = (link.applied_values or {}).get("email_suggested")
    return value if isinstance(value, str) and value else None


def suggestion_hidden(link: IntegrationPersonLink | None) -> bool:
    """Vorschlag per «Ignorieren» ausgeblendet (nur der Hinweis, die Adresse bleibt übernehmbar)."""
    suggestion = email_suggestion(link)
    return bool(suggestion and (link.applied_values or {}).get("email_ignored") == suggestion)


def _suggestion_link(db: Session, person: AppUser) -> IntegrationPersonLink:
    """Verknüpfung der Person mit offenem Vorschlag (gesperrt), sonst 404 ``no_suggestion``."""
    link = link_for_person(db, person.tenant_id, person.id, lock=True)
    if link is None or email_suggestion(link) is None or not person.login_enabled:
        raise base_sync.SyncFailure("no_suggestion", 404)
    return link


def accept_email_suggestion(db: Session, person: AppUser, *, actor_user_id: int) -> str:
    """«Übernehmen»: startet den Bestätigungsweg für die vorgeschlagene Adresse (Link an die neue,
    Hinweis an die bisherige). Rechte prüft die Route (Person selbst bzw. Verwaltung mit
    ``access.manage``, Schutzregel 1, frische Anmeldung). Ohne Commit; Rückgabe: die Adresse."""
    from app.notifications import account as account_notifications

    link = _suggestion_link(db, person)
    new = email_suggestion(link) or ""
    if not account_notifications.mail_configured(db):
        raise base_sync.SyncFailure("email_not_configured", 409)
    try:
        _request_login_email(db, person, new, actor_user_id=actor_user_id, link=link)
    except ValueError as exc:
        raise base_sync.SyncFailure("invalid_value", 400) from exc
    applied = dict(link.applied_values or {})
    applied["email_requested"] = new
    applied.pop("email_suggested", None)
    applied.pop("email_ignored", None)
    link.applied_values = applied
    db.flush()
    return new


def ignore_email_suggestion(db: Session, person: AppUser) -> str:
    """«Ignorieren»: blendet den Hinweis für genau diese Adresse aus (Nutzer-Entscheid 03.12.2026: die
    Adresse bleibt über eine dezente Aktion übernehmbar; eine andere Adresse aus hitobito erscheint
    wieder als Hinweis). Der Hinweis in den Entscheidungen entfällt. Ohne Commit."""
    link = _suggestion_link(db, person)
    new = email_suggestion(link) or ""
    applied = dict(link.applied_values or {})
    applied["email_ignored"] = new
    link.applied_values = applied
    _clear_conflict(db, link, "email")
    db.flush()
    return new


def pending_from_hitobito(db: Session, link: IntegrationPersonLink | None, person_id: int) -> bool:
    """Wartet eine Login-Adresse aus hitobito auf die Bestätigung (offener Link für genau sie)?"""
    if link is None:
        return False
    from app.notifications import account as account_notifications

    requested = (link.applied_values or {}).get("email_requested")
    pending = account_notifications.pending_email_change(db, person_id)
    return bool(requested and pending is not None and (pending.new_email or "").strip().lower() == requested)


def _apply_exit(
    db: Session, link: IntegrationPersonLink, person: AppUser, new: date | None, cur: date | None, values: dict,
    desired: Desired, *, today: date,
) -> bool:
    """Austritt bzw. Wiedereintritt nach Entscheid E4a, Wert aus hitobito gewinnt. Rückgabe:
    Konflikt (Bestätigung durch die Verwaltung) gesetzt/geändert."""
    if new == cur:
        _clear_conflict(db, link, "left_at")
        return False
    if new is not None:
        if needs_confirmation(db, person):
            _set_conflict(db, link, "left_at", "exit", cur, new)
            return True
        values["left_at"] = new
        _clear_conflict(db, link, "left_at")
        return False
    # hitobito: wieder aktiv, hocX: ausgetreten. Ein Wiedereintritt schaltet einen Login wieder frei:
    # bei Personen mit Login nur nach Bestätigung (Security-Review 1.12, MEDIUM-4)
    if person.login_enabled or needs_confirmation(db, person):
        _set_conflict(db, link, "left_at", "return", cur, None)
        return True
    values["left_at"] = None
    if cur is not None and (today - cur).days > RETURN_GRACE_DAYS and desired.joined_at is not None:
        # echter Wiedereintritt: neues Eintrittsdatum (sonst Rollenwechsel, Eintritt bleibt)
        values["joined_at"] = desired.joined_at
    _clear_conflict(db, link, "left_at")
    return False


# --- Neue Personen ------------------------------------------------------------------------------


def _create_person(db: Session, tenant_id: int, desired: Desired) -> AppUser | None:
    from app.services import role_service

    if not desired.display_name:
        return None
    person = AppUser(
        tenant_id=tenant_id, login_enabled=False, preferred_language=DEFAULT_LOCALE, first_name=desired.first_name,
        last_name=desired.last_name, display_name=desired.display_name, email=desired.email, is_active=True,
        joined_at=desired.joined_at, left_at=desired.left_at,
    )
    with savepoint(db):
        db.add(person)
        db.flush()
        role_service.assign_default_role(db, person)
    return person


def _new_link(connection: IntegrationConnection, external_id: str, **values) -> IntegrationPersonLink:
    return IntegrationPersonLink(
        tenant_id=connection.tenant_id, connection_id=connection.id, external_id=external_id, applied_values={}, overrides=[],
        roles_json=[], missing_count=0, **values,
    )


def _link_person(
    db: Session, connection: IntegrationConnection, external_id: str, person: AppUser, method: str, desired: Desired,
    result: PeopleResult, *, today: date, link: IntegrationPersonLink | None = None,
) -> IntegrationPersonLink:
    if link is None:
        link = _new_link(connection, external_id, app_user_id=person.id, state="linked", match_method=method)
        db.add(link)
    else:
        link.app_user_id, link.state, link.match_method, link.pending_values = person.id, "linked", method, None
        link.linked_at = _now()
        _clear_conflict(db, link, "match")
    db.flush()
    link.last_seen_on = today
    link.last_synced_at = _now()
    _apply_linked(db, link, person, desired, result, today=today)
    result.linked += 1
    return link


def _pending(
    db: Session, connection: IntegrationConnection, external_id: str, record: api.PersonRecord, match: Match, today: date,
    link: IntegrationPersonLink | None = None,
) -> IntegrationPersonLink:
    values = {"first_name": record.first_name, "last_name": record.last_name, "email": record.email, "shared_email": match.shared_email}
    if link is None:
        link = _new_link(connection, external_id, state="pending", pending_values=values)
        db.add(link)
        db.flush()
    else:
        link.pending_values = values
    link.last_seen_on = today
    link.last_synced_at = _now()
    candidate = match.candidates[0].id if len(match.candidates) == 1 else None
    _set_conflict(db, link, "match", "match", None, " ".join(part for part in (record.first_name, record.last_name) if part),
                  candidate_user_id=candidate)
    return link


# --- Ein Lauf ------------------------------------------------------------------------------------


@dataclass
class Decision:
    action: str  # link | create | ignore | later
    user_id: int | None = None


def _token(connection: IntegrationConnection) -> str:
    stored = secrets.decrypt(connection.secret_encrypted)
    token = (stored or {}).get("token")
    if not token:
        raise base_sync.SyncFailure("token_missing", 409)
    return token


def _source(db: Session, connection: IntegrationConnection, selection: Selection) -> IntegrationSource:
    source = db.scalar(select(IntegrationSource).where(
        IntegrationSource.tenant_id == connection.tenant_id, IntegrationSource.connection_id == connection.id,
    ))
    title = str((connection.config or {}).get("layer_name") or connection.display_name)[:200]
    if source is None:
        source = IntegrationSource(
            tenant_id=connection.tenant_id, connection_id=connection.id, external_id=selection.layer_group_id, title=title,
            mode=SOURCE_MODE, missing_counts={},
        )
        db.add(source)
        db.flush()
    source.external_id, source.title = selection.layer_group_id, title
    return source


def _exit_dates(client, host: str, token: str, selection: Selection, absent: list[IntegrationPersonLink], today: date) -> dict[str, date]:
    """Genaues Austrittsdatum für verschwundene Personen: ihre Rollen am letzten Sichttag **und am
    Vortag**, sofern alle ein ``end_on`` vor heute haben.

    Fix 1.12.2: «Rolle löschen» in hitobito beendet eine Rolle rückwirkend auf gestern
    (hitobito ``app/models/role.rb`` ``Role#destroy``: ``update!(end_on: Date.current.yesterday)``).
    Wird die Rolle am selben Tag *nach* unserem Abgleich gelöscht, liegt ``end_on`` einen Tag vor
    ``last_seen_on`` - am letzten Sichttag allein ist sie dann nicht mehr aktiv, die Nachfrage fand
    nichts und der Austritt wartete auf ``MISSING_RUNS_BEFORE_EXIT`` weitere Läufe."""
    by_day: dict[date, set[str]] = {}
    for link in absent:
        if link.last_seen_on is not None and api.ID_RE.match(link.external_id or ""):
            for day in (link.last_seen_on, link.last_seen_on - timedelta(days=1)):
                by_day.setdefault(day, set()).add(link.external_id)
    per_person: dict[str, set[api.Membership]] = {}
    requests = 0
    for day, id_set in sorted(by_day.items(), reverse=True)[:MAX_EXIT_LOOKUPS]:
        ids = sorted(id_set, key=int)
        for start in range(0, len(ids), 100):
            if requests >= MAX_EXIT_REQUESTS:
                break
            requests += 1
            snapshot = api.people(
                client, host, token, group_ids=selection.group_ids, role_types=selection.role_types, active_on=day,
                person_ids=ids[start : start + 100],
            )
            for role in snapshot.roles:
                per_person.setdefault(role.person_id, set()).add(role)
    found: dict[str, date] = {}
    for person_id, roles in per_person.items():
        ends = [role.end_on for role in roles]
        if ends and all(end is not None for end in ends) and max(ends) < today:  # type: ignore[type-var]
            found[person_id] = max(ends)  # type: ignore[type-var]
    return found


def _record_contact_values(record: api.PersonRecord, fields: set[str]) -> dict[str, Any]:
    """Rohwerte aus hitobito auf die ``person_contact``-Felder abbilden; nur eingeschaltete und nicht
    leere Felder (ein leerer Wert überschreibt in hocX nie). ``street`` fasst Strasse und Hausnummer
    zusammen; ``address_extra`` liefert hitobito nicht."""
    street = " ".join(part for part in (record.street, record.housenumber) if part).strip() or None
    raw = {
        "nickname": record.nickname, "street": street, "zip": record.zip_code, "town": record.town,
        "country": record.country, "phone_mobile": record.phone_mobile, "phone_other": record.phone_other,
        "birthdate": record.birthday,
    }
    return {field_name: value for field_name, value in raw.items() if field_name in fields and value}


def _drop_invalid_contact(values: dict[str, Any]) -> dict[str, Any]:
    """Felder, die sich einzeln normalisieren lassen (eine krumme hitobito-Nummer wirft nicht den
    ganzen Abgleich); der Rest fällt still weg."""
    from app.services import person_contact_service as pcs

    clean: dict[str, Any] = {}
    for field_name, value in values.items():
        try:
            pcs.normalize({field_name: value})
        except pcs.ContactValueError:
            continue
        clean[field_name] = value
    return clean


def _apply_contact_fields(db: Session, connection: IntegrationConnection, snapshot: api.PeopleSnapshot, result: PeopleResult) -> None:
    """Zweiter Durchgang: eingeschaltete Kontaktfelder (P6) der verknüpften Personen übernehmen.
    Quelle ``hitobito`` (Hoheit greift, Verlauf je Feld, Audit nur Zähler). Läuft ohne Commit."""
    fields = ownership.enabled_contact_fields(connection)
    if not fields:
        return
    from app.services import person_contact_service as pcs

    links = db.scalars(select(IntegrationPersonLink).where(
        IntegrationPersonLink.tenant_id == connection.tenant_id, IntegrationPersonLink.connection_id == connection.id,
        IntegrationPersonLink.state == "linked",
    )).all()
    for link in links:
        record = snapshot.people.get(link.external_id)
        if record is None or link.app_user_id is None:
            continue
        values = _drop_invalid_contact(_record_contact_values(record, fields))
        if not values:
            continue
        try:
            with savepoint(db):
                changed = pcs.update(
                    db, tenant_id=connection.tenant_id, user_id=link.app_user_id, values=values,
                    actor=None, source="hitobito", commit=False,
                )
        except (ValueError, HTTPException, LookupError):
            result.errors += 1
            continue
        if changed:
            result.contact_updated += 1


def apply_snapshot(
    db: Session, connection: IntegrationConnection, snapshot: api.PeopleSnapshot, *, selection: Selection, today: date,
    decisions: dict[str, Decision] | None = None, exit_dates: dict[str, date] | None = None,
    role_labels: dict[str, str] | None = None, actor=None,
) -> PeopleResult:
    """Schreibt einen vollständigen Abruf (ohne Commit)."""
    result = PeopleResult()
    tenant_id = connection.tenant_id
    links = {
        link.external_id: link for link in db.scalars(
            select(IntegrationPersonLink)
            .where(IntegrationPersonLink.tenant_id == tenant_id, IntegrationPersonLink.connection_id == connection.id)
            .with_for_update()
        )
    }
    roles_by_person: dict[str, list[api.Membership]] = {}
    for role in snapshot.roles:
        roles_by_person.setdefault(role.person_id, []).append(role)
    new_records = [record for external_id, record in snapshot.people.items() if external_id not in links]
    candidates = _candidates(db, tenant_id) if new_records or decisions else []
    matches = match_people(new_records, candidates)
    by_id = {candidate.id: candidate for candidate in candidates}
    used: set[int] = set()

    for external_id, record in sorted(snapshot.people.items(), key=lambda item: int(item[0])):
        desired = desired_for(record, roles_by_person.get(external_id, []))
        link = links.get(external_id)
        decision = (decisions or {}).get(external_id)
        if link is not None and link.state == "ignored":
            result.ignored += 1
            continue
        if link is not None and link.state == "linked":
            person = db.get(AppUser, link.app_user_id)
            if person is None or person.tenant_id != tenant_id:
                continue
            link.missing_count = 0
            link.last_seen_on = today
            link.last_synced_at = _now()
            _apply_linked(db, link, person, desired, result, today=today)
            continue
        # neu oder wartend
        if decision is not None:
            if decision.action == "ignore":
                if link is None:
                    link = _new_link(connection, external_id, state="ignored")
                    db.add(link)
                else:
                    link.state, link.pending_values = "ignored", None
                    _clear_conflict(db, link, "match")
                result.ignored += 1
                continue
            if decision.action == "link" and decision.user_id in by_id and decision.user_id not in used:
                person = db.get(AppUser, decision.user_id)
                if person is not None and person.tenant_id == tenant_id:
                    used.add(person.id)
                    _link_person(db, connection, external_id, person, "manual", desired, result, today=today, link=link)
                    continue
            if decision.action == "create":
                person = _create_person(db, tenant_id, desired)
                if person is not None:
                    _created_link(db, connection, external_id, person, desired, today, link)
                    result.created += 1
                continue
            if decision.action == "later":
                _pending(db, connection, external_id, record, matches.get(external_id) or Match("new", []), today, link)
                result.pending += 1
                continue
        if link is not None and link.state == "pending":
            # Wartet weiter auf eine Entscheidung; Name/E-Mail aktuell halten
            match = matches.get(external_id) or Match("new", [])
            _pending(db, connection, external_id, record, match, today, link)
            result.pending += 1
            continue
        match = matches.get(external_id) or Match("new", [])
        if match.level == "sure" and match.candidates[0].id not in used and not match.candidates[0].login:
            # Konten mit Login verknüpft der Abgleich nie selbst (Entscheidung «match»)
            person = db.get(AppUser, match.candidates[0].id)
            if person is not None and person.tenant_id == tenant_id:
                used.add(person.id)
                _link_person(db, connection, external_id, person, "email", desired, result, today=today)
                continue
        if match.level == "new" and decision is None:
            person = _create_person(db, tenant_id, desired)
            if person is not None:
                _created_link(db, connection, external_id, person, desired, today, None)
                result.created += 1
            continue
        _pending(db, connection, external_id, record, match, today, link)
        result.pending += 1

    # Nicht mehr im (vollständigen) Abruf
    for external_id, link in links.items():
        if external_id in snapshot.people:
            continue
        if link.state == "pending":
            db.delete(link)
            continue
        if link.state != "linked":
            continue
        person = db.get(AppUser, link.app_user_id)
        if person is None or person.tenant_id != tenant_id:
            continue
        link.missing_count = min((link.missing_count or 0) + 1, 1000)
        link.updated_at = _now()
        if person.left_at is not None and (link.applied_values or {}).get("left_at") is not None:
            result.unchanged += 1  # Austritt schon übernommen
            continue
        exit_on = (exit_dates or {}).get(external_id)
        if exit_on is None and link.missing_count >= MISSING_RUNS_BEFORE_EXIT:
            exit_on = link.last_seen_on or (today - timedelta(days=1))
        if exit_on is None:
            result.unchanged += 1
            continue
        desired = Desired(
            first_name=None, last_name=None, display_name=None, email=None, joined_at=None, left_at=exit_on, roles=link.roles_json or [],
            absent=True,
        )
        _apply_linked(db, link, person, desired, result, today=today)
    db.flush()
    # P6 (1.18): Kontaktfelder und Rollen → Funktion nach dem Verknüpfen (beide ohne Commit).
    _apply_contact_fields(db, connection, snapshot, result)
    roles_to_function.reconcile(db, connection, snapshot, result, today=today, role_labels=role_labels, actor=actor)
    db.flush()
    result.conflicts = int(db.scalar(select(func.count()).select_from(IntegrationConflict).where(
        IntegrationConflict.tenant_id == tenant_id, IntegrationConflict.connection_id == connection.id, IntegrationConflict.kind != "match",
    )) or 0)
    return result


def _created_link(
    db: Session, connection: IntegrationConnection, external_id: str, person: AppUser, desired: Desired, today: date,
    link: IntegrationPersonLink | None,
) -> None:
    applied = {name: _iso(getattr(desired, name)) for name in FIELDS}
    if link is None:
        link = _new_link(connection, external_id, app_user_id=person.id, state="linked", match_method="created")
        db.add(link)
    else:
        link.app_user_id, link.state, link.match_method, link.pending_values = person.id, "linked", "created", None
        _clear_conflict(db, link, "match")
    link.applied_values = applied
    link.roles_json = desired.roles
    link.last_seen_on = today
    link.last_synced_at = _now()
    db.flush()


def run(
    db: Session, connection: IntegrationConnection, *, decisions: dict[str, Decision] | None = None, today: date | None = None,
    actor=None,
) -> PeopleResult:
    """Ein vollständiger Abgleich (ohne Commit). Fehler als ``SyncFailure`` mit gesetztem
    Fehlerstand/Backoff bzw. Pause (Token abgelehnt); danach committet der Aufrufer."""
    day = today or api.today()
    try:
        _ensure_enabled(connection.instance_host)
    except base_sync.SyncFailure as exc:
        code = "instance_changed" if exc.code == "instance_not_allowed" else exc.code
        _record_failure(db, connection, code)
        raise base_sync.SyncFailure(code, exc.status) from None
    try:
        selection = Selection.parse(connection.config).counted(connection.instance_host)
    except InvalidSourceData as exc:
        _record_failure(db, connection, exc.code)
        raise base_sync.SyncFailure(exc.code, 422) from None
    try:
        token = _token(connection)
    except secrets.SecretDecryptError:
        base_sync.pause_for_auth(db, connection, reason="secret_unreadable", actor=actor)
        raise base_sync.SyncFailure("token_rejected_paused", 409) from None
    except base_sync.SyncFailure:
        base_sync.pause_for_auth(db, connection, reason="token_missing", actor=actor)
        raise base_sync.SyncFailure("token_rejected_paused", 409) from None
    connection.last_attempt_at = _now()
    host = connection.instance_host
    try:
        client = api.client_for(host)
        want_fields = {key for key, on in ownership.person_fields_config(connection).items() if on}
        snapshot = api.people(
            client, host, token, group_ids=selection.group_ids, role_types=selection.role_types, reference=day,
            person_fields=want_fields,
        )
        absent = [
            link for link in db.scalars(select(IntegrationPersonLink).where(
                IntegrationPersonLink.tenant_id == connection.tenant_id, IntegrationPersonLink.connection_id == connection.id,
                IntegrationPersonLink.state == "linked",
            ))
            if link.external_id not in snapshot.people
        ]
        exit_dates = _exit_dates(client, host, token, selection, absent, day) if absent else {}
        # Bezeichnungen der Rollentypen für die Funktions-Einträge (P6), öffentlich und zwischengespeichert.
        # Best effort: fehlt der Endpunkt (ältere Instanz), wird der Typname als Bezeichnung genutzt.
        role_labels: dict[str, str] | None = None
        if roles_to_function.is_enabled(connection):
            try:
                role_labels = {name: rt.label for name, rt in api.role_types(client, host).items()}
            except (ProviderError, InvalidSourceData):
                role_labels = None
    except api.TokenRejected:
        base_sync.pause_for_auth(db, connection, reason="token_rejected", actor=actor)
        raise base_sync.SyncFailure("token_rejected_paused", 409) from None
    except ProviderError as exc:
        code = base_sync._provider_code(exc)
        _record_failure(db, connection, code, retry_after=getattr(exc, "retry_after", None))
        raise base_sync.SyncFailure(code, api.UPSTREAM_STATUS) from exc
    except InvalidSourceData as exc:
        _record_failure(db, connection, exc.code)
        raise base_sync.SyncFailure(exc.code, 422) from None
    result = apply_snapshot(db, connection, snapshot, selection=selection, today=day, decisions=decisions, exit_dates=exit_dates,
                            role_labels=role_labels, actor=actor)
    source = _source(db, connection, selection)
    now = _now()
    source.marker_count = linked_count(db, connection)
    source.last_success_at = source.last_attempt_at = now
    source.last_error_code = None
    source.updated_at = now
    connection.last_success_at = now
    connection.last_error_code = None
    connection.last_error_at = None
    connection.failure_count = 0
    if connection.status == "error":
        connection.status, connection.paused_at = "active", None
    connection.updated_at = now
    schedule_next(connection)
    AuditService().log(
        db, action="integration.people_sync", actor=actor, tenant_id=connection.tenant_id, entity_type="integration_connection",
        details={"connection_id": str(connection.id), "provider": PROVIDER_KEY, **result.as_dict()}, commit=False,
    )
    return result


def linked_count(db: Session, connection: IntegrationConnection) -> int:
    return int(db.scalar(select(func.count()).select_from(IntegrationPersonLink).where(
        IntegrationPersonLink.tenant_id == connection.tenant_id, IntegrationPersonLink.connection_id == connection.id,
        IntegrationPersonLink.state == "linked",
    )) or 0)


def schedule_next(connection: IntegrationConnection, *, after: datetime | None = None) -> None:
    if connection.status == "active" and connection.secret_encrypted is not None:
        connection.next_sync_at = (after or _now()) + timedelta(minutes=connection.sync_interval_minutes)
    else:
        connection.next_sync_at = None


def _record_failure(db: Session, connection: IntegrationConnection, code: str, *, retry_after: int | None = None) -> None:
    now = _now()
    connection.failure_count = (connection.failure_count or 0) + 1
    connection.last_error_code = code
    connection.last_error_at = connection.last_attempt_at = connection.updated_at = now
    if connection.failure_count >= base_sync.MAX_FAILURES:
        connection.status, connection.paused_at, connection.next_sync_at = "error", now, None
        AuditService().log(
            db, action="integration.sync_paused", tenant_id=connection.tenant_id, entity_type="integration_connection",
            details={"connection_id": str(connection.id), "reason": code, "failures": connection.failure_count},
            outcome="failure", commit=False,
        )
        base_sync._notify(db, connection)
        return
    minutes = base_sync.BACKOFF_MINUTES[min(connection.failure_count, len(base_sync.BACKOFF_MINUTES)) - 1]
    connection.next_sync_at = now + max(timedelta(minutes=minutes), timedelta(seconds=retry_after or 0))


# --- Einrichten -----------------------------------------------------------------------------------


def interval(value: int | None) -> int:
    if value is None:
        return DEFAULT_INTERVAL_MINUTES
    return max(MIN_INTERVAL_MINUTES, min(MAX_INTERVAL_MINUTES, int(value)))


def preview(db: Session, tenant_id: int, host: str, token: str, selection: Selection) -> dict:
    """Vorschau ohne zu speichern: Zuordnung je hitobito-Person und Zahl der hocX-Personen ohne
    Gegenstück. Nur Vorname, Nachname, E-Mail aus hitobito."""
    found, selection = validate_selection(host, token, selection)
    client = api.client_for(host)
    snapshot = api.people(client, host, token, group_ids=selection.group_ids, role_types=selection.role_types)
    records = sorted(snapshot.people.values(), key=lambda record: (fold(record.last_name), fold(record.first_name), int(record.external_id)))
    candidates = _candidates(db, tenant_id)
    matches = match_people(records, candidates)
    labels = {row["type"]: row["label"] for row in found.role_types}
    group_names = {group["id"]: group["name"] for group in found.groups}
    roles_by_person: dict[str, list[api.Membership]] = {}
    for role in snapshot.roles:
        roles_by_person.setdefault(role.person_id, []).append(role)
    matched: set[int] = set()
    rows = []
    for record in records:
        match = matches[record.external_id]
        if match.level == "sure":
            matched.add(match.candidates[0].id)
        rows.append({
            "external_id": record.external_id, "first_name": record.first_name, "last_name": record.last_name, "email": record.email,
            "level": match.level, "shared_email": match.shared_email,
            "candidates": [{"id": candidate.public_id, "display_name": candidate.display_name, "has_login": candidate.login}
                           for candidate in match.candidates],
            "roles": sorted({f"{labels.get(role.type, role.type)} · {group_names.get(role.group_id, role.group_id)}"
                             for role in roles_by_person.get(record.external_id, [])})[:6],
        })
    only_hocx = sum(1 for candidate in candidates if candidate.id not in matched and not candidate.has_left)
    return {"people": rows, "only_in_hocx": only_hocx, "warnings": found.warnings, "layer_name": found.layer.name if found.layer else ""}


def create(
    db: Session, *, tenant_id: int, user, host: str, token: str, selection: Selection, decisions: dict[str, Decision],
    display_name: str | None, interval_minutes: int | None,
) -> tuple[IntegrationConnection, PeopleResult]:
    _ensure_enabled(host)
    if not secrets.is_configured():
        raise base_sync.SyncFailure("secret_storage_unavailable", 409)
    count = db.scalar(
        select(func.count()).select_from(IntegrationConnection).where(
            IntegrationConnection.tenant_id == tenant_id, IntegrationConnection.provider == PROVIDER_KEY,
        )
    ) or 0
    if count >= MAX_CONNECTIONS_PER_TENANT:
        raise base_sync.SyncFailure("too_many_connections", 409)
    try:
        found, selection = validate_selection(host, token, selection)
    except InvalidSourceData as exc:
        raise base_sync.SyncFailure(exc.code, 400) from None
    layer_name = found.layer.name if found.layer else selection.layer_group_id
    types = api.role_types(api.client_for(host), host)
    name = " ".join((display_name or "").split())[:200] or layer_name[:200]
    connection = IntegrationConnection(
        tenant_id=tenant_id, provider=PROVIDER_KEY, display_name=name, status="active", auth_mode="token", instance_host=host,
        sync_interval_minutes=interval(interval_minutes), created_by=user.user_id, failure_count=0,
        consent_at=_now(), consent_by=user.user_id, secret_encrypted=secrets.encrypt({"token": token}),
        config=selection.as_config(layer_name=layer_name, profile=found.profile, role_types_hash=role_types_hash(types)),
    )
    db.add(connection)
    db.flush()
    result = run(db, connection, decisions=decisions, actor=user)
    return connection, result


def replace_token(db: Session, connection: IntegrationConnection, *, user, token: str) -> None:
    """Neuer Token (nach Ablehnung oder Wechsel der verantwortlichen Person): setzt fort."""
    if not secrets.is_configured():
        raise base_sync.SyncFailure("secret_storage_unavailable", 409)
    connection.secret_encrypted = secrets.encrypt({"token": token})
    connection.consent_at, connection.consent_by = _now(), user.user_id
    connection.created_by = user.user_id
    connection.status, connection.paused_at, connection.failure_count = "active", None, 0
    connection.last_error_code = None
    connection.updated_at = _now()


def delete_connection(db: Session, connection: IntegrationConnection) -> dict[str, int]:
    """Trennen ohne Löschen (Plan 6): Personen bleiben als gewöhnliche hocX-Personen, Verknüpfungen,
    Konflikte und Token verschwinden (Token vorher überschrieben). Ohne Commit."""
    linked = linked_count(db, connection)
    # Offene Login-Adressen aus hitobito verfallen mit der Verbindung (Datenhoheit 1.12)
    for link in db.scalars(select(IntegrationPersonLink).where(
        IntegrationPersonLink.tenant_id == connection.tenant_id, IntegrationPersonLink.connection_id == connection.id,
        IntegrationPersonLink.state == "linked",
    )):
        if link.app_user_id is not None and pending_from_hitobito(db, link, link.app_user_id):
            from app.notifications import account as account_notifications

            account_notifications.cancel_email_change(db, link.app_user_id)
    connection.secret_encrypted = None
    db.flush()
    db.delete(connection)
    db.flush()
    return {"kept_people": linked}


def get_connection(db: Session, tenant_id: int, connection_id: uuid.UUID, *, lock: bool = False) -> IntegrationConnection | None:
    query = select(IntegrationConnection).where(
        IntegrationConnection.id == connection_id, IntegrationConnection.tenant_id == tenant_id, IntegrationConnection.provider == PROVIDER_KEY,
    )
    if lock:
        query = query.with_for_update(skip_locked=True)
    return db.scalar(query)


# --- Konflikte lösen ------------------------------------------------------------------------------


def resolve(
    db: Session, connection: IntegrationConnection, conflict: IntegrationConflict, *, action: str, user,
    participant_id: int | None = None,
) -> str:
    """Eine offene Entscheidung lösen. Aktionen: ``take`` (hitobito übernehmen; bei ``email_login``:
    Bestätigungslink an die Adresse aus hitobito anfordern), ``unlink`` (Verknüpfung aufheben →
    ignoriert); für ``match``: ``link`` (mit ``participant_id``), ``create``, ``ignore``. «hocX
    behalten» (``keep``) gibt es seit der Datenhoheit 1.12 nicht mehr. Ohne Commit; Rückgabe:
    Ergebniscode."""
    link = db.scalar(select(IntegrationPersonLink).where(
        IntegrationPersonLink.id == conflict.link_id, IntegrationPersonLink.tenant_id == connection.tenant_id,
    ).with_for_update())
    if link is None:
        raise base_sync.SyncFailure("not_found", 404)
    today = api.today()
    if conflict.kind == "match":
        return _resolve_match(db, connection, link, action=action, participant_id=participant_id, today=today)
    person = db.get(AppUser, link.app_user_id) if link.app_user_id else None
    if person is None or person.tenant_id != connection.tenant_id:
        raise base_sync.SyncFailure("not_found", 404)
    if action == "unlink":
        unlink_link(db, link, person)
        return "unlinked"
    if action == "ignore" and conflict.kind == "email_login":
        _require_login_admin(db, user, person)
        if email_suggestion(link) is None:
            _clear_conflict(db, link, "email")
            db.flush()
            return "ignored"
        ignore_email_suggestion(db, person)
        from app.services.audit_service import AuditService

        AuditService().log(
            db, action="user.hitobito_email_ignored", actor=user, entity_type="app_user", entity_id=person.id, commit=False,
        )
        return "ignored"
    if action != "take":
        raise base_sync.SyncFailure("invalid_action", 400)
    if conflict.kind == "email_login" or (conflict.field == "email" and person.login_enabled):
        # auch alte Feldkonflikte zur E-Mail: eine Login-Adresse nie direkt (Security-Review 1.12)
        return _resolve_login_email(db, link, person, conflict, user=user)
    if conflict.kind in ("exit", "return") and (person.login_enabled or needs_confirmation(db, person)):
        # Wie die Personenverwaltung: Austritt sperrt den Login - nur mit Zugriffsrecht und nur für
        # Konten, deren Rechte eine Teilmenge der eigenen sind (RBAC-Schutzregel 1)
        from app.core.security import require_permission
        from app.services import role_service

        require_permission(user, P.ACCESS_MANAGE)
        if person.id != user.user_id:
            role_service.ensure_can_manage_account(db, user, person.id)
    value: Any = conflict.external_value
    if conflict.field in DATE_FIELDS:
        value = _as_date(value)
    values = {conflict.field: value}
    if conflict.kind == "return" and person.left_at is not None and (today - person.left_at).days > RETURN_GRACE_DAYS:
        starts = [_as_date(role.get("start_on")) for role in link.roles_json or [] if role.get("start_on")]
        if starts:
            values["joined_at"] = min(day for day in starts if day is not None)
    try:
        with savepoint(db):
            from app.services.participant_service import ParticipantService

            ParticipantService().update_participant(
                db, person.id, ParticipantUpdate(**values), tenant_id=connection.tenant_id, actor=user, commit=False,
                source="hitobito",
            )
    except ValueError as exc:
        raise base_sync.SyncFailure("invalid_value", 400) from exc
    applied = dict(link.applied_values or {})
    for key, item in values.items():
        applied[key] = _iso(item)
    link.applied_values = applied
    db.delete(conflict)
    db.flush()
    return "taken"


def _require_login_admin(db: Session, user, person: AppUser) -> None:
    """Login-Adresse eines anderen Kontos: wie in der Personenverwaltung nur mit Zugriffsrecht und für
    Konten mit Teilmenge der eigenen Rechte (RBAC-Schutzregel 1); frische Anmeldung prüft die Route."""
    from app.core.security import require_permission
    from app.services import role_service

    require_permission(user, P.ACCESS_MANAGE)
    if person.id != user.user_id:
        role_service.ensure_can_manage_account(db, user, person.id)


def _resolve_login_email(db: Session, link: IntegrationPersonLink, person: AppUser, conflict: IntegrationConflict, *, user) -> str:
    """«Übernehmen» in den Entscheidungen: wie auf der Personenseite (accept_email_suggestion). Wartet
    die Adresse schon auf die Bestätigung, wird der Link neu angefordert (z. B. abgelaufen)."""
    new = (conflict.external_value or "").strip().lower()
    if not person.login_enabled or not new or new == (person.email or "").strip().lower():
        _clear_conflict(db, link, "email")
        db.flush()
        return "taken"
    _require_login_admin(db, user, person)
    applied = dict(link.applied_values or {})
    if applied.get("email_requested") == new and email_suggestion(link) is None:
        applied["email_suggested"] = new
        link.applied_values = applied
        db.flush()
    elif email_suggestion(link) != new:
        raise base_sync.SyncFailure("no_suggestion", 404)
    accept_email_suggestion(db, person, actor_user_id=user.user_id)
    from app.services.audit_service import AuditService

    AuditService().log(
        db, action="user.hitobito_email_accepted", actor=user, entity_type="app_user", entity_id=person.id, commit=False,
    )
    return "requested"


def unlink_link(db: Session, link: IntegrationPersonLink, person: AppUser | None) -> None:
    """Verknüpfung aufheben (ohne Commit): eine offene Login-Adresse aus hitobito verfällt (Link
    ungültig), der Link wird ``ignored`` (Trigger leert Werte und Entscheidungen) und merkt sich das
    bisherige Mitglied für «wieder verknüpfen». Das Mitglied bleibt mit seinen Werten bestehen."""
    if person is not None and pending_from_hitobito(db, link, person.id):
        from app.notifications import account as account_notifications

        account_notifications.cancel_email_change(db, person.id)
    db.execute(delete(IntegrationConflict).where(
        IntegrationConflict.tenant_id == link.tenant_id, IntegrationConflict.link_id == link.id,
    ))
    link.unlinked_user_id = link.app_user_id
    link.app_user_id = None  # Trigger: ignored, Werte geleert
    db.flush()
    db.refresh(link)


def link_for_person(db: Session, tenant_id: int, person_id: int, *, lock: bool = False) -> IntegrationPersonLink | None:
    query = select(IntegrationPersonLink).where(
        IntegrationPersonLink.tenant_id == tenant_id, IntegrationPersonLink.app_user_id == person_id,
        IntegrationPersonLink.state == "linked",
    ).order_by(IntegrationPersonLink.linked_at).limit(1)
    if lock:
        query = query.with_for_update()
    return db.scalar(query)


def relink(db: Session, connection: IntegrationConnection, link: IntegrationPersonLink, *, action: str, person: AppUser | None) -> str:
    """Ignorierte hitobito-Person wieder aufnehmen (ohne Commit). ``link``: mit einem bestehenden
    Mitglied verknüpfen (Felder sofort gesperrt, Werte aus hitobito beim nächsten Abgleich, der
    gleich fällig wird; abweichende Login-Adresse → Bestätigungsweg). ``reevaluate``: beim nächsten
    Abgleich wie neu behandeln (sichere Zuordnung, sonst Entscheidung oder neu anlegen)."""
    if link.state != "ignored":
        raise base_sync.SyncFailure("invalid_action", 400)
    if action == "reevaluate":
        db.delete(link)
    elif action == "link":
        if person is None or person.tenant_id != connection.tenant_id:
            raise base_sync.SyncFailure("not_found", 404)
        taken = db.scalar(select(IntegrationPersonLink.id).where(
            IntegrationPersonLink.tenant_id == connection.tenant_id, IntegrationPersonLink.app_user_id == person.id,
        ))
        if taken is not None:
            raise base_sync.SyncFailure("already_linked", 409)
        link.unlinked_user_id = None
        link.app_user_id, link.state, link.match_method = person.id, "linked", "manual"
        link.applied_values, link.overrides, link.missing_count = {}, [], 0
        link.linked_at = link.updated_at = _now()
    else:
        raise base_sync.SyncFailure("invalid_action", 400)
    if connection.status == "active" and connection.secret_encrypted is not None:
        connection.next_sync_at = _now()
    db.flush()
    return "relinked" if action == "link" else "reevaluate"


def _resolve_match(
    db: Session, connection: IntegrationConnection, link: IntegrationPersonLink, *, action: str, participant_id: int | None, today: date,
) -> str:
    pending = dict(link.pending_values or {})
    record = api.PersonRecord(link.external_id, pending.get("first_name"), pending.get("last_name"), pending.get("email"))
    desired = desired_for(record, [])
    result = PeopleResult()
    if action == "ignore":
        link.state, link.pending_values = "ignored", None
        _clear_conflict(db, link, "match")
        db.flush()
        return "ignored"
    if action == "create":
        person = _create_person(db, connection.tenant_id, desired)
        if person is None:
            raise base_sync.SyncFailure("name_required", 400)
        _created_link(db, connection, link.external_id, person, desired, today, link)
        return "created"
    if action == "link":
        taken = db.scalar(select(IntegrationPersonLink.id).where(
            IntegrationPersonLink.tenant_id == connection.tenant_id, IntegrationPersonLink.app_user_id == participant_id,
        ))
        person = db.get(AppUser, participant_id) if participant_id else None
        if person is None or person.tenant_id != connection.tenant_id:
            raise base_sync.SyncFailure("not_found", 404)
        if taken is not None:
            raise base_sync.SyncFailure("already_linked", 409)
        _link_person(db, connection, link.external_id, person, "manual", desired, result, today=today, link=link)
        return "linked"
    raise base_sync.SyncFailure("invalid_action", 400)


def reset_ignored(db: Session, connection: IntegrationConnection) -> int:
    """«Ignorierte wieder aufnehmen»: die Links verschwinden, der nächste Abgleich behandelt die
    Personen wieder als neu (Zuordnung bzw. Entscheidung)."""
    result = db.execute(delete(IntegrationPersonLink).where(
        IntegrationPersonLink.tenant_id == connection.tenant_id, IntegrationPersonLink.connection_id == connection.id,
        IntegrationPersonLink.state == "ignored",
    ))
    return int(result.rowcount or 0)


# --- Lesen ----------------------------------------------------------------------------------------


def counts(db: Session, connection: IntegrationConnection) -> dict[str, int]:
    rows = dict(db.execute(
        select(IntegrationPersonLink.state, func.count()).where(
            IntegrationPersonLink.tenant_id == connection.tenant_id, IntegrationPersonLink.connection_id == connection.id,
        ).group_by(IntegrationPersonLink.state)
    ).all())
    conflicts = dict(db.execute(
        select(IntegrationConflict.kind, func.count()).where(
            IntegrationConflict.tenant_id == connection.tenant_id, IntegrationConflict.connection_id == connection.id,
        ).group_by(IntegrationConflict.kind)
    ).all())
    # Fix 1.12.2: «Verknüpfte Personen» zählt auch Ausgetretene (die Verknüpfung bleibt für einen
    # Wiedereintritt bestehen). Darum getrennt: davon ausgetreten bzw. fehlen im letzten Abruf
    # (Austritt noch nicht übernommen).
    linked_people = (
        select(func.count()).select_from(IntegrationPersonLink)
        .join(AppUser, (AppUser.id == IntegrationPersonLink.app_user_id) & (AppUser.tenant_id == IntegrationPersonLink.tenant_id))
        .where(
            IntegrationPersonLink.tenant_id == connection.tenant_id, IntegrationPersonLink.connection_id == connection.id,
            IntegrationPersonLink.state == "linked",
        )
    )
    exited = db.scalar(linked_people.where(AppUser.left_at.is_not(None), AppUser.left_at < api.today()))
    missing = db.scalar(linked_people.where(IntegrationPersonLink.missing_count > 0, AppUser.left_at.is_(None)))
    return {
        "linked": int(rows.get("linked", 0)), "ignored": int(rows.get("ignored", 0)), "pending": int(rows.get("pending", 0)),
        "conflicts": int(sum(value for key, value in conflicts.items() if key != "match")),
        "exited": int(exited or 0), "missing": int(missing or 0),
    }


def sources_for_people(db: Session, tenant_id: int, user_ids: list[int]) -> dict[int, tuple[str, str]]:
    """Badge «aus MiData/jubla.db/cevi.db» der Mitgliederliste: Instanzschlüssel und Anzeigename der
    Datenbank (instances.display_name, bei weiteren Instanzen der Name der Verbindung) je verknüpfter Person."""
    if not user_ids:
        return {}
    rows = db.execute(
        select(IntegrationPersonLink.app_user_id, IntegrationConnection.instance_host, IntegrationConnection.display_name)
        .join(IntegrationConnection, (IntegrationConnection.id == IntegrationPersonLink.connection_id)
              & (IntegrationConnection.tenant_id == IntegrationPersonLink.tenant_id))
        .where(IntegrationPersonLink.tenant_id == tenant_id, IntegrationPersonLink.state == "linked",
               IntegrationPersonLink.app_user_id.in_(user_ids))
    ).all()
    return {int(user_id): (instances.instance_key(host), instances.display_name(host, name)) for user_id, host, name in rows}


# --- Hintergrund -----------------------------------------------------------------------------------


def creator_may_manage(db: Session, connection: IntegrationConnection) -> bool:
    """Die einrichtende Person braucht weiterhin «Externe Quellen verwalten» und «Personen
    verwalten» (Plan 5.5), sonst pausiert der Abgleich und der Token wird gelöscht."""
    if not base_sync._creator_may_manage(db, connection):
        return False
    creator = db.get(AppUser, connection.created_by)
    if creator is None or creator.has_left:
        # Ausgetreten: der Token gehört nicht mehr einer verantwortlichen Person des Vereins
        return False
    from app.core.security import load_role_permissions

    return P.PARTICIPANTS_MANAGE in load_role_permissions(db, connection.created_by)[0]


def process_due(db: Session) -> dict[str, int]:
    """Job ``hitobito_sync``: fällige Verbindungen abgleichen (Standard täglich). Jede in eigener
    Transaktion, gesperrt mit SKIP LOCKED (kein Doppel-Lauf)."""
    from app.core.error_log import record_system_error
    from app.core.tenant_scope import tenant_scope
    from app.services.connections import history

    from app.services.setup import service as setup_service

    stats = {"synced": 0, "failed": 0, "paused": 0, "skipped_dpa": 0}
    if not providers.is_enabled(PROVIDER_KEY) or not secrets.is_configured():
        return stats
    for _ in range(DUE_BATCH):
        connection = db.scalar(
            select(IntegrationConnection)
            .where(
                IntegrationConnection.provider == PROVIDER_KEY, IntegrationConnection.status == "active",
                IntegrationConnection.next_sync_at.is_not(None), IntegrationConnection.next_sync_at <= _now(),
            )
            .order_by(IntegrationConnection.next_sync_at)
            .with_for_update(skip_locked=True)
            .limit(1)
        )
        if connection is None:
            break
        tenant_id, connection_id = connection.tenant_id, connection.id
        started = _now()
        if setup_service.dpa_block_active(db, tenant_id):
            # Einrichtung 1.11 (Modus «wizard»): ohne angenommenen AVV keine Personendaten holen.
            # Verbindung bleibt aktiv, nächster Versuch in einer Stunde (nach der Annahme genügt
            # auch «Jetzt abgleichen»).
            connection.next_sync_at = _now() + DPA_RETRY
            db.commit()
            stats["skipped_dpa"] += 1
            continue
        try:
            with tenant_scope(db, tenant_id):
                if not creator_may_manage(db, connection):
                    base_sync.pause_for_auth(db, connection, reason="creator_no_permission")
                    db.commit()
                    history.record(db, tenant_id=tenant_id, connection_id=connection_id, trigger="auto",
                                   error_code="creator_no_permission", started_at=started)
                    stats["paused"] += 1
                    continue
                result = run(db, connection)
                db.commit()
                history.record(db, tenant_id=tenant_id, connection_id=connection_id, trigger="auto", counts=result.history_counts(),
                               started_at=started)
                stats["synced"] += 1
        except base_sync.SyncFailure as exc:
            db.commit()  # Fehlerstand, Backoff bzw. Pause sind gesetzt
            history.record(db, tenant_id=tenant_id, connection_id=connection_id, trigger="auto", error_code=exc.code, started_at=started)
            stats["paused" if exc.code == "token_rejected_paused" else "failed"] += 1
        except Exception as exc:  # noqa: BLE001 - unerwartet: protokollieren, Verbindung zurückstellen
            db.rollback()
            record_system_error(db, exc=exc, tenant_id=tenant_id)
            fresh = db.get(IntegrationConnection, connection_id)
            if fresh is not None:
                _record_failure(db, fresh, "internal")
                db.commit()
                history.record(db, tenant_id=tenant_id, connection_id=connection_id, trigger="auto", error_code="internal", started_at=started)
            stats["failed"] += 1
    return stats
