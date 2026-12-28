"""Klassifizierung in Mails und Postfach - EINE Regel für alle Mitteilungen (hocX 1.16, Paket K7).

Mail ist ein Kanal ohne MFA (Kanal ``mail`` im Katalog, Obergrenze «intern»). Das Postfach in der
App speichert eine Kopie (``inbox_item.title/params``), die auch nach einem Rollenwechsel oder einem
Hochstufen stehen bliebe. Darum gilt für beide dieselbe Regel, hier und nur hier:

- **Stufe je Mitteilung** (``notification_levels``): wirksame Stufe des Objekts, von dem die
  Mitteilung handelt - Pendenz (Protokoll und Abgabe-Auftrag), Busse (Protokoll bzw. Pendenz),
  Abgabe-Auftrag (und Termin des Elements), Termin. Arten ohne klassifizierten Inhalt stehen mit
  Begründung in ``UNCLASSIFIED_KINDS``; eine neue Art ohne Eintrag lässt den Inventar-Test
  (``tests/test_notification_classification.py``) scheitern.
- **Mail** (``dispatch._deliver_group``): liegt eine Mitteilung der Sammelmail über der
  Mail-Obergrenze, geht die ganze Mail nur als neutraler Hinweis mit Link hinaus - ohne Titel,
  Inhalt, Namen, Betrag oder Datum (``render.render_confidential``). Geprüft beim Versand, also mit
  der Stufe von dann.
- **Postfach**: beim Anlegen ohne Titel und Inhalt (``neutral_subject``), beim Lesen erneut
  maskiert (``mask_for_read``, ohne zu schreiben - SECURITY-RULES 3.1), beim Hochstufen gespeicherte
  Kopien neutralisiert (``neutralize_inbox``, von den Hochstufen-Wegen aufgerufen).

Die Regel ist bewusst unabhängig von der Person: auch wer «vertraulich» sehen darf, bekommt per Mail
nur den Link (der Kanal hat keinen MFA-Nachweis); in der App zeigt die Detailseite den Inhalt nach
der eigenen Leseprüfung.
"""
from __future__ import annotations

import uuid
from collections import defaultdict
from collections.abc import Iterable
from typing import Any

from sqlalchemy import cast, func, literal, or_, select, update
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Session

from app.core.permissions_generated import CLASSIFICATION_CHANNEL_CAPS, CLASSIFICATION_LEVELS

# Bewusst ohne ``content_access`` (Muster ``event_labels``, K6): ``notifications/fines`` lädt dieses
# Modul, und der storage-worker erreicht fines über ``todo_fine_service`` - ``content_access`` zöge
# ``context_visibility_service`` und damit ``secret_crypto`` in seinen Import-Graphen
# (``tests/test_process_kind_secrets.py``). Stufen kommen direkt aus dem generierten Katalog.
INTERNAL = CLASSIFICATION_LEVELS.index("internal")
CONFIDENTIAL = CLASSIFICATION_LEVELS.index("confidential")


def effective_level_expr(model: Any):
    """Wirksame Stufe (wie ``content_access.effective_level_expr``)."""
    return func.greatest(model.classification, model.classification_min)

# Höchste Stufe, deren Inhalt in Mail und Postfach stehen darf («intern»)
MAIL_CAP: int = (
    INTERNAL if CLASSIFICATION_CHANNEL_CAPS.get("mail") is None else int(CLASSIFICATION_CHANNEL_CAPS["mail"])
)
# Markierung eines neutralen Postfach-Eintrags (Frontend: ICU-Auswahl ``confidential``)
NEUTRAL_PARAMS: dict[str, str] = {"confidential": "yes"}
# Merkmale ohne Inhalt, die ein neutraler Eintrag behalten darf (Zusatztext der Art)
KEEP_PARAMS: dict[str, tuple[str, ...]] = {"event": ("late",)}

# Subjekttypen mit Stufe (Postfach: ``inbox_item.subject_type``; Mail: interne Auflösung)
INBOX_SUBJECT_TYPES = frozenset({"todo", "fine", "submission_assignment", "event", "protocol"})

