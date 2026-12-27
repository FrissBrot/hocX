"""Lesewege der Geschäftspartner-Oberfläche (1.19 GP2-UI): Liste mit Ort/Herkunft/offenen Rechnungen,
Dubletten-Hinweis, Übersicht der Detailseite, Sammelansicht «Zahler».

Prüft vor allem die Grenzen: Privatadressen erscheinen nie in Liste oder Dubletten-Hinweis, Finanzteile
nur mit Finanzrecht, fremde Mandanten ergeben 404. Nur erfundene Testdaten.
"""
from __future__ import annotations

import pytest
from fastapi import HTTPException

from app.api.routes import business_partners as routes
from app.api.routes import finance_payers as payer_routes
from app.core.permissions import P
from app.schemas import business_partner as sch
from app.services import invoice_service, partner_payer_service
from tests.factories import make_app_user, make_current_user, make_tenant
from tests.test_invoice_partner import FEATURES, _kasse, _org, _org_partner, _partner_draft, _person_partner

pytestmark = pytest.mark.serial

READ = frozenset({P.PARTNERS_READ.value})


def _list(db, user, **kw):
    args = {"q": None, "role": None, "status": "active", "kind": None, "source": None, "limit": 50, "offset": 0}
    args.update(kw)
    return routes.list_business_partners(**args, db=db, user=user)


def _reader(db, tenant_id: int, permissions=READ, email="gp-ui-leser@example.com"):
    account = make_app_user(db, email=email, tenant_id=tenant_id)
    return make_current_user(tenant_id, user_id=account.id, permissions=permissions, features=FEATURES)


def test_list_shows_town_only_for_organizations_and_open_invoices_only_with_finance(db):
    tenant, _bank, book, admin = _org(db, "GP-UI Liste")
    firm = _org_partner(db, tenant.id)
    person = _person_partner(db, tenant.id)
    kasse = _kasse(db, tenant.id)
    draft = _partner_draft(db, book, kasse, firm)
    invoice_service.issue_invoice(db, invoice_service_get(db, draft.id), actor_user_id=admin.user_id)

    rows = {item.display_name: item for item in _list(db, _reader(db, tenant.id)).items}
    assert rows["Holzbau Muster AG"].town == "Zürich" and rows["Holzbau Muster AG"].has_address
    # Privatperson: kein Ort, nur «Adresse vorhanden»
    assert rows[f"{person.first_name} {person.last_name}"].town is None
    assert rows[f"{person.first_name} {person.last_name}"].has_address
    # Ohne Finanzrecht keine Rechnungszahl
    assert rows["Holzbau Muster AG"].open_invoices is None
    with_finance = {i.display_name: i for i in _list(db, kasse).items}
    assert with_finance["Holzbau Muster AG"].open_invoices == 1
    assert with_finance[f"{person.first_name} {person.last_name}"].open_invoices == 0
    # Filter Art und Herkunft
    assert [i.kind for i in _list(db, kasse, kind="organization").items] == ["organization"]
    assert _list(db, kasse, source="hitobito").total == 0


def invoice_service_get(db, public_id):
    from app.models.entities import Invoice
    from sqlalchemy import select

    return db.scalar(select(Invoice).where(Invoice.public_id == public_id))


