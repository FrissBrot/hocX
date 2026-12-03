"""Persönlicher Abgabe-Link: «Zurückziehen» zweimal gleichzeitig (Doppelklick, zweiter Tab).

Beide Anfragen lösen den Link auf und bestehen can_withdraw, bevor die erste committet. Die zweite
wartet am UPDATE auf die erste und trifft danach keine Datei mehr - benachrichtigte die Verwaltung
aber trotzdem ein zweites Mal («0 Dateien zurückgezogen») und schrieb einen zweiten Audit-Eintrag.

Erwartet: wer nichts mehr zurückzieht, löst weder Benachrichtigung noch Audit-Eintrag aus.
"""

from __future__ import annotations

from sqlalchemy import func, select, text

from app.models import Notification
from app.services import submission_access_service as access_service
from tests.factories import make_app_user
from tests.test_submission_done_notifications import _enable_email, _submit, box, sent  # noqa: F401 (Fixtures)
from tests.test_submission_owner_access import _issue, _manage


def test_second_concurrent_withdraw_neither_notifies_nor_audits_again(db, box):
    chef = make_app_user(db, "chef@example.com", tenant_id=box["tenant"].id, first_name="Chef", last_name="C", role_code="admin")
    _manage(box)
    _submit(db, box)
    token = _issue(db, box)
    # Beide Anfragen haben den Link aufgelöst und geprüft, bevor die erste committet
    first = access_service.resolve(db, token)
    second = access_service.resolve(db, token)
    assert access_service.can_withdraw(first) and access_service.can_withdraw(second)

    assert access_service.withdraw(db, first) == 1
    assert access_service.withdraw(db, second) == 0

    notified = db.scalars(select(Notification.recipient_id).where(Notification.kind == "submission.withdrawn")).all()
    assert notified == [chef.id]
    audits = db.scalar(
        text("SELECT count(*) FROM audit_log WHERE tenant_id = :t AND action = 'submission.withdrawn_by_owner'"),
        {"t": box["tenant"].id},
    )
    assert audits == 1
    assert db.scalar(select(func.count()).select_from(Notification).where(Notification.kind == "submission.withdrawn")) == 1
