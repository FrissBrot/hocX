"""Benachrichtigungen in der App (1.11, Migration 0540, Glocke und Seite «Benachrichtigungen»).

Eine Quelle: ``app.notifications.publish`` legt neben der Mail-Warteschlange auch den App-Eintrag
an (``add``). Hier stehen

- **Subjekt je Art** (``_resolve``): wovon der Eintrag handelt (``subject_type`` + ``subject_ref``,
  z. B. ``todo`` + public_id) und das Nötigste für den Text (Titel, Betrag, Anbieter). Keine
  Personendaten Dritter (keine Namen anderer Personen, keine E-Mail-Adressen).
- **Bündelung:** solange ein Eintrag zum selben Subjekt und zur selben Art offen ist (ungelesen,
  nicht erledigt), zählt ein weiteres Ereignis nur ``event_count`` hoch («3 neue Abgaben zu …»).
- **Automatisch gelesen** (``mark_subject_read``): öffnet die Person das Subjekt oder führt sie die
  passende Aktion aus, werden alle ihre ungelesenen Einträge dazu gelesen - serverseitig an den
  Routen/Services (Pendenz erledigt, Busse bezahlt, AVV angenommen …) bzw. über
  ``POST /api/inbox/seen``, das Detailansichten beim Öffnen senden (SECURITY-RULES 3.1: ein
  ``GET`` ändert keinen Zustand).
- **Erledigt** (``resolve_subject``): wird das Subjekt gegenstandslos (Pendenz von jemand anderem
  erledigt, gelöscht, Busse storniert), gilt der Eintrag als erledigt statt ungelesen. Was die
  Routen nicht direkt melden (Abgabebox-Trigger, Löschung per CASCADE), holt der Job
  ``inbox_maintenance`` nach (``sweep``), der auch nach 90 Tagen löscht.
- **Klassifizierung** (1.16, K7, ``classification.py``): zu Objekten ab «vertraulich» weder Titel
  noch Inhalt - beim Anlegen, beim Lesen (Maske ohne Schreiben) und nach dem Hochstufen.
- Mitglieder ohne Login, inaktive/ausgetretene Konten und Konten anderer Mandanten bekommen nichts;
  Kategorien mit Berechtigung nur mit diesem Recht (beim Anlegen und beim Anzeigen geprüft).
"""
from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Iterable
from zoneinfo import ZoneInfo

from sqlalchemy import and_, delete, func, or_, select, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.core.features_generated import F
from app.models import InboxItem, NotificationPreference, Participant
from app.notifications.catalog import CATEGORIES, INBOX_CATEGORIES, KINDS

_logger = logging.getLogger(__name__)

RETENTION = timedelta(days=90)
TITLE_MAX = 200
# Erinnerungen «in 3 Tagen fällig» und «überfällig» zur selben Pendenz sind ein Eintrag
BUNDLE_OVERRIDES = {"todo.due_soon": "todo.reminder", "todo.overdue": "todo.reminder"}
# Subjekte ohne eigenes Objekt (Sicherheitshinweise an die Person selbst)
SELF_REF = "self"
OPEN_TODO_STATUS = ("open", "in_progress")

# Subjekttypen, die ``POST /api/inbox/seen`` annimmt (Detailansichten im Frontend)
SEEN_SUBJECT_TYPES = frozenset({
    "todo", "fine", "submission_assignment", "export", "import_job", "integration", "account", "claude_connection",
    "dpa", "charge", "storage", "notice", "hitobito_events", "circle", "package_request", "approval", "supplier_invoice",
})


@dataclass
class Subject:
    type: str
    ref: str
    title: str = ""
    params: dict[str, Any] = field(default_factory=dict)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _short(value: str | None) -> str:
    value = " ".join((value or "").split())
    return value if len(value) <= TITLE_MAX else value[: TITLE_MAX - 1] + "…"


def _amount(value: Any) -> str:
    try:
        return f"{float(value):.2f}"
    except (TypeError, ValueError):
        return ""


def _currency(db: Session, tenant_id: int) -> str:
    from app.models import Tenant

    return db.scalar(select(Tenant.finance_currency).where(Tenant.id == tenant_id)) or "CHF"


def _todo_subject(db: Session, tenant_id: int, subject_id: int | None, payload: dict) -> Subject | None:
    from app.models import ProtocolTodo

    todo = db.get(ProtocolTodo, subject_id) if subject_id else None
    if todo is None or todo.tenant_id != tenant_id:
        return None
    params = {"due": payload["due"]} if payload.get("due") else {}
    return Subject("todo", str(todo.public_id), _short(todo.task), params)


