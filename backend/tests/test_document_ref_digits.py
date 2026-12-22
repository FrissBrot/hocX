"""Interne Referenzen aus Block-Konfigurationen: «²» und zu grosse Zahlen sind keine ids (kein 500)."""
import pytest

from app.documents.context import BuildContext
from app.documents.providers.protocol import _linked_event
from app.models import Event
from tests.factories import make_event, make_tenant

BAD = ["²", "٣", "9" * 30, "9" * 5000]


@pytest.mark.parametrize("bad", BAD)
def test_linked_event_ignores_invalid_id(db, bad):
    tenant = make_tenant(db)
    ctx = BuildContext(db=db, tenant_id=tenant.id, language="de")
    assert _linked_event(ctx, {"repeat_source_type": "event", "repeat_source_id": bad}) is None


@pytest.mark.parametrize("bad", BAD + [10**30])
def test_ref_to_internal_id_ignores_invalid(db, bad):
    tenant = make_tenant(db)
    ctx = BuildContext(db=db, tenant_id=tenant.id, language="de")
    assert ctx.ref_to_internal_id(Event, bad) is None
    assert ctx.entity_by_ref(Event, bad) is None


def test_valid_numeric_id_still_resolves(db):
    tenant = make_tenant(db)
    event = make_event(db, tenant.id)
    ctx = BuildContext(db=db, tenant_id=tenant.id, language="de")
    assert ctx.ref_to_internal_id(Event, str(event.id)) == event.id
    assert _linked_event(ctx, {"repeat_source_type": "event", "repeat_source_id": str(event.id)}) is not None