# Postfach-Subjekte ohne klassifizierten Inhalt (Rest: neutral, fail-closed)
INBOX_UNCLASSIFIED_SUBJECT_TYPES = frozenset({
    "export", "import_job", "integration", "account", "claude_connection", "dpa", "charge", "storage", "notice",
    "nonprofit", "hitobito_events", "circle", "publication", "package_request",
    # Anfragen mit Entscheid / Lieferantenrechnung zur Freigabe (1.20 K12): nur Art, Betrag, Nummer - kein Freitext
    "approval", "supplier_invoice",
})

# Arten ohne klassifizierten Inhalt (Präfix oder genaue Art) - mit Begründung
UNCLASSIFIED_KINDS: dict[str, str] = {
    "account.": "Konto der Person selbst (Links, Codes), kein Inhalt der Organisation",
    "security.": "Sicherheitshinweise zum eigenen Konto bzw. Mitteilungen des Betreibers",
    "platform.": "Mitteilungen des Betreibers (AVV, Rechnung, Nonprofit, Paket-Anfrage), kein Inhalt der Organisation",
    "claude.": "Claude-Verbindung der Person/Organisation: Name der Verbindung, Bereiche, Ablauf",
    "setup.": "Einrichtung des Kontos/der Organisation",
    "export.": "Datenexport der Organisation: nur Dateiname, Download nur in der App (data.export + Bestätigung)",
    "cloud_import.": "Datei-Import: Anbieter und Status, keine Dateinamen",
    "integration.": "Externe Quelle pausiert: Name der Verbindung",
    "storage.": "Speicherbelegung in Prozent",
    "hitobito.": "Neue Anlässe aus hitobito: nur Anzahl und Name der Verbindung (keine Titel)",
    "circle.": "Lesekreis geändert: Name des Kreises und Zahlen (Kreise sind nicht klassifiziert)",
    "publication.": "Veröffentlichungen zurückgezogen: nur die Anzahl, keine Namen von Dateien oder Alben",
    "expense.": "Auslage ausbezahlt: nur Art und Betrag an die einreichende Person - nie Texte, Belege oder Kontoangaben",
    "approval.": "Anfrage mit Entscheid bzw. Lieferantenrechnung zur Freigabe: nur Art, Betrag, Nummer und Datum - nie Freitext, Belege oder Kontoangaben (Finanzen sind nicht klassifiziert)",
}


def shows_details(level: int | None) -> bool:
    """Darf der Inhalt in Mail/Postfach stehen? ``None`` = kein klassifiziertes Objekt."""
    return level is None or level <= MAIL_CAP


def unclassified_reason(kind: str) -> str | None:
    for prefix, reason in UNCLASSIFIED_KINDS.items():
        if kind == prefix or (prefix.endswith(".") and kind.startswith(prefix)):
            return reason
    return None


# ── Stufe je Objekt ──────────────────────────────────────────────────────────


def _int_keys(keys: Iterable[Any]) -> list[int]:
    return sorted({int(key) for key in keys if isinstance(key, int) and not isinstance(key, bool)})


def _uuid_keys(keys: Iterable[Any]) -> list[uuid.UUID]:
    result = set()
    for key in keys:
        try:
            result.add(key if isinstance(key, uuid.UUID) else uuid.UUID(str(key)))
        except (TypeError, ValueError):
            continue
    return sorted(result)


def _keys_for(model: Any, column: str, keys: Iterable[Any]) -> tuple[Any, list]:
    if column == "id":
        return model.id, _int_keys(keys)
    return model.public_id, _uuid_keys(keys)


def _normalize(rows) -> dict[str, int]:
    return {str(key): int(level) for key, level in rows if level is not None}


def todo_levels(db: Session, tenant_id: int, keys: Iterable[Any], *, column: str = "id") -> dict[str, int]:
    """Pendenz: Maximum aus Protokoll (über Block/Element) und Abgabe-Auftrag; ohne beides «intern»."""
    from app.models import Protocol, ProtocolElement, ProtocolElementBlock, ProtocolTodo, SubmissionAssignment

    key_column, values = _keys_for(ProtocolTodo, column, keys)
    if not values:
        return {}
    level = func.greatest(
        literal(INTERNAL),
        effective_level_expr(Protocol),
        effective_level_expr(SubmissionAssignment),
    )
    rows = db.execute(
        select(key_column, level)
        .select_from(ProtocolTodo)
        .outerjoin(ProtocolElementBlock, ProtocolElementBlock.id == ProtocolTodo.protocol_element_block_id)
        .outerjoin(ProtocolElement, ProtocolElement.id == ProtocolElementBlock.protocol_element_id)
        .outerjoin(Protocol, Protocol.id == ProtocolElement.protocol_id)
        .outerjoin(SubmissionAssignment, SubmissionAssignment.id == ProtocolTodo.submission_assignment_id)
        .where(key_column.in_(values), ProtocolTodo.tenant_id == tenant_id)
    ).all()
    return _normalize(rows)