def _fine_subject(db: Session, tenant_id: int, subject_id: int | None, payload: dict) -> Subject | None:
    from app.models import AttendanceFine, Protocol, TodoFine

    if not subject_id:
        return None
    currency = _currency(db, tenant_id)
    if payload.get("type") == "todo":
        fine = db.get(TodoFine, subject_id)
        if fine is None or fine.tenant_id != tenant_id:
            return None
        return Subject("fine", str(fine.public_id), _short(fine.task_snapshot), {"amount": _amount(fine.amount), "currency": currency, "fine": "todo"})
    fine = db.get(AttendanceFine, subject_id)
    protocol = db.get(Protocol, fine.protocol_id) if fine is not None else None
    if fine is None or protocol is None or protocol.tenant_id != tenant_id:
        return None
    subject = Subject("fine", str(fine.public_id), _short(protocol.title or protocol.protocol_number), {
        "amount": _amount(fine.amount), "currency": currency, "fine": fine.fine_type, "date": protocol.protocol_date.isoformat(),
    })
    if payload.get("neutral"):
        # Sitzung, die die gebüsste Person nicht lesen darf (Lesekreis, Stufe): neutral (K3-O2,
        # beim Abschluss bestimmt, notifications/fines.on_protocol_closed)
        from app.services.notification_classification import neutral_params

        subject.title = ""
        subject.params = neutral_params("fine", subject.params)
    return subject


def _assignment_subject(db: Session, tenant_id: int, subject_id: int | None, payload: dict) -> Subject | None:
    from app.models import SubmissionAssignment

    assignment = db.get(SubmissionAssignment, subject_id) if subject_id else None
    if assignment is None or assignment.tenant_id != tenant_id:
        return None
    # Bewusst ohne Element-Bezeichnung und ohne Person: das Element kann einen Namen tragen
    return Subject("submission_assignment", str(assignment.public_id), _short(assignment.title), {"files": int(payload.get("files") or 0)})


def _uuid_ref(payload: dict, key: str) -> str | None:
    try:
        return str(uuid.UUID(str(payload.get(key))))
    except ValueError:
        return None


def _export_subject(db: Session, tenant_id: int, subject_id: int | None, payload: dict) -> Subject | None:
    ref = _uuid_ref(payload, "export_id")
    return Subject("export", ref) if ref else None


def _import_subject(db: Session, tenant_id: int, subject_id: int | None, payload: dict) -> Subject | None:
    from app.models.import_entities import ImportJob

    ref = _uuid_ref(payload, "job_id")
    job = db.get(ImportJob, uuid.UUID(ref)) if ref else None
    if job is None or job.tenant_id != tenant_id:
        return None
    return Subject("import_job", ref, "", {"provider": job.source})


def _integration_subject(db: Session, tenant_id: int, subject_id: int | None, payload: dict) -> Subject | None:
    from app.models.connection_entities import IntegrationConnection

    ref = _uuid_ref(payload, "connection_id")
    connection = db.get(IntegrationConnection, uuid.UUID(ref)) if ref else None
    if connection is None or connection.tenant_id != tenant_id:
        return None
    return Subject("integration", ref, _short(connection.display_name), {"provider": connection.provider})


def _claude_subject(db: Session, tenant_id: int, subject_id: int | None, payload: dict) -> Subject | None:
    from app.models.claude_access_entities import ClaudeConnection

    connection = db.get(ClaudeConnection, subject_id) if subject_id else None
    if connection is None or connection.tenant_id != tenant_id:
        return None
    params = {key: str(payload[key]) for key in ("expires_at", "reason", "limit", "day") if payload.get(key)}
    return Subject("claude_connection", str(connection.public_id), _short(connection.name), params)


def _dpa_subject(db: Session, tenant_id: int, subject_id: int | None, payload: dict) -> Subject | None:
    from app.models.legal_entities import DpaVersion

    ref = _uuid_ref(payload, "version_id")
    version = db.scalar(select(DpaVersion).where(DpaVersion.public_id == uuid.UUID(ref))) if ref else None
    if version is None:
        return None
    return Subject("dpa", ref, "", {"version": version.version})


def _charge_subject(db: Session, tenant_id: int, subject_id: int | None, payload: dict) -> Subject | None:
    from app.models import TenantCharge

    ref = _uuid_ref(payload, "charge_id")
    charge = db.get(TenantCharge, uuid.UUID(ref)) if ref else None
    if charge is None or charge.tenant_id != tenant_id:
        return None
    return Subject("charge", ref, "", {"level": int(payload.get("level") or 1), "amount_rp": int(charge.amount_rp or 0)})


