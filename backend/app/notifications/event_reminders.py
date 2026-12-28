"""Erinnerungen an Sitzungen und Termine (1.19, Roadmap D2; Entscheide R5-R8).

- Organisation: ``tenant.event_reminder_config`` = an/aus und bis zu drei Zeitpunkte in Tagen vor dem
  Termin (Vorgabe «2 Tage vorher»), nach dem Update aus (R7). Termin: ``event.reminders_off`` (R8).
- Loop ``event_reminders`` (job-worker, alle 30 min, eigene Lock-ID): ab 07:00 Ortszeit für Termine am
  Tag «heute + N» mit Anwesenheit; je Termin, Abstand und Zeitpunkt genau einmal (``dedupe``) -
  Verschieben erinnert neu. Erinnert werden alle Eingeladenen ausser Abgemeldeten (R6, fest).
- Nie für abgesagte Termine, abgeschlossene Anwesenheit, «nicht mehr eingeladen» oder einen Termin,
  der erst nach 07:00 des Erinnerungstags angelegt wurde (keine nachträgliche Erinnerung).
- Beim Versand prüft ``events.reminder_items_for`` alles neu; vertrauliche Termine nur neutral (K6/K7).
- «An wen» (``audience``, 1.19 Ausbau): ``invited`` = alle Eingeladenen ausser Abgemeldeten (Vorgabe,
  = bisheriges Verhalten R6), ``unanswered`` = nur wer noch nicht geantwortet hat, ``accepted`` = nur
  Angemeldete. Abgemeldete und abgesagte Termine nie.
- Auflösung, was gilt: Termin (``reminders_off``) > Sitzungsvorlage bzw. Terminart (Tag) > Organisation.
  Vorlage (``template.reminder_config``) und Tag-Eintrag (``tag_config_json[tag]["reminder"]``) haben
  eigene Zeitpunkte und optional eigenes «An wen»; leer = Vorgabe der Organisation. Der Schalter der
  Organisation bleibt der Hauptschalter (aus = nirgends Erinnerungen, R7).
- Eine Ruhezeit gibt es bewusst nicht: der Versand liegt fest um 07:00, sie hätte keine Wirkung.
"""
from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.swiss_date import SWISS_TZ, swiss_datetime
from app.core.tenant_scope import tenant_scope
from app.models import Event, EventAttendance, Tenant
from app.notifications import publish

REMINDER_HOUR = 7
MAX_TIMES = 3
MAX_DAYS = 30
DEFAULT_DAYS = (2,)
AUDIENCES = ("invited", "unanswered", "accepted")
DEFAULT_AUDIENCE = "invited"


def normalize_days(values: Any) -> list[int]:
    """Gültige Zeitpunkte: ganze Tage 1-30, ohne Doppel, absteigend, höchstens drei."""
    days = sorted({int(value) for value in (values or []) if isinstance(value, int) and not isinstance(value, bool) and 1 <= value <= MAX_DAYS}, reverse=True)
    return days[:MAX_TIMES] or list(DEFAULT_DAYS)


def normalize_audience(value: Any, default: str = DEFAULT_AUDIENCE) -> str:
    return value if isinstance(value, str) and value in AUDIENCES else default


def config_of(tenant: Tenant | None) -> dict:
    raw = (tenant.event_reminder_config if tenant is not None else None) or {}
    return {"enabled": bool(raw.get("enabled")), "days": normalize_days(raw.get("days")), "audience": normalize_audience(raw.get("audience"))}


def clean_days(days: list[int]) -> list[int]:
    """Ein bis drei Zeitpunkte zwischen 1 und 30 Tagen, absteigend (ValueError sonst). Nur ganze Zahlen: die
    Terminart liefert ein freies JSON (``tag_config``) - None/Listen/Wahrheitswerte/Brüche wären sonst ein
    TypeError (500) bzw. still «1 Tag»."""
    if not isinstance(days, list) or any(type(day) is not int for day in days):
        raise ValueError("Ein bis drei Zeitpunkte zwischen 1 und 30 Tagen")
    clean = sorted(set(days), reverse=True)
    if not clean or len(clean) > MAX_TIMES or any(day < 1 or day > MAX_DAYS for day in clean):
        raise ValueError("Ein bis drei Zeitpunkte zwischen 1 und 30 Tagen")
    return clean


def write_config(tenant: Tenant, *, enabled: bool, days: list[int], audience: str = DEFAULT_AUDIENCE) -> dict:
    """Speichern (ValueError bei ungültigen Tagen, damit das Formular eine Meldung zeigt)."""
    if audience not in AUDIENCES:
        raise ValueError("Unbekannte Auswahl «An wen»")
    tenant.event_reminder_config = {"enabled": bool(enabled), "days": clean_days(days), "audience": audience}
    return config_of(tenant)