def attendance_fine_levels(db: Session, tenant_id: int, keys: Iterable[Any], *, column: str = "id") -> dict[str, int]:
    """Anwesenheitsbusse: Stufe des Protokolls."""
    from app.models import AttendanceFine, Protocol

    key_column, values = _keys_for(AttendanceFine, column, keys)
    if not values:
        return {}
    rows = db.execute(
        select(key_column, effective_level_expr(Protocol))
        .join(Protocol, Protocol.id == AttendanceFine.protocol_id)
        .where(key_column.in_(values), Protocol.tenant_id == tenant_id)
    ).all()
    return _normalize(rows)


def todo_fine_levels(db: Session, tenant_id: int, keys: Iterable[Any], *, column: str = "id") -> dict[str, int]:
    """Pendenzen-Busse: eigene Stufe (``todo_fine.classification``, Migration 1240 - beim Erzeugen
    und beim Löschen der Pendenz festgehalten) und die aktuelle ihrer Pendenz, das Maximum. Ohne
    Pendenz gilt die eigene Stufe (K8; vorher fail-closed «vertraulich»)."""
    from app.models import TodoFine

    key_column, values = _keys_for(TodoFine, column, keys)
    if not values:
        return {}
    rows = db.execute(
        select(key_column, TodoFine.protocol_todo_id, TodoFine.classification).where(key_column.in_(values), TodoFine.tenant_id == tenant_id)
    ).all()
    levels = todo_levels(db, tenant_id, [todo_id for _, todo_id, _ in rows if todo_id is not None])
    return {
        str(key): max(int(own), levels.get(str(todo_id), int(own))) if todo_id is not None else int(own)
        for key, todo_id, own in rows
    }


def _own_levels(model_name: str):
    def resolve(db: Session, tenant_id: int, keys: Iterable[Any], *, column: str = "id") -> dict[str, int]:
        import app.models as models

        model = getattr(models, model_name)
        key_column, values = _keys_for(model, column, keys)
        if not values:
            return {}
        rows = db.execute(
            select(key_column, effective_level_expr(model)).where(key_column.in_(values), model.tenant_id == tenant_id)
        ).all()
        return _normalize(rows)

    return resolve


assignment_levels = _own_levels("SubmissionAssignment")
event_levels = _own_levels("Event")


def protocol_levels(db: Session, tenant_id: int, keys: Iterable[Any], *, column: str = "id") -> dict[str, int]:
    """Protokoll (K9-Zusatz): wirksame Stufe und die beim Abschluss festgehaltene Inhaltsstufe
    (ohne Ausnahme der Organisation) - die Mitteilung handelt vom Inhalt."""
    from app.models import Protocol

    key_column, values = _keys_for(Protocol, column, keys)
    if not values:
        return {}
    rows = db.execute(
        select(key_column, func.greatest(effective_level_expr(Protocol), Protocol.classification_content))
        .where(key_column.in_(values), Protocol.tenant_id == tenant_id)
    ).all()
    return _normalize(rows)


# Interne Objektarten → Auflösung der Stufe
LEVELS = {
    "todo": todo_levels,
    "attendance_fine": attendance_fine_levels,
    "todo_fine": todo_fine_levels,
    "submission_assignment": assignment_levels,
    "event": event_levels,
    "protocol": protocol_levels,
}


# ── Mail: Stufe je Benachrichtigung ───────────────────────────────────────────


def _event_ref(element_ref: Any) -> str | None:
    """Element einer Abgabe ``event-<uuid>`` → public_id des Termins."""
    value = str(element_ref or "")
    return value[len("event-"):] if value.startswith("event-") else None