def _self_subject(db: Session, tenant_id: int, subject_id: int | None, payload: dict) -> Subject | None:
    return Subject("account", SELF_REF)


def _notice_subject(db: Session, tenant_id: int, subject_id: int | None, payload: dict) -> Subject | None:
    """Mitteilung ohne eigenes Objekt: jede Veröffentlichung ist ein eigener Eintrag, gelesen wird
    er beim Öffnen in der App selbst. Texte des Betreibers (Mitteilung, Meldung einer Verletzung
    der Datensicherheit) gehen mit, weil die App sie sonst nirgends zeigt."""
    params: dict[str, Any] = {}
    for key, limit in (("subject", 200), ("message", 4000), ("reference", 80)):
        if isinstance(payload.get(key), str) and payload[key].strip():
            params[key] = payload[key].strip()[:limit]
    if isinstance(payload.get("open"), int):
        params["open"] = payload["open"]
    return Subject("notice", str(uuid.uuid4()), _short(params.get("subject")), params)


def _nonprofit_subject(db: Session, tenant_id: int, subject_id: int | None, payload: dict) -> Subject | None:
    """hocX Nonprofit: ein Eintrag je Mandant (Reiter «Nonprofit»); Ablaufdatum als ``due``."""
    params: dict[str, Any] = {}
    raw = payload.get("expires_at")
    if isinstance(raw, str):
        try:
            params["due"] = datetime.fromisoformat(raw).astimezone(ZoneInfo("Europe/Zurich")).date().isoformat()
        except ValueError:
            pass
    return Subject("nonprofit", "tenant", "", params)


def _storage_subject(db: Session, tenant_id: int, subject_id: int | None, payload: dict) -> Subject | None:
    return Subject("storage", "tenant", "", {key: int(payload[key]) for key in ("percent", "level") if isinstance(payload.get(key), int)})


def _package_request_subject(db: Session, tenant_id: int, subject_id: int | None, payload: dict) -> Subject | None:
    """Paket-Anfrage gebucht/abgelehnt (1.17 B2): ein Eintrag je Art (Reiter in Abo & Nutzung)."""
    area = payload.get("area")
    if area not in ("assistant", "storage"):
        return None
    quantity = payload.get("quantity")
    return Subject("package_request", area, _short(str(payload.get("package") or "")),
                   {"quantity": int(quantity)} if isinstance(quantity, int) else {})


def _hitobito_events_subject(db: Session, tenant_id: int, subject_id: int | None, payload: dict) -> Subject | None:
    """Neue Anlässe aus hitobito: ein Eintrag je Verbindung, Zahl der neuen Anlässe (keine Titel)."""
    from app.models.connection_entities import IntegrationConnection

    ref = _uuid_ref(payload, "connection_id")
    connection = db.get(IntegrationConnection, uuid.UUID(ref)) if ref else None
    if connection is None or connection.tenant_id != tenant_id:
        return None
    count = payload.get("count") if isinstance(payload.get("count"), int) else 0
    from app.services.connections.hitobito import instances

    # source: Name der Datenbank (MiData, jubla.db, cevi.db bzw. Verbindungsname) für «Neuer Anlass aus {source}»
    source = _short(instances.display_name(connection.instance_host, connection.display_name))
    return Subject("hitobito_events", ref, _short(connection.display_name), {"new": int(count), "source": source})


def _circle_subject(db: Session, tenant_id: int, subject_id: int | None, payload: dict) -> Subject | None:
    """Lesekreis aus einer Liste geändert (1.16, L1): ein Eintrag je Kreis, Zahlen ohne Namen."""
    from app.models import Circle

    circle = db.get(Circle, subject_id) if subject_id else None
    if circle is None or circle.tenant_id != tenant_id:
        return None
    params = {key: int(payload[key]) for key in ("added", "removed", "renamed") if isinstance(payload.get(key), int)}
    return Subject("circle", str(circle.public_id), _short(circle.name), params)
def _event_subject(db: Session, tenant_id: int, subject_id: int | None, payload: dict) -> Subject | None:
    """Anwesenheit pro Termin (1.16): ein Eintrag je Termin, nur Titel und Datum (nie ein Grund)."""
    from app.models import Event

    event = db.get(Event, subject_id) if subject_id else None
    if event is None or event.tenant_id != tenant_id:
        return None
    from app.services.event_labels import mail_shows_details

    if not mail_shows_details(event):
        # Vertraulicher Termin (K6): keine Kopie von Titel/Datum im Postfach, nur der Verweis
        neutral: dict[str, Any] = {"confidential": "yes"}
        if isinstance(payload.get("late"), bool):
            neutral["late"] = "yes" if payload["late"] else "no"
        return Subject("event", str(event.public_id), "", neutral)
    params: dict[str, Any] = {"due": event.event_date.isoformat()}
    if isinstance(payload.get("late"), bool):
        params["late"] = "yes" if payload["late"] else "no"
    return Subject("event", str(event.public_id), _short(event.title), params)


