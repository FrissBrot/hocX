"""Verlauf der Alarme (Einstellungen › Benachrichtigungen): das Ereignis-Schema liefert, ob ntfy die
Meldung angenommen hat (notified_at), ohne weitere Felder preiszugeben."""
from datetime import datetime, timezone
from types import SimpleNamespace

from app.schemas.admin import SystemHealthEventRead


def _event(**overrides):
    values = dict(
        id=1, kind="problem", subject="clamav", reason="slow", severity="warning", title="ClamAV langsam", message="3.4 s",
        created_at=datetime(2026, 11, 29, 16, 4, tzinfo=timezone.utc), notified_at=None,
    )
    values.update(overrides)
    return SimpleNamespace(**values)


def test_event_read_includes_delivery_time():
    sent = datetime(2026, 11, 29, 16, 6, tzinfo=timezone.utc)
    read = SystemHealthEventRead.model_validate(_event(notified_at=sent), from_attributes=True)
    assert read.notified_at == sent


def test_event_read_without_delivery_is_none():
    read = SystemHealthEventRead.model_validate(_event(), from_attributes=True)
    assert read.notified_at is None
    assert set(read.model_dump()) == {"id", "kind", "subject", "reason", "severity", "title", "message", "created_at", "notified_at"}