def _subjects_todo(notification) -> list[tuple[str, str, Any]]:
    return [("todo", "id", notification.subject_id)]


def _subjects_fine(notification) -> list[tuple[str, str, Any]]:
    kind = (notification.payload or {}).get("type")
    return [("todo_fine" if kind == "todo" else "attendance_fine", "id", notification.subject_id)]


def _subjects_withdrawn(notification) -> list[tuple[str, str, Any]]:
    subjects = [("submission_assignment", "id", notification.subject_id)]
    event_ref = _event_ref((notification.payload or {}).get("element_ref"))
    if event_ref:
        # Bezeichnung des Elements = Termintitel (in der Mitteilung gespeichert)
        subjects.append(("event", "public_id", event_ref))
    return subjects


def _subjects_event(notification) -> list[tuple[str, str, Any]]:
    return [("event", "id", notification.subject_id)]


def _subjects_protocol(notification) -> list[tuple[str, str, Any]]:
    return [("protocol", "id", notification.subject_id)]


def _subjects_assignment(notification) -> list[tuple[str, str, Any]]:
    return [("submission_assignment", "id", notification.subject_id)]


# Art → Objekte, deren Stufe die Mitteilung trägt (Mail und Postfach)
KIND_SUBJECTS = {
    "todo.assigned": _subjects_todo,
    "todo.due_soon": _subjects_todo,
    "todo.overdue": _subjects_todo,
    "todo.reminder_manual": _subjects_todo,
    "todo.submission_done": _subjects_todo,
    "fine.upcoming": _subjects_todo,
    "fine.issued": _subjects_fine,
    "submission.withdrawn": _subjects_withdrawn,
    "event.rescheduled": _subjects_event,
    "event.declined": _subjects_event,
    "protocol.unpublished": _subjects_protocol,
    # Roadmap D (1.19)
    "event.reminder": _subjects_event,
    "event.invitation": _subjects_event,
    "protocol.sent": _subjects_protocol,
    "submission.received": _subjects_assignment,
}


def notification_levels(db: Session, notifications: Iterable[Any]) -> dict[int, int]:
    """Wirksame Stufe je Benachrichtigung (``Notification``), gebündelt je Objektart abgefragt. Arten
    ohne klassifizierten Inhalt fehlen im Ergebnis. Unbekannte Art ohne Eintrag: fail-closed
    (vertraulich), bis sie im Inventar steht."""
    wanted: dict[tuple[int, str, str], set] = defaultdict(set)
    plan: dict[int, list[tuple[int, str, str, str]]] = {}
    unknown: set[int] = set()
    for notification in notifications:
        resolver = KIND_SUBJECTS.get(notification.kind)
        if resolver is None:
            if unclassified_reason(notification.kind) is None:
                unknown.add(notification.id)
            continue
        entries = []
        for subject_type, column, key in resolver(notification):
            if key is None:
                continue
            wanted[(notification.tenant_id, subject_type, column)].add(key)
            entries.append((notification.tenant_id, subject_type, column, str(key)))
        plan[notification.id] = entries
    resolved: dict[tuple[int, str, str], dict[str, int]] = {
        group: LEVELS[group[1]](db, group[0], keys, column=group[2]) for group, keys in wanted.items()
    }
    result: dict[int, int] = {notification_id: CONFIDENTIAL for notification_id in unknown}
    for notification_id, entries in plan.items():
        levels = [resolved[(tenant_id, subject_type, column)].get(_key(column, key)) for tenant_id, subject_type, column, key in entries]
        if not levels:
            continue
        # Objekt nicht (mehr) auflösbar (gelöscht, fremder Mandant): fail-closed - die Mitteilung
        # kann gespeicherte Bezeichnungen tragen (Security-Review K7)
        result[notification_id] = max(CONFIDENTIAL if level is None else level for level in levels)
    return result


def _key(column: str, key: str) -> str:
    if column == "id":
        return key
    try:
        return str(uuid.UUID(key))
    except ValueError:
        return key


def confidential_notification_ids(db: Session, notifications: Iterable[Any]) -> set[int]:
    """Benachrichtigungen, deren Inhalt nicht per Mail hinaus darf."""
    return {notification_id for notification_id, level in notification_levels(db, notifications).items() if not shows_details(level)}