def _protocol_subject(db: Session, tenant_id: int, subject_id: int | None, payload: dict) -> Subject | None:
    """Veröffentlichung eines Protokolls zurückgezogen (1.16, K9-Zusatz): Titel des Protokolls, ab
    Inhaltsstufe über «intern» neutral (K7: ``neutral_subject`` mit der Stufe des Protokolls inkl.
    Inhaltsstufe, hier zusätzlich die beim Zurückziehen festgestellte Stufe)."""
    from app.models.entities import Protocol
    from app.services import notification_classification

    protocol = db.get(Protocol, subject_id) if subject_id else None
    if protocol is None or protocol.tenant_id != tenant_id:
        return None
    level = payload.get("level") if isinstance(payload.get("level"), int) else 2
    # Aktuelle Stufe des Protokolls (inkl. Inhaltsstufe) zählt ebenso - das Höhere gilt
    current = notification_classification.protocol_levels(db, tenant_id, [protocol.id]).get(str(protocol.id))
    level = max(level, 2 if current is None else current)
    if not notification_classification.shows_details(level):
        return Subject("protocol", str(protocol.public_id), "", dict(notification_classification.NEUTRAL_PARAMS))
    return Subject("protocol", str(protocol.public_id), _short(protocol.title or protocol.protocol_number or ""), {})


def _publication_subject(db: Session, tenant_id: int, subject_id: int | None, payload: dict) -> Subject | None:
    """Veröffentlichungen zurückgezogen (1.17, K9-O1, nächtliche Prüfung): nur die Zahl, keine
    Namen von Dateien oder Alben (ihr Zusammenhang kann vertraulich sein). Ein Eintrag je Person,
    weitere Läufe zählen hoch, solange er offen ist."""
    count = payload.get("count") if isinstance(payload.get("count"), int) else 0
    return Subject("publication", "withdrawn", "", {"withdrawn": int(count)})


_RESOLVERS = {
    "todo.assigned": _todo_subject,
    "todo.due_soon": _todo_subject,
    "todo.overdue": _todo_subject,
    "todo.reminder_manual": _todo_subject,
    "todo.submission_done": _todo_subject,
    "fine.upcoming": _todo_subject,
    "fine.issued": _fine_subject,
    "submission.withdrawn": _assignment_subject,
    "export.ready": _export_subject,
    "export.failed": _export_subject,
    "cloud_import.needs_reauth": _import_subject,
    "cloud_import.done": _import_subject,
    "cloud_import.failed": _import_subject,
    "integration.paused": _integration_subject,
    "platform.dpa_published": _dpa_subject,
    "platform.charge_reminder": _charge_subject,
    "platform.nonprofit_lapsed": _nonprofit_subject,
    "platform.nonprofit_expiring": _nonprofit_subject,
    "storage.threshold": _storage_subject,
    "platform.package_booked": _package_request_subject,
    "platform.package_rejected": _package_request_subject,
    "hitobito.events_new": _hitobito_events_subject,
    "event.rescheduled": _event_subject,
    "event.declined": _event_subject,
    "circle.members_changed": _circle_subject,
    "circle.sync_held": _circle_subject,
    "protocol.unpublished": _protocol_subject,
    "publication.withdrawn": _publication_subject,
    # Roadmap D (1.19): Erinnerung/Einladung je Termin, Protokoll-Versand, neue Abgaben (Zahl je Abgabe)
    "event.reminder": _event_subject,
    "event.invitation": _event_subject,
    "protocol.sent": _protocol_subject,
    "submission.received": _assignment_subject,
}
for _kind in KINDS:
    if _kind.startswith("security."):
        _RESOLVERS.setdefault(_kind, _self_subject)
    elif _kind.startswith("claude."):
        _RESOLVERS.setdefault(_kind, _claude_subject)
# Vorfall-Hinweis, Unterauftragsbearbeiter, Datenschutzverletzung, Mitteilung und jede künftige Art
# ohne eigenen Eintrag oben (z. B. setup.reminder): Mitteilung ohne Objekt
_RESOLVERS["security.incident_notice"] = _notice_subject