def test_similar_compares_name_and_postal_code_but_never_reveals_private_postal_code(db):
    tenant, _bank, _book, _admin = _org(db, "GP-UI Dubletten")
    firm = _org_partner(db, tenant.id)
    person = _person_partner(db, tenant.id)
    kasse = _kasse(db, tenant.id)
    # Rechtsform und Schreibweise zählen nicht
    found = routes.similar_business_partners(sch.PartnerSimilarQuery(name="holzbau muster", postal_code="8000", exclude=None), db=db, user=kasse)
    assert [p.id for p in found.items] == [firm.public_id] and found.items[0].town == "Zürich"
    assert routes.similar_business_partners(sch.PartnerSimilarQuery(name="Holzbau Muster AG", postal_code="3000", exclude=None), db=db, user=kasse).items == []
    assert routes.similar_business_partners(sch.PartnerSimilarQuery(name="Holzbau Muster AG", postal_code=None, exclude=firm.public_id), db=db, user=kasse).items == []
    # Privatperson: PLZ wird nie verglichen (sonst bestätigte der Treffer sie), Ort nie - auch mit Kontaktdaten-Recht
    name = f"{person.first_name} {person.last_name}"
    hidden = routes.similar_business_partners(sch.PartnerSimilarQuery(name=name, postal_code="1000", exclude=None), db=db, user=kasse)
    assert [p.id for p in hidden.items] == [person.public_id] and hidden.items[0].town is None
    private = _kasse(db, tenant.id, contact=True, email="gp-ui-kontakt@example.com")
    assert [p.id for p in routes.similar_business_partners(
        sch.PartnerSimilarQuery(name=name, postal_code="1000", exclude=None), db=db, user=private).items] == [person.public_id]
    # Nur Pflegende
    with pytest.raises(HTTPException) as denied:
        routes.similar_business_partners(sch.PartnerSimilarQuery(name="Holzbau", postal_code=None, exclude=None), db=db, user=_reader(db, tenant.id))
    assert denied.value.status_code == 403


def test_summary_counts_and_finance_part_only_with_right(db):
    tenant, _bank, book, admin = _org(db, "GP-UI Übersicht")
    firm = _org_partner(db, tenant.id)
    kasse = _kasse(db, tenant.id)
    draft = _partner_draft(db, book, kasse, firm, amounts=(10000, 2500))
    invoice_service.issue_invoice(db, invoice_service_get(db, draft.id), actor_user_id=admin.user_id)

    plain = routes.get_business_partner_summary(firm.public_id, db=db, user=_reader(db, tenant.id))
    # Ohne Finanzrecht nur «löschbar ja/nein», keine Zähler (Security-Review GP2-UI F1)
    assert not plain.can_delete
    assert (plain.invoices, plain.payer_links, plain.supplier_invoices, plain.projects) == (None, None, None, None)
    assert plain.finance is None and plain.suppliers is None

    full = routes.get_business_partner_summary(firm.public_id, db=db, user=kasse)
    assert full.finance is not None and full.invoices == 1 and full.payer_links == 0
    assert full.finance.open_count == 1 and full.finance.open_rappen == 12500
    assert [row.number for row in full.finance.invoices] == [invoice_service_get(db, draft.id).number]
    assert full.finance.invoices[0].book_id == book.public_id and full.finance.credits == []
    assert full.finance.reminder_block_reason is None
    assert full.suppliers is not None and full.suppliers.total == 0

    # Fremder Mandant: 404
    other = make_tenant(db, "GP-UI Fremd")
    intruder = _kasse(db, other.id, email="gp-ui-fremd@example.com")
    with pytest.raises(HTTPException) as foreign:
        routes.get_business_partner_summary(firm.public_id, db=db, user=intruder)
    assert foreign.value.status_code == 404


def test_payer_summary_lists_open_links_of_own_tenant(db):
    tenant, _bank, _book, admin = _org(db, "GP-UI Zahler")
    parent = _person_partner(db, tenant.id)
    child = make_app_user(db, email="gp-ui-kind@example.com", tenant_id=tenant.id, first_name="Lena", last_name="Beispiel")
    partner_payer_service.suggest(db, tenant_id=tenant.id, member_user_id=child.id, partner=parent, actor=None, source="manual")
    kasse = _kasse(db, tenant.id)
    listed = payer_routes.list_payer_links(member_id=None, partner_id=None, status="suggested", db=db, user=kasse)
    assert [(i.member_id, i.status) for i in listed.items] == [(child.public_id, "suggested")]
    assert payer_routes.list_payer_links(member_id=None, partner_id=None, status="confirmed", db=db, user=kasse).items == []
    other = make_tenant(db, "GP-UI Zahler fremd")
    intruder = _kasse(db, other.id, email="gp-ui-zahler-fremd@example.com")
    assert payer_routes.list_payer_links(member_id=None, partner_id=None, status="open", db=db, user=intruder).items == []