# Ziel des Links in der neutralen Mail je Gruppe (Pfad, Parameter für genau ein Objekt)
MAIL_LINKS: dict[str, tuple[str, str | None]] = {
    "todo.new": ("/todos", "todo"),
    "todo.reminder": ("/todos", "todo"),
    "todo.done": ("/todos", "todo"),
    "fine.upcoming": ("/todos", "todo"),
    "fine.issued": ("/fines", "fine"),
    "submission.withdrawn": ("/submission-assignments", None),
    "event.rescheduled": ("/", None),
    "event.declined": ("/events", None),
    "event.reminder": ("/", None),
    "meeting.invitation": ("/", None),
    "meeting.protocol": ("/protocols", None),
    "submission.received": ("/submission-assignments", None),
    "approval.requested": ("/my-tasks", None),
    "approval.decided": ("/my-tasks", None),
}


# ── Postfach ─────────────────────────────────────────────────────────────────


def subject_levels(db: Session, tenant_id: int, subjects: Iterable[tuple[str, str]]) -> dict[tuple[str, str], int]:
    """Stufe je Postfach-Subjekt (``subject_type``, ``subject_ref`` = public_id als Text)."""
    by_type: dict[str, set[str]] = defaultdict(set)
    for subject_type, ref in subjects:
        if subject_type in INBOX_SUBJECT_TYPES and ref:
            by_type[subject_type].add(ref)
    result: dict[tuple[str, str], int] = {}
    for subject_type, refs in by_type.items():
        if subject_type == "fine":
            # Bussen: Anwesenheit oder Pendenz - beide über ihre public_id (UUIDv7, eindeutig)
            levels = {**todo_fine_levels(db, tenant_id, refs, column="public_id"), **attendance_fine_levels(db, tenant_id, refs, column="public_id")}
        else:
            levels = LEVELS[subject_type](db, tenant_id, refs, column="public_id")
        for ref in refs:
            level = levels.get(_key("public_id", ref))
            if level is not None:
                result[(subject_type, ref)] = level
    return result


def neutral_params(subject_type: str, params: dict | None) -> dict[str, Any]:
    """Parameter eines neutralen Eintrags: nur die Markierung und inhaltsfreie Merkmale der Art."""
    source = params or {}
    kept = {key: source[key] for key in KEEP_PARAMS.get(subject_type, ()) if key in source}
    return {**kept, **NEUTRAL_PARAMS}


def neutral_subject(db: Session, tenant_id: int, subject):
    """Beim Anlegen (``inbox._write``): Subjekt über der Mail-Obergrenze ohne Titel und Inhalt."""
    if subject is None or subject.type not in INBOX_SUBJECT_TYPES:
        return subject
    level = subject_levels(db, tenant_id, [(subject.type, subject.ref)]).get((subject.type, subject.ref))
    if shows_details(level):
        return subject
    subject.title = ""
    subject.params = neutral_params(subject.type, subject.params)
    return subject


def mask_for_read(db: Session, items: list) -> dict[int, tuple[str, dict]]:
    """Beim Lesen (``GET /api/inbox``): Titel/Parameter je Eintrag, über der Obergrenze neutral -
    auch wenn die gespeicherte Kopie (noch) Inhalt trägt. Schreibt nichts."""
    by_tenant: dict[int, set[tuple[str, str]]] = defaultdict(set)
    for item in items:
        if item.subject_type in INBOX_SUBJECT_TYPES:
            by_tenant[item.tenant_id].add((item.subject_type, item.subject_ref))
    levels: dict[tuple[int, str, str], int] = {}
    for tenant_id, subjects in by_tenant.items():
        for (subject_type, ref), level in subject_levels(db, tenant_id, subjects).items():
            levels[(tenant_id, subject_type, ref)] = level
    result: dict[int, tuple[str, dict]] = {}
    for item in items:
        params = dict(item.params or {})
        if item.subject_type in INBOX_SUBJECT_TYPES:
            # Objekt nicht mehr auflösbar: fail-closed (gespeicherte Kopie kann Inhalt tragen)
            level = levels.get((item.tenant_id, item.subject_type, item.subject_ref), CONFIDENTIAL)
        elif item.subject_type in INBOX_UNCLASSIFIED_SUBJECT_TYPES:
            level = None
        else:
            level = CONFIDENTIAL  # neuer Subjekttyp ohne Inventar
        if not shows_details(level):
            result[item.id] = ("", neutral_params(item.subject_type, params))
        else:
            result[item.id] = (item.title, params)
    return result