def _approval_subject(db: Session, tenant_id: int, subject_id: int | None, payload: dict) -> Subject | None:
    """Anfrage mit Entscheid (1.20 K12): nur Art, Betrag und Status - nie der Freitext des Antrags."""
    from app.models import ApprovalRequest

    request = db.get(ApprovalRequest, subject_id) if subject_id else None
    if request is None or request.tenant_id != tenant_id:
        return None
    params: dict[str, Any] = {"type": request.kind, "status": str(payload.get("status") or request.status)}
    if request.amount_rappen is not None:
        params["amount_rp"] = int(request.amount_rappen)
    return Subject("approval", str(request.public_id), "", params)


def _supplier_invoice_subject(db: Session, tenant_id: int, subject_id: int | None, payload: dict) -> Subject | None:
    from app.models.supplier_invoice_entities import SupplierInvoice

    invoice = db.get(SupplierInvoice, subject_id) if subject_id else None
    if invoice is None or invoice.tenant_id != tenant_id:
        return None
    return Subject("supplier_invoice", str(invoice.public_id), _short(invoice.number), {"amount_rp": int(invoice.total_rappen or 0)})


_RESOLVERS.update({
    "approval.requested": _approval_subject,
    "approval.reminder": _approval_subject,
    "approval.decided": _approval_subject,
    "approval.supplier_invoice": _supplier_invoice_subject,
    "expense.paid": _approval_subject,
})


def resolve(db: Session, kind: str, tenant_id: int, subject_id: int | None, payload: dict | None) -> Subject | None:
    return _RESOLVERS.get(kind, _notice_subject)(db, tenant_id, subject_id, payload or {})


def _eligible(db: Session, kind: str, tenant_id: int, recipient_ids: list[int]) -> list[int]:
    """Konto im Mandanten, aktiv, nicht ausgetreten, mit Login; Kanal «In hocX» nicht abgeschaltet;
    Recht der Kategorie vorhanden."""
    from app.services.todo_fine_service import today

    category = KINDS[kind].category
    people = db.execute(
        select(Participant.id).where(
            Participant.id.in_(recipient_ids), Participant.tenant_id == tenant_id, Participant.is_active.is_(True),
            Participant.login_enabled.is_(True), or_(Participant.left_at.is_(None), Participant.left_at >= today()),
        )
    ).scalars().all()
    if not people:
        return []
    off = set(db.scalars(select(NotificationPreference.user_id).where(
        NotificationPreference.user_id.in_(people), NotificationPreference.category == category, NotificationPreference.app_enabled.is_(False),
    )).all())
    allowed = [person for person in people if person not in off]
    permission = CATEGORIES[category].permission
    if permission and allowed:
        from app.core.security import load_role_permissions

        allowed = [person for person in allowed if permission in load_role_permissions(db, person)[0]]
    return allowed


def eligible(db: Session, kind: str, tenant_id: int, recipient_ids: list[int]) -> list[int]:
    """Öffentlicher Zugang zu ``_eligible``: wer einen App-Eintrag dieser Art bekäme (z. B. Kanal-Anzeige
    im Popover «Erinnerung senden», todo_reminder_service.channels_for)."""
    return _eligible(db, kind, tenant_id, recipient_ids)


def add(db: Session, *, kind: str, tenant_id: int, recipient_ids: Iterable[int], subject_id: int | None, payload: dict | None) -> int:
    """App-Einträge zu einer Veröffentlichung (ohne Commit, in der Transaktion des Fachcodes). Ein
    Fehler hier darf die fachliche Aktion nie verhindern: Savepoint, Fehlerprotokoll, weiter."""
    spec = KINDS.get(kind)
    ids = [rid for rid in dict.fromkeys(recipient_ids) if rid is not None]
    if spec is None or not spec.inbox or not ids:
        return 0
    savepoint = db.begin_nested()
    try:
        created = _write(db, kind=kind, category=spec.category, tenant_id=tenant_id, ids=ids, subject_id=subject_id, payload=payload)
        savepoint.commit()
        return created
    except Exception as exc:  # noqa: BLE001 - App-Eintrag ist Zusatz, die Mail und die Aktion bleiben
        if savepoint.is_active:
            savepoint.rollback()
        _logger.exception("App-Benachrichtigung %s nicht angelegt", kind)
        from app.core.db import system_session
        from app.core.error_log import record_system_error

        with system_session("inbox:error") as error_db:
            record_system_error(error_db, exc=exc, tenant_id=tenant_id)
        return 0


