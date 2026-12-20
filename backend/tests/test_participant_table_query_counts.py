"""Abfragebudget der Mitgliederliste (hocX 1.18, P8): die Zahl der SQL-Abfragen von
``GET /participants/table`` darf nicht mit der Zahl der Personen oder Journal-Zeilen wachsen
(Journal zum Stichtag in einer Abfrage über ``(tenant_id, list_definition_id)``, Kontakte in einer
Abfrage). Vorbild: ``test_list_query_counts``."""
from sqlalchemy import event

from app.api.routes import participants
from app.models import ListAssignment, PersonContact
from tests.factories import make_current_user, make_list_definition, make_participant, make_tenant

CONSTANT_SLACK = 2


def _query_count(db, call) -> int:
    counter = {"n": 0}

    def count(_conn, _cursor, statement, *_args):
        if not statement.lstrip().startswith("SELECT set_config('app."):
            counter["n"] += 1

    db.flush()
    db.expire_all()
    db.info.pop("public_id_cache", None)
    engine = db.connection().engine
    event.listen(engine, "before_cursor_execute", count)
    try:
        call()
    finally:
        event.remove(engine, "before_cursor_execute", count)
    return counter["n"]


def _setup(db, n):
    tenant = make_tenant(db)
    definition = make_list_definition(db, tenant.id, name="Gremien", second_title="Personen", second_type="participants")
    definition.show_in_profile = True
    db.flush()
    for i in range(n):
        person = make_participant(db, tenant.id, f"Person {i}")
        person.email = f"person{i}@example.org"
        person.nickname = f"P{i}"
        db.add(PersonContact(tenant_id=tenant.id, user_id=person.id, phone_mobile="+41791234567", town="Bern"))
        db.add(ListAssignment(
            tenant_id=tenant.id, list_definition_id=definition.id, user_id=person.id, column_key="k2",
            label_text="Vorstand", origin="sync",
        ))
    db.flush()
    user = make_current_user(tenant.id, role="admin", max_classification=2)
    key = f"list:{definition.public_id}"
    return lambda: participants.participants_table(
        db=db, user=user, at=None, columns=["nickname", "email", "phone", "roles", "tariff", key],
        group_by=key, status_filter="all", filters="", skip=0, limit=1000,
    )


def test_participant_table_query_count_does_not_grow(db):
    one = _query_count(db, _setup(db, 1))
    twenty = _query_count(db, _setup(db, 20))
    assert twenty <= one + CONSTANT_SLACK, f"{one} Abfragen bei 1 Person, {twenty} bei 20"
