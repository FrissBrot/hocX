"""Löschfrist für Kontaktdaten bei Austritt (P7, Migration 1800).

Prüft Kandidaten (ausgetreten vor mehr als der Frist, noch Kontaktdaten/Verlauf), Sperrgründe
(Registry contact_exit_blockers, inkl. echter F4-offener Rechnung), das Löschen (Adresse/Telefon/
Geburtsdatum + Verlauf weg, Übername/Name/E-Mail bleiben, Nachweiszeile, Audit nur mit Zählern),
den Wiedereintritt (Vorschlag weg) und die Mandantentrennung. Löschung ist sicherheitskritisch:
fremde Mandanten und eingefrorene Snapshots bleiben unberührt.
"""
from __future__ import annotations

from datetime import UTC, date, datetime

import pytest
from sqlalchemy import select, text

from app.models import AppUser, PersonContact, PersonContactChange, RetentionProposal
from app.services import contact_exit_blockers, finance_book_service
from app.services import person_contact_service as contacts
from app.services import tenant_retention_service as retention
from tests.factories import make_app_user, make_tenant
from app.core.swiss_date import swiss_today

OLD_LEFT = date(2019, 1, 1)       # lange vor jeder Frist ausgetreten
RECENT_LEFT = swiss_today()        # heute = noch Mitglied (has_left erst ab morgen)


def _audits(db, tenant_id: int, action: str) -> list[dict]:
    return list(db.execute(
        text("SELECT details_json FROM audit_log WHERE tenant_id = :t AND action = :a ORDER BY id"),
        {"t": tenant_id, "a": action},
    ).scalars())


def _person_with_contact(db, tenant_id: int, email: str, *, left_at: date | None, nickname: str | None = "Üüü") -> AppUser:
    user = make_app_user(db, email=email, tenant_id=tenant_id, first_name="Vreni", last_name="Verlassen")
    user.left_at = left_at
    user.nickname = nickname
    db.flush()
    db.add(PersonContact(
        tenant_id=tenant_id, user_id=user.id, street="Hauptstrasse 1", zip="3000", town="Bern", country="CH",
        phone_mobile="+41791112233", birthdate=date(1990, 5, 5),
    ))
    now = datetime.now(UTC)
    db.add(PersonContactChange(
        tenant_id=tenant_id, user_id=user.id, field="street", old_value=None, new_value="Hauptstrasse 1", source="manual", changed_at=now,
    ))
    if nickname is not None:
        db.add(PersonContactChange(
            tenant_id=tenant_id, user_id=user.id, field="nickname", old_value=None, new_value=nickname, source="self", changed_at=now,
        ))
    db.flush()
    return user


def _open_invoice(db, tenant_id: int, user_id: int, *, status: str = "issued") -> None:
    from app.models.entities import Invoice

    book_id = finance_book_service.default_book_id(db, tenant_id)
    db.add(Invoice(
        tenant_id=tenant_id, book_id=book_id, status=status, number=f"2019-{user_id}", number_year=2019, number_seq=user_id,
        recipient_user_id=user_id, recipient_snapshot={"name": "Vreni Verlassen", "street": "Hauptstrasse 1"},
        creditor_snapshot={"name": "Verein"}, currency="CHF", total_rappen=5000, paid_rappen=0,
        issue_date=date(2019, 6, 1), due_date=date(2019, 7, 1), reference_type="NON",
    ))
    db.flush()


def test_disabled_proposes_nothing(db):
    tenant = make_tenant(db, "Frist aus")
    _person_with_contact(db, tenant.id, "aus@example.com", left_at=OLD_LEFT)
    retention.save_policy(db, tenant.id, {})  # contact_exit_months bleibt NULL (ab Werk aus)
    db.commit()
    assert retention.refresh_proposals(db, tenant.id) == 0
    assert db.scalar(select(RetentionProposal).where(RetentionProposal.tenant_id == tenant.id, RetentionProposal.kind == "contact_exit")) is None
    # Gegenprobe: mit gesetzter Frist entsteht sehr wohl ein Vorschlag (die NULL-Frist ist die Ursache).
    retention.save_policy(db, tenant.id, {"contact_exit_months": 24})
    db.commit()
    retention.refresh_proposals(db, tenant.id)
    db.commit()
    assert db.scalar(select(RetentionProposal).where(RetentionProposal.tenant_id == tenant.id, RetentionProposal.kind == "contact_exit")) is not None


