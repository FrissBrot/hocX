"""Rollen → Funktion (hocX 1.18, P6).

Je gezähltem hitobito-Rollentyp ein Eintrag in der Funktions-Liste (``system_key='function'``) mit
Herkunft ``source='hitobito'`` und Schlüssel ``source_key='<connection_id>:<ziel>'`` (eindeutig je
Liste). Personen und «Seit» kommen aus ``roles_json.start_on`` der verknüpften Personen; laufende
Rollen gelten, beendete sind keine Einträge (das Zuweisungs-Journal führt den Verlauf über
``valid_to``). Solche Einträge sind in hocX gesperrt (``entry_is_managed`` → 409 ``hitobito_managed``
an Route, Import, Umwandlung und Verlauf).

Schalter je Verbindung (``config['roles_to_function']``), ab Werk aus:
``{"enabled": bool, "include": [role_type, …], "merge": {role_type: ziel}}`` - ``include`` ist die
Allowlist der gezählten Typen (leer = alle), ``merge`` legt Typen auf ein gemeinsames Ziel zusammen.

Der allgemeine Listenabgleich (``list_profile_service.sync_definition``) fasst diese Einträge nicht
an; das Journal mit dem «Seit» je Person pflegt dieses Modul. Ist die Funktions-Liste kreisgebunden,
gleicht der Abgleich die Kreise mit (``circle_source_service.sync_bound_list_held``): mehr als zehn
neue Mitgliedschaften in einem Lauf werden zurückgehalten (``circle.sync_held``/``apply_pending``).
"""
from __future__ import annotations

from datetime import UTC, date, datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.connection_entities import IntegrationConnection, IntegrationPersonLink
from app.models.entities import ListAssignment, ListDefinition, ListEntry

if TYPE_CHECKING:
    from app.services.connections.hitobito import api
    from app.services.connections.hitobito.people import PeopleResult

CONFIG_KEY = "roles_to_function"


def config_of(connection: IntegrationConnection) -> dict[str, Any]:
    raw = (connection.config or {}).get(CONFIG_KEY)
    return raw if isinstance(raw, dict) else {}


def is_enabled(connection: IntegrationConnection) -> bool:
    return bool(config_of(connection).get("enabled"))


def _now() -> datetime:
    return datetime.now(UTC)


def _as_date(value: Any) -> date | None:
    if value is None or isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def _short(role_type: str) -> str:
    return role_type.rsplit("::", 1)[-1] if role_type else role_type


def _running_roles(links: list[IntegrationPersonLink], today: date) -> dict[str, dict[int, date | None]]:
    """``{role_type: {app_user_id: frühestes start_on}}`` über alle laufenden Rollen der verknüpften
    Personen. Laufend = am Stichtag aktiv (Beginn ≤ heute bzw. unbekannt, kein Ende vor heute)."""
    result: dict[str, dict[int, date | None]] = {}
    for link in links:
        user_id = link.app_user_id
        if link.state != "linked" or user_id is None:
            continue
        for role in link.roles_json or []:
            role_type = role.get("type")
            if not isinstance(role_type, str) or not role_type:
                continue
            start, end = _as_date(role.get("start_on")), _as_date(role.get("end_on"))
            if (start is not None and start > today) or (end is not None and end < today):
                continue
            by_user = result.setdefault(role_type, {})
            if user_id in by_user:
                existing = by_user[user_id]
                if start is not None and (existing is None or start < existing):
                    by_user[user_id] = start
            else:
                by_user[user_id] = start
    return result


