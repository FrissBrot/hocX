"""Register der Anbieter für externe Quellen. Neuer Anbieter: Adapter nach ``base.IntegrationProvider``,
hier eintragen, Wert im CHECK ``ck_integration_connection_provider`` (neue Migration)."""

from __future__ import annotations

from app.core.config import settings
from app.services.cloud_import import pacing
from app.services.cloud_import.http import RealTransport, SafeHttpClient, Transport
from app.services.connections.providers.base import IntegrationProvider
from app.services.connections.hitobito.api import HitobitoProvider
from app.services.connections.holidays.api import OpenHolidaysProvider
from app.services.connections.providers.ecamp3 import ECamp3Provider

# openholidays: Feiertage/Schulferien als Termine (services/connections/holidays, eigener Abgleich)
# hitobito: Mitglieder aus MiData/Jubla/Cevi (services/connections/hitobito, eigener Abgleich, Host je Verbindung)
PROVIDERS: dict[str, IntegrationProvider] = {
    "ecamp3": ECamp3Provider(), "openholidays": OpenHolidaysProvider(), "hitobito": HitobitoProvider(),
}


def fake_mode() -> bool:
    """Nachgebaute Anbieter (nur Test-Stacks; config.validate_for_production verbietet es sonst)."""
    return bool(settings.connections_fake_providers) and settings.environment.strip().lower() == "development"


def get(key: str) -> IntegrationProvider | None:
    return PROVIDERS.get(key)


def is_enabled(key: str) -> bool:
    if key == "ecamp3":
        return settings.ecamp3_enabled
    if key == "openholidays":
        return settings.openholidays_enabled
    if key == "hitobito":
        return settings.hitobito_enabled
    return False


class PacedTransport:
    """Drosselt jede Anfrage an den Anbieter (Token-Bucket je Anbieter-Host in Redis, wie
    cloud_import.pacing): mehrere Vereine teilen sich dieselbe eCamp-Instanz bzw. die
    OpenHolidays API."""

    def __init__(self, inner: Transport, provider: IntegrationProvider) -> None:
        self._inner = inner
        self._pace = pacing.pacer(f"connections:{provider.key}", provider.host(), provider.request_rate)

    def open(self, method, host, target, headers, body):
        self._pace()
        return self._inner.open(method, host, target, headers, body)


def client_for(provider: IntegrationProvider, *, timeouts: tuple[float, float] | None = None) -> SafeHttpClient:
    """HTTP-Client mit fester Host-Allowlist des Anbieters (SSRF-Schutz aus dem Cloud-Import).
    ``timeouts``: (Verbindung, Lesen) in Sekunden, sonst die Standardwerte des Cloud-Imports."""
    inner: Transport = RealTransport(connect_timeout=timeouts[0], read_timeout=timeouts[1]) if timeouts else RealTransport()
    if fake_mode():
        inner = provider.fake_transport() or inner
    return SafeHttpClient(provider.host_policy(), transport=PacedTransport(inner, provider))