def test_due_person_proposed_recent_and_nickname_only_not(db):
    tenant = make_tenant(db, "Kandidaten")
    due = _person_with_contact(db, tenant.id, "faellig@example.com", left_at=OLD_LEFT)
    _person_with_contact(db, tenant.id, "neu@example.com", left_at=RECENT_LEFT)  # noch nicht ausgetreten
    # Noch aktives Mitglied mit Kontaktdaten: left_at NULL -> nie Kandidat.
    _person_with_contact(db, tenant.id, "aktiv@example.com", left_at=None)
    # Ausgetreten, aber nur noch Übername (kein person_contact, kein Kontakt-Verlauf): kein Kandidat.
    only_nick = make_app_user(db, email="nur-nick@example.com", tenant_id=tenant.id)
    only_nick.left_at = OLD_LEFT
    only_nick.nickname = "Nick"
    db.add(PersonContactChange(tenant_id=tenant.id, user_id=only_nick.id, field="nickname", old_value=None, new_value="Nick", source="self", changed_at=datetime.now(UTC)))
    db.flush()
    retention.save_policy(db, tenant.id, {"contact_exit_months": 24})
    db.commit()

    due_candidates = retention._candidates(db, retention.get_policy(db, tenant.id))
    exit_ids = [c["subject_id"] for c in due_candidates if c["kind"] == "contact_exit"]
    assert exit_ids == [due.id]
    assert [c for c in due_candidates if c["kind"] == "contact_exit"][0]["label"] == due.display_name


def test_open_invoice_blocks_paid_does_not(db):
    tenant = make_tenant(db, "Sperrgrund Rechnung")
    blocked = _person_with_contact(db, tenant.id, "offen@example.com", left_at=OLD_LEFT)
    free = _person_with_contact(db, tenant.id, "bezahlt@example.com", left_at=OLD_LEFT)
    _open_invoice(db, tenant.id, blocked.id, status="issued")   # offen -> gesperrt
    _open_invoice(db, tenant.id, free.id, status="paid")        # bezahlt -> kein Sperrgrund
    retention.save_policy(db, tenant.id, {"contact_exit_months": 12})
    db.commit()

    exit_ids = {c["subject_id"] for c in retention._candidates(db, retention.get_policy(db, tenant.id)) if c["kind"] == "contact_exit"}
    assert free.id in exit_ids
    assert blocked.id not in exit_ids
    # Registry meldet Grund + Anzahl; der F4-Blocker ist fest verdrahtet (kein Folge-PR nötig).
    counts = contact_exit_blockers.blocker_counts(db, tenant.id, {blocked.id, free.id})
    assert counts.get("open_invoices") == 1


def test_auto_apply_clears_contact_keeps_nickname_and_name(db):
    tenant = make_tenant(db, "Auto löschen")
    person = _person_with_contact(db, tenant.id, "loeschen@example.com", left_at=OLD_LEFT, nickname="Vrenchen")
    name_before, email_before = person.display_name, person.email
    assert "contact_exit" in retention.AUTO_KINDS
    retention.save_policy(db, tenant.id, {"contact_exit_months": 24, "auto_apply": True})
    db.commit()

    retention.run_job(db)

    row = db.scalar(select(PersonContact).where(PersonContact.user_id == person.id))
    assert row is not None
    assert all(getattr(row, f) is None for f in ("street", "zip", "town", "country", "phone_mobile", "phone_other", "birthdate", "address_extra"))
    # Kontakt-Verlauf gelöscht; nur die Nachweiszeile(n) source='retention' ohne Werte bleiben.
    remaining = list(db.scalars(select(PersonContactChange).where(PersonContactChange.user_id == person.id, PersonContactChange.field != "nickname")))
    assert remaining and all(c.source == "retention" and c.old_value is None and c.new_value is None for c in remaining)
    # Übername, Name und E-Mail bleiben.
    refreshed = db.get(AppUser, person.id)
    assert refreshed.nickname == "Vrenchen" and refreshed.display_name == name_before and refreshed.email == email_before
    assert db.scalar(select(PersonContactChange).where(PersonContactChange.user_id == person.id, PersonContactChange.field == "nickname")) is not None
    # Audit nur mit Zählern.
    applied = _audits(db, tenant.id, "retention.contact_exit_applied")
    assert applied and applied[-1]["fields_cleared"] >= 1 and "history_removed" in applied[-1]
    assert db.scalar(select(RetentionProposal).where(RetentionProposal.tenant_id == tenant.id, RetentionProposal.kind == "contact_exit", RetentionProposal.status == "applied")) is not None
    # Idempotent: die Nachweiszeilen (source='retention') machen die Person nicht erneut fällig.
    assert not [c for c in retention._candidates(db, retention.get_policy(db, tenant.id)) if c["kind"] == "contact_exit" and c["subject_id"] == person.id]
    before = _audits(db, tenant.id, "retention.contact_exit_applied")
    retention.run_job(db)  # zweiter Lauf: nichts mehr zu tun, keine erneute Löschung
    assert _audits(db, tenant.id, "retention.contact_exit_applied") == before


def _proposal_for(db, tenant_id: int, user_id: int) -> RetentionProposal | None:
    return db.scalar(select(RetentionProposal).where(
        RetentionProposal.tenant_id == tenant_id, RetentionProposal.kind == "contact_exit", RetentionProposal.subject_id == user_id,
    ))