def override_of(raw: Any) -> dict | None:
    """Eigene Zeitpunkte einer Vorlage/Terminart (``{"days": [...], "audience": ...}``) oder None =
    Vorgabe der Organisation. Ungültiges zählt als nicht gesetzt (fail-closed Richtung Vorgabe)."""
    if not isinstance(raw, dict) or not isinstance(raw.get("days"), list):
        return None
    days = [value for value in raw["days"] if isinstance(value, int) and not isinstance(value, bool) and 1 <= value <= MAX_DAYS]
    if not days:
        return None
    audience = raw.get("audience")
    return {"days": normalize_days(days), "audience": audience if isinstance(audience, str) and audience in AUDIENCES else None}


def write_override(days: list[int], audience: str | None) -> dict:
    """Prüft und baut den Eintrag für Vorlage/Terminart (ValueError bei Ungültigem)."""
    if audience is not None and audience not in AUDIENCES:
        raise ValueError("Unbekannte Auswahl «An wen»")
    return {"days": clean_days(days), "audience": audience}


def event_override(db: Session, event: Event) -> tuple[str, dict] | None:
    """Eigene Zeitpunkte, die für den Termin gelten: Vorlage des (ersten) Protokolls, sonst die Terminart
    (Tag) - wie bei den Anwesenheits-Vorgaben (``event_attendance_service.defaults_for``)."""
    from app.models import Protocol, Template
    from app.services import event_attendance_service

    protocol = db.scalars(select(Protocol).where(Protocol.tenant_id == event.tenant_id, Protocol.event_id == event.id).order_by(Protocol.id)).first()
    if protocol is not None:
        template = db.get(Template, protocol.template_id)
        if template is not None:
            found = override_of(template.reminder_config)
            return ("template", found) if found else None
    entry = event_attendance_service._tag_entry(db, event)
    found = override_of(entry.get("reminder")) if entry else None
    return ("tag", found) if found else None


def effective_for(db: Session, tenant: Tenant | None, event: Event) -> dict:
    """Was für den Termin gilt: ``enabled`` (Organisation), ``days``, ``audience`` und ``source``
    (``org`` | ``template`` | ``tag``). Der Schalter am Termin steht in ``eligible_event``."""
    config = config_of(tenant)
    found = event_override(db, event)
    if found is None:
        return {**config, "source": "org"}
    source, override = found
    return {"enabled": config["enabled"], "days": override["days"], "audience": override["audience"] or config["audience"], "source": source}


def eligible_event(event: Event) -> bool:
    return bool(event.attendance_enabled) and not event.is_cancelled and not event.reminders_off and event.attendance_closed_at is None


def wants(rsvp: str | None, audience: str) -> bool:
    """Gehört eine Person mit dieser Rückmeldung zum Kreis «An wen»? Abgemeldete nie."""
    if rsvp == "declined":
        return False
    if audience == "unanswered":
        return rsvp is None
    if audience == "accepted":
        return rsvp == "accepted"
    return True


def recipients(db: Session, event: Event, audience: str = DEFAULT_AUDIENCE) -> list[int]:
    """Eingeladene nach «An wen» (Vorgabe: alle ausser Abgemeldeten, R6); Gäste mit Konto gehören dazu."""
    rows = db.scalars(select(EventAttendance).where(
        EventAttendance.tenant_id == event.tenant_id, EventAttendance.event_id == event.id,
        EventAttendance.no_longer_invited.is_(False), EventAttendance.participant_id.is_not(None),
    )).all()
    return sorted({row.participant_id for row in rows if wants(row.rsvp, audience)})


def dedupe_key(event: Event, days: int) -> str:
    start = event.start_time.strftime("%H:%M") if event.start_time else ""
    return f"{event.id}:{days}:{event.event_date.isoformat()}{start}"


def scan(db: Session, *, now: datetime | None = None) -> dict[str, int]:
    """Ein Lauf des Loops (idempotent). ``now`` für Tests."""
    now = now or datetime.now(UTC)
    if now.tzinfo is None:
        now = now.replace(tzinfo=UTC)
    local = now.astimezone(SWISS_TZ)
    counts = {"events": 0, "notifications": 0}
    if local.hour < REMINDER_HOUR:
        return counts
    today = local.date()
    morning = swiss_datetime(today, REMINDER_HOUR)
    tenants = db.scalars(select(Tenant).where(Tenant.event_reminder_config["enabled"].as_boolean().is_(True))).all()
    for tenant in tenants:
        # Je Mandant gebunden (SECURITY-RULES 1.5): RLS als zweite Sicherung neben den Filtern
        with tenant_scope(db, tenant.id):
            _scan_tenant(db, tenant, today=today, morning=morning, counts=counts)
    db.commit()
    return counts