def _write(db: Session, *, kind: str, category: str, tenant_id: int, ids: list[int], subject_id: int | None, payload: dict | None) -> int:
    recipients = _eligible(db, kind, tenant_id, ids)
    subject = resolve(db, kind, tenant_id, subject_id, payload) if recipients else None
    if subject is None:
        return 0
    # Klassifizierung (K7): zu Objekten ab «vertraulich» keine Kopie von Titel/Inhalt
    from app.services import notification_classification as classification

    subject = classification.neutral_subject(db, tenant_id, subject)
    bundle = f"{BUNDLE_OVERRIDES.get(kind, kind)}:{subject.type}:{subject.ref}"
    now = _now()
    for recipient_id in recipients:
        statement = insert(InboxItem).values(
            tenant_id=tenant_id, user_id=recipient_id, category=category, kind=kind, subject_type=subject.type,
            subject_ref=subject.ref, bundle_key=bundle, title=subject.title, params=subject.params, event_count=1,
            created_at=now, updated_at=now,
        )
        statement = statement.on_conflict_do_update(
            index_elements=[InboxItem.user_id, InboxItem.bundle_key],
            index_where=and_(InboxItem.read_at.is_(None), InboxItem.resolved_at.is_(None)),
            set_={
                "kind": statement.excluded.kind, "title": statement.excluded.title, "params": statement.excluded.params,
                "event_count": InboxItem.event_count + 1, "updated_at": now,
            },
        )
        db.execute(statement)
    return len(recipients)


# ── Gelesen / erledigt ──────────────────────────────────────────────────────


def _open():
    return and_(InboxItem.read_at.is_(None), InboxItem.resolved_at.is_(None))


def mark_subject_read(db: Session, *, user_id: int, tenant_id: int, subject_type: str, subject_ref: str | uuid.UUID) -> int:
    """Alle offenen Einträge der Person zu diesem Subjekt gelesen (ohne Commit)."""
    result = db.execute(
        update(InboxItem)
        .where(
            InboxItem.user_id == user_id, InboxItem.tenant_id == tenant_id, InboxItem.subject_type == subject_type,
            InboxItem.subject_ref == str(subject_ref), _open(),
        )
        .values(read_at=_now())
    )
    return result.rowcount or 0


def resolve_subject(
    db: Session, *, tenant_id: int, subject_type: str, subject_ref: str | uuid.UUID, actor_user_id: int | None = None,
    kinds: Iterable[str] | None = None,
) -> int:
    """Subjekt gegenstandslos (erledigt, gelöscht, storniert): offene Einträge aller Personen als
    erledigt markieren; die handelnde Person hat es selbst getan - bei ihr gilt es als gelesen.
    ``kinds``: nur diese Arten (z. B. bleibt «Abgabe eingegangen» stehen, wenn die Pendenz
    dadurch erledigt wurde). Ohne Commit."""
    conditions = [InboxItem.tenant_id == tenant_id, InboxItem.subject_type == subject_type, InboxItem.subject_ref == str(subject_ref), _open()]
    if kinds is not None:
        conditions.append(InboxItem.kind.in_(list(kinds)))
    now = _now()
    count = 0
    if actor_user_id is not None:
        count += db.execute(update(InboxItem).where(*conditions, InboxItem.user_id == actor_user_id).values(read_at=now)).rowcount or 0
        conditions.append(InboxItem.user_id != actor_user_id)
    count += db.execute(update(InboxItem).where(*conditions).values(resolved_at=now)).rowcount or 0
    return count


# Arten, die eine offene Pendenz voraussetzen (erledigt/abgebrochen → gegenstandslos)
TODO_OPEN_KINDS = ("todo.assigned", "todo.due_soon", "todo.overdue", "todo.reminder_manual", "fine.upcoming")


def on_todo_closed(db: Session, todo, *, actor_user_id: int | None) -> int:
    """Pendenz erledigt/abgebrochen: die Person, die das getan hat, hat sie gelesen; bei den übrigen
    sind Zuweisung und Erinnerungen erledigt (ohne Commit)."""
    return resolve_subject(
        db, tenant_id=todo.tenant_id, subject_type="todo", subject_ref=todo.public_id, actor_user_id=actor_user_id, kinds=TODO_OPEN_KINDS,
    )


def on_todo_unassigned(db: Session, todo, participant_ids: Iterable[int]) -> int:
    """Nicht mehr verantwortlich: Zuweisung/Erinnerungen dieser Personen erledigt."""
    ids = [pid for pid in participant_ids if pid is not None]
    if not ids:
        return 0
    return db.execute(
        update(InboxItem)
        .where(
            InboxItem.tenant_id == todo.tenant_id, InboxItem.subject_type == "todo", InboxItem.subject_ref == str(todo.public_id),
            InboxItem.user_id.in_(ids), InboxItem.kind.in_(TODO_OPEN_KINDS), _open(),
        )
        .values(resolved_at=_now())
    ).rowcount or 0