def neutralize_inbox(db: Session, *, tenant_id: int, subject_type: str, refs: Iterable[Any]) -> int:
    """Hochgestuft: gespeicherte Kopien (alle Personen, gelesen oder nicht) ohne Titel und Inhalt
    (Muster K6). Ohne Commit; nichts zu tun, wenn keine Einträge bestehen."""
    from app.models import InboxItem

    values = sorted({str(ref) for ref in refs if ref is not None})
    if not values or subject_type not in INBOX_SUBJECT_TYPES:
        return 0
    # Nur die erlaubten Merkmale behalten (feste Schlüssel aus KEEP_PARAMS), dann markieren
    kept_pairs: list[Any] = []
    for key in KEEP_PARAMS.get(subject_type, ()):
        kept_pairs += [literal(key), InboxItem.params.op("->")(literal(key))]
    kept = func.jsonb_strip_nulls(func.jsonb_build_object(*kept_pairs)) if kept_pairs else cast(literal("{}"), JSONB)
    params = kept.op("||")(cast(literal('{"confidential": "yes"}'), JSONB))
    result = db.execute(
        update(InboxItem)
        .where(
            InboxItem.tenant_id == tenant_id, InboxItem.subject_type == subject_type, InboxItem.subject_ref.in_(values),
            or_(InboxItem.title != "", InboxItem.params != params),
        )
        .values(title="", params=params)
        .execution_options(synchronize_session=False)
    )
    return result.rowcount or 0


def neutralize_protocol(db: Session, protocol_id: int) -> int:
    """Protokoll hochgestuft: Postfach-Kopien seiner Pendenzen und Bussen (Anwesenheit sowie
    Pendenzen-Bussen zu seinen Pendenzen) neutralisieren."""
    from app.models import AttendanceFine, Protocol, ProtocolElement, ProtocolElementBlock, ProtocolTodo, TodoFine

    protocol = db.get(Protocol, protocol_id)
    if protocol is None:
        return 0
    todos = db.execute(
        select(ProtocolTodo.id, ProtocolTodo.public_id)
        .join(ProtocolElementBlock, ProtocolElementBlock.id == ProtocolTodo.protocol_element_block_id)
        .join(ProtocolElement, ProtocolElement.id == ProtocolElementBlock.protocol_element_id)
        .where(ProtocolElement.protocol_id == protocol.id, ProtocolTodo.tenant_id == protocol.tenant_id)
    ).all()
    todo_ids = [row.id for row in todos]
    fines = list(db.scalars(select(AttendanceFine.public_id).where(AttendanceFine.protocol_id == protocol.id)))
    if todo_ids:
        fines += list(db.scalars(select(TodoFine.public_id).where(TodoFine.protocol_todo_id.in_(todo_ids), TodoFine.tenant_id == protocol.tenant_id)))
    count = neutralize_inbox(db, tenant_id=protocol.tenant_id, subject_type="todo", refs=[row.public_id for row in todos])
    count += neutralize_inbox(db, tenant_id=protocol.tenant_id, subject_type="fine", refs=fines)
    # Hinweise zum Protokoll selbst (K9-Zusatz: Veröffentlichung zurückgezogen)
    count += neutralize_inbox(db, tenant_id=protocol.tenant_id, subject_type="protocol", refs=[protocol.public_id])
    return count


def neutralize_assignment(db: Session, assignment) -> int:
    """Abgabe-Auftrag hochgestuft: Einträge zum Auftrag und zu seinen Abgabe-Pendenzen."""
    from app.models import ProtocolTodo

    todos = list(db.scalars(
        select(ProtocolTodo.public_id).where(ProtocolTodo.submission_assignment_id == assignment.id, ProtocolTodo.tenant_id == assignment.tenant_id)
    ))
    count = neutralize_inbox(db, tenant_id=assignment.tenant_id, subject_type="submission_assignment", refs=[assignment.public_id])
    count += neutralize_inbox(db, tenant_id=assignment.tenant_id, subject_type="todo", refs=todos)
    return count