def _scan_tenant(db: Session, tenant: Tenant, *, today: date, morning: datetime, counts: dict[str, int]) -> None:
    config = config_of(tenant)
    if not config["enabled"]:
        return
    # Kandidaten: Termine in den nächsten 30 Tagen; welche Abstände gelten, hängt je Termin von der
    # Vorlage bzw. Terminart ab (Auflösung Termin > Vorlage/Terminart > Organisation).
    events = db.scalars(select(Event).where(
        Event.tenant_id == tenant.id, Event.event_date > today, Event.event_date <= today + timedelta(days=MAX_DAYS),
        Event.attendance_enabled.is_(True), Event.is_cancelled.is_(False), Event.reminders_off.is_(False),
        Event.attendance_closed_at.is_(None),
    ).order_by(Event.id)).all()
    for event in events:
        # Erst nach dem Erinnerungsmorgen angelegt: keine nachträgliche Erinnerung (Brief 98)
        if event.created_at is not None and event.created_at > morning:
            continue
        effective = effective_for(db, tenant, event)
        days = (event.event_date - today).days
        if days not in effective["days"]:
            continue
        people = recipients(db, event, effective["audience"])
        if not people:
            continue
        counts["events"] += 1
        counts["notifications"] += publish(
            db, kind="event.reminder", tenant_id=tenant.id, recipient_ids=people, subject_id=event.id,
            payload={"days": days, "date": event.event_date.isoformat(), "start": event.start_time.strftime("%H:%M") if event.start_time else ""},
            dedupe=dedupe_key(event, days),
        )


def next_reminder(db: Session, tenant: Tenant | None, event: Event, *, today: date) -> dict:
    """Für Assistent/Termin-Ansicht: Zeitpunkte, «An wen» und nächste Erinnerung (Datum) oder warum keine."""
    effective = effective_for(db, tenant, event)
    base = {"days": effective["days"], "audience": effective["audience"], "source": effective["source"]}
    if not effective["enabled"]:
        return {"state": "org_off", **base, "next": None}
    if event.reminders_off:
        return {"state": "event_off", **base, "next": None}
    if not eligible_event(event):
        return {"state": "none", **base, "next": None}
    upcoming = sorted(event.event_date - timedelta(days=days) for days in effective["days"] if event.event_date - timedelta(days=days) >= today)
    return {"state": "on", **base, "next": upcoming[0].isoformat() if upcoming else None}


def preview(db: Session, tenant: Tenant, *, lang: str, today: date, recipient_name: str, days: int | None = None, scope=None) -> dict:
    """Vorschau der Nachricht für die Einstellungen: dasselbe Rendering wie der echte Versand
    (``events.reminder_item`` + ``render_event_reminder``), keine zweite Vorlage.

    Grundlage ist der nächste Termin mit Anwesenheit (so zeigt die Vorschau auch, dass ein vertraulicher
    Termin neutral bleibt und ohne Knöpfe); ohne solchen ein Beispieltermin. Die Knöpfe «Ich komme» /
    «Ich komme nicht» erscheinen nur, wenn der Link für den Termin erlaubt ist (Schalter, Anwesenheit,
    Stufe) - mit Platzhalter-Adressen: es wird nie ein echter Link angelegt."""
    from app.notifications import dispatch, email_transport, events
    from app.notifications.render import render
    from app.services import event_rsvp_link_service

    query = select(Event).where(
        Event.tenant_id == tenant.id, Event.event_date >= today, Event.attendance_enabled.is_(True), Event.is_cancelled.is_(False),
    )
    if scope is not None:
        query = query.where(scope.clause())  # nur Termine, die die Person selbst sehen darf
    event = db.scalars(query.order_by(Event.event_date, Event.id)).first()
    shown_days = days if days else config_of(tenant)["days"][0]
    config = email_transport.load_config(db)
    base_url = (config.link_base_url if config else None) or "https://hocx.example"
    brand = dispatch.tenant_brand(db, tenant.id, config.link_base_url if config else None)
    if event is not None:
        item = events.reminder_item(event, days=shown_days, open_=True)
        links_allowed = not item.get("confidential") and event_rsvp_link_service.link_available(event)
    else:
        item = {"title": _sample_title(lang), "date": (today + timedelta(days=shown_days)).isoformat(), "start_time": "19:30", "location": "", "days": shown_days, "open": True}
        links_allowed = True
    if links_allowed:
        item["rsvp_links"] = {"yes": f"{base_url}/termin#preview=yes", "no": f"{base_url}/termin#preview=no"}
    rendered = render(
        lang=lang, group="event.reminder", items=[item], recipient_name=recipient_name, tenant_name=brand.name, base_url=base_url, can_login=True, brand=brand,
    )
    return {
        "subject": rendered.subject, "html": rendered.html, "has_links": links_allowed,
        "confidential": bool(item.get("confidential")), "sample": event is None,
    }


def _sample_title(lang: str) -> str:
    from app.documents.strings import text

    return text(lang, "email.eventReminder.sampleTitle")