# ── Speicher (Erweiterungspunkt für die Messung «Speicherverbrauch» 1.11) ────────────────────

STORAGE_LEVELS = (95, 80)


def storage_threshold(db: Session, *, tenant_id: int, percent: int, recipient_ids: list[int], month: str) -> int:
    """Speicher des Vereins zu ``percent`` % belegt: ab 80 % bzw. 95 % einmal je Stufe und Monat an
    die Vereins-Admins (``recipient_ids``, z. B. ``platform.settings_managers_by_tenant``). Ohne
    Commit. Die Messung ruft das auf; hier nur Stufe und Veröffentlichung."""
    from app.notifications import publish

    level = next((step for step in STORAGE_LEVELS if percent >= step), None)
    if level is None or not recipient_ids:
        return 0
    return publish(
        db, kind="storage.threshold", tenant_id=tenant_id, recipient_ids=recipient_ids,
        payload={"percent": int(percent), "level": level}, dedupe=f"{tenant_id}:{month}:{level}",
    )


# ── Abfragen für die Routen ─────────────────────────────────────────────────


def visible_categories(user) -> list[str]:
    """Kategorien, deren Einträge die Person sieht: Recht der Kategorie noch vorhanden. Bussen
    nur, solange sie wirksam sind (Abo und Organisationsschalter, core/fines_switch.py): bei
    «aus» verschwinden die Einträge, nach dem Wiedereinschalten sind sie wieder da."""
    return sorted(
        key for key in INBOX_CATEGORIES
        if (CATEGORIES[key].permission is None or user.can(CATEGORIES[key].permission))
        and (key != "fines" or user.has_feature(F.FINES, write=False))
    )


def _scope(user):
    return and_(
        InboxItem.user_id == user.user_id, InboxItem.tenant_id == user.current_tenant_id,
        InboxItem.category.in_(visible_categories(user)), InboxItem.created_at >= _now() - RETENTION,
    )


def unread_count(db: Session, user) -> int:
    return int(db.scalar(select(func.count()).select_from(InboxItem).where(_scope(user), _open())) or 0)


def unread_by_category(db: Session, user) -> dict[str, int]:
    rows = db.execute(select(InboxItem.category, func.count()).where(_scope(user), _open()).group_by(InboxItem.category)).all()
    return {category: int(count) for category, count in rows}


def list_items(db: Session, user, *, unread_only: bool, categories: list[str] | None, limit: int, before: uuid.UUID | None) -> list[InboxItem]:
    query = select(InboxItem).where(_scope(user))
    if unread_only:
        query = query.where(_open())
    if categories:
        query = query.where(InboxItem.category.in_(categories))
    if before is not None:
        anchor = db.execute(
            select(InboxItem.updated_at, InboxItem.id).where(_scope(user), InboxItem.public_id == before)
        ).first()
        if anchor is not None:
            query = query.where(or_(InboxItem.updated_at < anchor.updated_at, and_(InboxItem.updated_at == anchor.updated_at, InboxItem.id < anchor.id)))
    return list(db.scalars(query.order_by(InboxItem.updated_at.desc(), InboxItem.id.desc()).limit(limit)).all())


def presented(db: Session, items: list[InboxItem]) -> dict[int, tuple[str, dict]]:
    """Titel und Parameter je Eintrag für die Antwort: Stufe des Objekts beim Lesen geprüft
    (K7, ``classification.mask_for_read``) - eine ältere Kopie mit Inhalt geht nie hinaus. Ohne
    Schreiben (GET)."""
    from app.notifications import approvals
    from app.services import notification_classification as classification

    return approvals.mask_for_reader(db, items, classification.mask_for_read(db, items))


def get_item(db: Session, user, public_id: uuid.UUID) -> InboxItem | None:
    return db.scalar(select(InboxItem).where(_scope(user), InboxItem.public_id == public_id))


def set_read(db: Session, item: InboxItem, read: bool) -> None:
    """Von Hand gelesen/ungelesen. Ein wieder ungelesener Eintrag verdrängt einen jüngeren offenen
    Eintrag gleicher Bündelung nicht: dann bleibt er gelesen (Eindeutigkeit der Bündelung)."""
    if read:
        if item.read_at is None:
            item.read_at = _now()
        return
    if item.read_at is None or item.resolved_at is not None:
        return
    clash = db.scalar(select(InboxItem.id).where(
        InboxItem.user_id == item.user_id, InboxItem.bundle_key == item.bundle_key, InboxItem.id != item.id, _open(),
    ))
    if clash is None:
        item.read_at = None


