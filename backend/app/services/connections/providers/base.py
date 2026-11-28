"""Schnittstelle der Anbieter-Adapter für externe Quellen (Plan 3.2).

Ein Adapter kennt nur seinen Anbieter: Anmeldung, Quellen, Abruf und Normalisierung zu
``MarkerRecord``. Alles andere (Speichern, Hash, Tombstones, Backoff, Pause, Audit, Fotozuordnung)
macht der generische Dienst ``services/connections/sync.py``. Ein neuer Anbieter = neue Klasse +
Eintrag in ``providers/__init__.py`` + Wert im CHECK ``ck_integration_connection_provider``.

Zeiten in ``MarkerRecord`` sind **naive Wanduhrzeit** der Zone ``tz`` (nie umgerechnet); der
Dienst speichert sie im UTC-Feld wie ``stored_file.exif_taken_at`` («floating»).
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from app.services.cloud_import.http import HostPolicy, ProviderError, SafeHttpClient

# Obergrenzen gegen übergrosse Antworten (Plan §8)
MAX_MARKERS_PER_SOURCE = 5000
MAX_TITLE = 300
MAX_LOCATION = 200
MAX_DESCRIPTION = 2000


class AuthFailed(ProviderError):
    """Anbieter lehnt die Anmeldedaten ab (falsches/geändertes Passwort). Nie automatisch wiederholen."""

    def __init__(self, detail: str | None = None) -> None:
        super().__init__("auth_failed", status=401, detail=detail)


class SessionExpired(ProviderError):
    """Sitzung abgelaufen bzw. Refresh abgelehnt - mit gespeichertem Passwort neu anmelden."""

    def __init__(self) -> None:
        super().__init__("session_expired", status=401)


class InvalidSourceData(ValueError):
    """Hochgeladene bzw. abgerufene Daten passen nicht (kuratierter Code, wird übersetzt)."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass
class ProviderSession:
    """Anmeldesitzung beim Anbieter (z. B. Cookies). Nur im Speicher bzw. verschlüsselt."""

    cookies: dict[str, str] = field(default_factory=dict)
    expires_at: datetime | None = None

    def to_secret(self) -> dict[str, str]:
        data = {f"c:{name}": value for name, value in self.cookies.items()}
        if self.expires_at is not None:
            data["expires_at"] = self.expires_at.isoformat()
        return data

    @classmethod
    def from_secret(cls, data: dict[str, str] | None) -> ProviderSession | None:
        if not data:
            return None
        cookies = {key[2:]: value for key, value in data.items() if key.startswith("c:")}
        expires = data.get("expires_at")
        return cls(cookies=cookies, expires_at=datetime.fromisoformat(expires) if expires else None)


@dataclass(frozen=True)
class SourceRef:
    external_id: str
    slug: str | None = None


@dataclass
class SourceInfo:
    external_id: str
    title: str
    url: str | None = None
    starts_on: str | None = None
    ends_on: str | None = None


@dataclass
class MarkerRecord:
    external_id: str
    kind: str
    title: str
    starts_at: datetime  # naive Wanduhrzeit
    ends_at: datetime
    all_day: bool = False
    location: str | None = None
    description: str | None = None
    url: str | None = None
    parent_external_id: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class Snapshot:
    source: SourceInfo
    records: list[MarkerRecord]
    # False = Abruf unvollständig: dann wird nichts als gelöscht markiert
    complete: bool = True


class IntegrationProvider(ABC):
    key: str
    # Wanduhrzeit-Zone der Anbieterzeiten
    tz: str = "Europe/Zurich"
    # Drosselung (Anfragen/s, Burst) gegenüber dem Anbieter, wie cloud_import.pacing
    request_rate: tuple[float, int] | None = (1.0, 5)

    @abstractmethod
    def host(self) -> str: ...

    def host_policy(self) -> HostPolicy:
        return HostPolicy(api_hosts=frozenset({self.host()}))

    @abstractmethod
    def parse_source_url(self, url: str) -> SourceRef:
        """Quelle aus einer vom Benutzer eingefügten URL - nur parsen, nie abrufen."""

    @abstractmethod
    def login(self, client: SafeHttpClient, identifier: str, password: str) -> ProviderSession: ...

    @abstractmethod
    def refresh(self, client: SafeHttpClient, session: ProviderSession) -> ProviderSession: ...

    @abstractmethod
    def list_sources(self, client: SafeHttpClient, session: ProviderSession) -> list[SourceInfo]: ...

    @abstractmethod
    def fetch_snapshot(self, client: SafeHttpClient, session: ProviderSession, source_external_id: str) -> Snapshot: ...

    @abstractmethod
    def parse_upload(self, documents: list[bytes], source_external_id: str | None) -> Snapshot:
        """Rückfall ohne Anmeldung: vom Benutzer gespeicherte Antworten des Anbieters (Datei-Upload)."""

    def fake_transport(self):  # pragma: no cover - nur Test-Stacks
        return None