def test_reentry_drops_open_or_dismissed_keeps_applied(db):
    """Wiedereintritt (über participant- UND user-Pfad): offener/abgelehnter Vorschlag weg, damit ein
    späterer Austritt neu vorgeschlagen wird; bereits umgesetzte (applied) bleiben als Nachweis."""
    from app.schemas.participant import ParticipantUpdate
    from app.schemas.user import UserUpdate
    from app.services.participant_service import ParticipantService
    from app.services.user_service import UserService  # admin_update_user -> _update_user_core (Benutzer-Pfad)

    tenant = make_tenant(db, "Wiedereintritt")
    p_open = _person_with_contact(db, tenant.id, "offen@example.com", left_at=OLD_LEFT)
    p_dismissed = _person_with_contact(db, tenant.id, "abgelehnt@example.com", left_at=OLD_LEFT)
    p_applied = _person_with_contact(db, tenant.id, "umgesetzt@example.com", left_at=OLD_LEFT)
    p_user = _person_with_contact(db, tenant.id, "user-pfad@example.com", left_at=OLD_LEFT)
    retention.save_policy(db, tenant.id, {"contact_exit_months": 24})
    db.commit()
    retention.refresh_proposals(db, tenant.id)
    db.commit()
    for person, status in ((p_dismissed, "dismissed"), (p_applied, "applied")):
        _proposal_for(db, tenant.id, person.id).status = status
    db.commit()
    assert all(_proposal_for(db, tenant.id, p.id) is not None for p in (p_open, p_dismissed, p_applied, p_user))

    # Wiedereintritt über den Teilnehmer-Pfad (offen, abgelehnt, umgesetzt).
    for person in (p_open, p_dismissed, p_applied):
        ParticipantService().update_participant(db, person.id, ParticipantUpdate(left_at=None), tenant_id=tenant.id, actor=None)
    # Wiedereintritt über den Benutzer-Pfad (_update_user_core).
    UserService().admin_update_user(db, p_user.id, UserUpdate(left_at=None))
    db.commit()

    assert _proposal_for(db, tenant.id, p_open.id) is None        # offen -> weg
    assert _proposal_for(db, tenant.id, p_dismissed.id) is None   # abgelehnt -> weg
    assert _proposal_for(db, tenant.id, p_user.id) is None        # user-Pfad -> weg
    kept = _proposal_for(db, tenant.id, p_applied.id)             # umgesetzt -> bleibt (Nachweis)
    assert kept is not None and kept.status == "applied"


def test_tenant_isolation(db):
    tenant_a = make_tenant(db, "Mandant A")
    tenant_b = make_tenant(db, "Mandant B")
    person_a = _person_with_contact(db, tenant_a.id, "a@example.com", left_at=OLD_LEFT)
    person_b = _person_with_contact(db, tenant_b.id, "b@example.com", left_at=OLD_LEFT)
    retention.save_policy(db, tenant_a.id, {"contact_exit_months": 24, "auto_apply": True})
    retention.save_policy(db, tenant_b.id, {"contact_exit_months": 24})  # B: kein auto_apply
    db.commit()

    exit_ids_a = {c["subject_id"] for c in retention._candidates(db, retention.get_policy(db, tenant_a.id)) if c["kind"] == "contact_exit"}
    assert exit_ids_a == {person_a.id}

    retention.run_job(db)
    # A gelöscht, B unberührt (eigener Mandant, kein auto_apply).
    row_a = db.scalar(select(PersonContact).where(PersonContact.user_id == person_a.id))
    row_b = db.scalar(select(PersonContact).where(PersonContact.user_id == person_b.id))
    assert row_a is not None and row_a.street is None
    assert row_b is not None and row_b.street == "Hauptstrasse 1"


def test_snapshot_and_frozen_data_untouched(db):
    """Die Löschung berührt nur person_contact/person_contact_change; Snapshots in Rechnungen bleiben."""
    from app.models.entities import Invoice

    tenant = make_tenant(db, "Snapshot")
    person = _person_with_contact(db, tenant.id, "snap@example.com", left_at=OLD_LEFT)
    _open_invoice(db, tenant.id, person.id, status="paid")  # bezahlt: kein Sperrgrund, Snapshot vorhanden
    retention.save_policy(db, tenant.id, {"contact_exit_months": 24, "auto_apply": True})
    db.commit()

    retention.run_job(db)

    invoice = db.scalar(select(Invoice).where(Invoice.tenant_id == tenant.id, Invoice.recipient_user_id == person.id))
    assert invoice is not None
    assert invoice.recipient_snapshot == {"name": "Vreni Verlassen", "street": "Hauptstrasse 1"}
    assert db.scalar(select(PersonContact.street).where(PersonContact.user_id == person.id)) is None