def read_all(db: Session, user, categories: list[str] | None) -> int:
    query = update(InboxItem).where(_scope(user), _open())
    if categories:
        query = query.where(InboxItem.category.in_(categories))
    return db.execute(query.values(read_at=_now())).rowcount or 0


# ── Job inbox_maintenance ─────────────────────────────────────────────────────

# Offene Einträge, deren Subjekt gegenstandslos ist (Subjekttyp → Bedingung «noch aktuell»).
# Feste SQL-Ausdrücke ohne Werte; der Vergleich läuft über den Text der public_id/ID.
_STILL_CURRENT = {
    "todo": """EXISTS (SELECT 1 FROM protocol_todo t JOIN todo_status s ON s.id = t.todo_status_id
                       WHERE t.public_id::text = i.subject_ref AND t.tenant_id = i.tenant_id AND NOT t.pending_delete
                         AND (i.kind = 'todo.submission_done' OR s.code IN ('open', 'in_progress')))""",
    "fine": """(EXISTS (SELECT 1 FROM attendance_fine f JOIN protocol p ON p.id = f.protocol_id
                        WHERE f.public_id::text = i.subject_ref AND p.tenant_id = i.tenant_id AND f.status = 'pending')
                OR EXISTS (SELECT 1 FROM todo_fine f WHERE f.public_id::text = i.subject_ref AND f.tenant_id = i.tenant_id AND f.status = 'pending'))""",
    "submission_assignment": """EXISTS (SELECT 1 FROM submission_assignment a WHERE a.public_id::text = i.subject_ref AND a.tenant_id = i.tenant_id)""",
    "export": """EXISTS (SELECT 1 FROM tenant_data_export e WHERE e.id::text = i.subject_ref AND e.tenant_id = i.tenant_id
                         AND (i.kind <> 'export.ready' OR e.status = 'done'))""",
    "import_job": """EXISTS (SELECT 1 FROM import_job j WHERE j.id::text = i.subject_ref AND j.tenant_id = i.tenant_id)""",
    "integration": """EXISTS (SELECT 1 FROM integration_connection c WHERE c.id::text = i.subject_ref AND c.tenant_id = i.tenant_id
                              AND c.status IN ('needs_reauth', 'error'))""",
    "claude_connection": """EXISTS (SELECT 1 FROM claude_connection c WHERE c.public_id::text = i.subject_ref AND c.tenant_id = i.tenant_id)""",
    "dpa": """NOT EXISTS (SELECT 1 FROM tenant_dpa_acceptance a JOIN dpa_version v ON v.id = a.dpa_version_id
                          WHERE v.public_id::text = i.subject_ref AND a.tenant_id = i.tenant_id)""",
    "hitobito_events": """EXISTS (SELECT 1 FROM hitobito_event_link l WHERE l.connection_id::text = i.subject_ref AND l.tenant_id = i.tenant_id
                                 AND l.state = 'pending')""",
    "charge": """EXISTS (SELECT 1 FROM tenant_charge c WHERE c.id::text = i.subject_ref AND c.tenant_id = i.tenant_id AND c.status = 'open')""",
    # Anfragen mit Entscheid (1.20 K12): «zu entscheiden» nur, solange offen; Entscheid-Meldungen bleiben
    "approval": """(i.kind NOT IN ('approval.requested', 'approval.reminder')
                    OR EXISTS (SELECT 1 FROM approval_request r WHERE r.public_id::text = i.subject_ref AND r.tenant_id = i.tenant_id
                               AND r.status = 'open'))""",
    "supplier_invoice": """EXISTS (SELECT 1 FROM supplier_invoice s WHERE s.public_id::text = i.subject_ref AND s.tenant_id = i.tenant_id
                                  AND s.status IN ('open', 'partially_paid') AND s.approved_at IS NULL)""",
}


def sweep(db: Session) -> dict[str, int]:
    """Ein Lauf: Einträge älter als 90 Tage löschen, gegenstandslose offene Einträge erledigen."""
    counts = {"deleted": db.execute(delete(InboxItem).where(InboxItem.created_at < _now() - RETENTION)).rowcount or 0}
    resolved = 0
    for subject_type, condition in _STILL_CURRENT.items():
        statement = f"UPDATE inbox_item i SET resolved_at = now() WHERE i.subject_type = :subject_type AND i.read_at IS NULL AND i.resolved_at IS NULL AND NOT ({condition})"  # sql-ok: feste Bedingungen aus _STILL_CURRENT, Werte gebunden
        resolved += db.execute(text(statement), {"subject_type": subject_type}).rowcount or 0
    counts["resolved"] = resolved
    db.commit()
    return counts