def _desired_entries(
    connection: IntegrationConnection, running: dict[str, dict[int, date | None]], role_labels: dict[str, str] | None,
) -> dict[str, dict[str, Any]]:
    """``{ziel: {"users": {uid: start}, "label": str}}`` nach Allowlist und Zusammenlegung; nur Ziele
    mit mindestens einer laufenden Person."""
    cfg = config_of(connection)
    include = {role_type for role_type in (cfg.get("include") or []) if isinstance(role_type, str)}
    merge = cfg.get("merge") if isinstance(cfg.get("merge"), dict) else {}
    labels = role_labels or {}
    wanted: dict[str, dict[str, Any]] = {}
    for role_type, users in running.items():
        if include and role_type not in include:
            continue
        target = merge.get(role_type) if isinstance(merge.get(role_type), str) and merge.get(role_type) else role_type
        bucket = wanted.setdefault(target, {"users": {}, "label": labels.get(target) or labels.get(role_type) or _short(target)})
        for user_id, start in users.items():
            current = bucket["users"].get(user_id, _MISSING)
            if current is _MISSING:
                bucket["users"][user_id] = start
            elif start is not None and (current is None or start < current):
                bucket["users"][user_id] = start
    return {target: bucket for target, bucket in wanted.items() if bucket["users"]}


_MISSING = object()


def _reconcile_journal(
    db: Session, definition: ListDefinition, entry: ListEntry, column_key: str, *, users: dict[int, date | None],
    label: str | None, today: date,
) -> None:
    """Journal eines hitobito-Eintrags direkt an die gewünschten Personen angleichen; «Seit» je Person
    aus ``start_on``. Beendete (nicht mehr gewünschte) Zeilen werden mit ``valid_to=today`` geschlossen
    (eine künftige, noch nicht begonnene Zeile gelöscht)."""
    running = db.scalars(
        select(ListAssignment).where(
            ListAssignment.tenant_id == definition.tenant_id, ListAssignment.list_definition_id == definition.id,
            ListAssignment.list_entry_id == entry.id, ListAssignment.column_key == column_key,
            ListAssignment.valid_to.is_(None), ListAssignment.origin == "sync",
        ).with_for_update()
    ).all()
    seen: set[int] = set()
    for row in running:
        if row.user_id in users and row.user_id not in seen:
            seen.add(row.user_id)
            start = users[row.user_id]
            changed = False
            if start is not None and start != row.valid_from:
                row.valid_from = start
                changed = True
            if label != row.label_text:
                row.label_text = label
                changed = True
            if changed:
                row.updated_at = _now()
            continue
        if row.valid_from is not None and row.valid_from >= today:
            db.delete(row)
        else:
            row.valid_to = today
            row.updated_at = _now()
    for user_id, start in users.items():
        if user_id in seen:
            continue
        db.add(ListAssignment(
            tenant_id=definition.tenant_id, list_definition_id=definition.id, list_entry_id=entry.id, column_key=column_key,
            user_id=user_id, valid_from=start, label_text=label, column_title=None, origin="sync",
        ))


def _close_entry(db: Session, definition: ListDefinition, entry: ListEntry, column_key: str, today: date) -> None:
    """Einen nicht mehr gewünschten hitobito-Eintrag auflösen: laufende Zeilen schliessen, dann den
    Eintrag löschen (der Fremdschlüssel setzt ``list_entry_id`` der geschlossenen Zeilen auf NULL,
    damit der Verlauf lesbar bleibt)."""
    _reconcile_journal(db, definition, entry, column_key, users={}, label=None, today=today)
    db.flush()
    db.delete(entry)


def release_entries(db: Session, connection: IntegrationConnection, definition: ListDefinition) -> int:
    """Ausschalten: die hitobito-Einträge dieser Verbindung verlieren ihre Herkunft (``source`` NULL)
    und bleiben als gewöhnliche Einträge stehen (kein stilles Löschen; wer die Werte loswerden will,
    löscht die Einträge in der Liste). Danach pflegt der allgemeine Abgleich sie wieder. Ohne Commit."""
    prefix = f"{connection.id}:"
    freed = 0
    entries = db.scalars(select(ListEntry).where(
        ListEntry.list_definition_id == definition.id, ListEntry.source == "hitobito",
    ))
    for entry in entries:
        if entry.source_key and entry.source_key.startswith(prefix):
            entry.source = None
            entry.source_key = None
            entry.updated_at = _now()
            freed += 1
    db.flush()
    return freed


def reconcile(
    db: Session, connection: IntegrationConnection, snapshot: "api.PeopleSnapshot", result: "PeopleResult", *,
    today: date, role_labels: dict[str, str] | None = None, actor=None,
) -> None:
    """Funktions-Einträge und Journal für Rollen → Funktion abgleichen (ohne Commit). Nichts tun, wenn
    der Schalter aus ist (beim Ausschalten verlieren die Einträge ihre Herkunft und bleiben stehen -
    das erledigt der Einstellungs-Endpunkt, nicht der Abgleich)."""
    if not is_enabled(connection):
        return
    from app.services import list_columns, list_profile_service

    definition = list_profile_service.ensure_function_list(db, connection.tenant_id)
    responsible = list_columns.responsible_column(definition)
    label_column = list_columns.label_column(definition)
    # Rollen → Funktion braucht eine Mehrpersonen-Spalte; eine Ein-Personen- oder vertrauliche Liste
    # (keine Verantwortlichen-Spalte) wird übersprungen (der Endpunkt lässt das Einschalten gar nicht zu).
    if responsible is None or responsible.value_type != "participants" or label_column is None:
        return

    # Nur Personen aus dem aktuellen Abruf: wer fehlt (beendet/ausgetreten), hat keine laufende Rolle
    # mehr und ist kein Eintrag (sein ``roles_json`` kann noch den alten Stand tragen).
    links = [
        link for link in db.scalars(select(IntegrationPersonLink).where(
            IntegrationPersonLink.tenant_id == connection.tenant_id, IntegrationPersonLink.connection_id == connection.id,
            IntegrationPersonLink.state == "linked",
        ))
        if link.external_id in snapshot.people
    ]
    running = _running_roles(links, today)
    desired = _desired_entries(connection, running, role_labels)

    prefix = f"{connection.id}:"
    existing = {
        entry.source_key: entry
        for entry in db.scalars(select(ListEntry).where(
            ListEntry.list_definition_id == definition.id, ListEntry.source == "hitobito",
        ))
        if entry.source_key and entry.source_key.startswith(prefix)
    }
    wanted_keys = {f"{prefix}{target}" for target in desired}
    max_sort = db.scalar(select(ListEntry.sort_index).where(ListEntry.list_definition_id == definition.id)
                         .order_by(ListEntry.sort_index.desc()).limit(1)) or 0
    changed = False
    for target, bucket in desired.items():
        source_key = f"{prefix}{target}"
        entry = existing.get(source_key)
        if entry is None:
            max_sort += 10
            entry = ListEntry(list_definition_id=definition.id, source="hitobito", source_key=source_key, sort_index=max_sort)
            db.add(entry)
            db.flush()
            changed = True
        values = dict(entry.values_json or {})
        new_values = dict(values)
        new_values[label_column.key] = {"text_value": bucket["label"]}
        new_values[responsible.key] = {"participant_ids": sorted(bucket["users"])}
        # Nur bei echter Änderung schreiben/zählen (sonst bliebe content_version und role_entries bei
        # jedem Nachtlauf unnötig in Bewegung; der Verlaufsabgleich unten ist für sich idempotent).
        if new_values != values:
            entry.values_json = new_values
            entry.updated_at = _now()
            result.role_entries += 1
            changed = True
        _reconcile_journal(db, definition, entry, responsible.key, users=bucket["users"], label=bucket["label"], today=today)
    for source_key, entry in existing.items():
        if source_key in wanted_keys:
            continue
        _close_entry(db, definition, entry, responsible.key, today)
        changed = True
    if changed:
        definition.content_version += 1
    db.flush()

    # Kreisgebundene Funktions-Liste: Mitglieder mitführen. Der unbeaufsichtigte Abgleich (actor=None)
    # hält grosse Zugänge zurück (Muster #438); eine kreisberechtigte Person, die selbst abgleicht,
    # übernimmt sie (sie hat das Recht und war beim Einschalten mit Bestätigung und Step-up dabei).
    from app.services import circle_source_service

    result.circle_held += circle_source_service.sync_bound_list_held(db, definition, actor=actor, reason="hitobito")
