"""eCamp3 (https://github.com/ecamp/ecamp3, API Platform mit HAL+JSON).

Belegt im eCamp-Quellcode (Branch ``devel``, Stand 2026-11-27; Plan Abschnitt 4):

- Anmeldung ``POST /api/authentication_token`` mit ``{identifier, password}`` (Symfony json_login).
  Das JWT kommt **nur als Cookies** zurück (LexikJWT ``set_cookies``: ``<präfix>jwt_hp`` =
  Header+Payload, ``<präfix>jwt_s`` = Signatur, HttpOnly); einziger Token-Extraktor ist
  ``split_cookie``. Dazu ``<präfix>refresh_token`` (gesdinet, ``single_use``, nur Cookie).
  Der Präfix ist je Instanz verschieden (Produktion ``app_ecamp3_ch_``) - wir erkennen die Cookies
  am Namensende.
- Refresh ``POST /api/token/refresh`` mit dem Refresh-Cookie; liefert neue Cookies (Einmal-Token).
- Lesen nur als Mitwirkende eines Lagers (oder bei geteilten Lagern), immer angemeldet.
- ``GET /api/camps/{id}`` bettet die Perioden ein (Gruppe ``Camp:Periods``), Links zu
  ``activities`` und ``categories`` (Subressourcen ``/camps/{id}/activities``, ``…/categories``).
- Die Aktivitäten-Liste bettet je Aktivität die ``scheduleEntries`` (start/end/number, Link zur
  Periode) ein (``Activity::COLLECTION_NORMALIZATION_CONTEXT``). Pagination ist aus.
- Zeiten kommen als ``…+00:00``, gemeint ist aber **lokale Wanduhrzeit** (Frontend
  ``dateHelperVCalendar.js`` formatiert lokale Zeit als UTC-String). Wir übernehmen deshalb nur
  Datum und Uhrzeit, nie den Offset.

Personendaten (Verantwortliche, Kommentare, Profile) werden nie gelesen.
"""

from __future__ import annotations

import base64
import json
import re
from datetime import UTC, date, datetime, timedelta
from typing import Any
from urllib.parse import urlsplit

from app.core.config import settings
from app.services.cloud_import.http import MAX_JSON_BYTES, ProviderError, SafeHttpClient, raise_for_status
from app.services.connections.providers.base import (
    MAX_LOCATION,
    MAX_MARKERS_PER_SOURCE,
    MAX_TITLE,
    AuthFailed,
    IntegrationProvider,
    InvalidSourceData,
    MarkerRecord,
    ProviderSession,
    SessionExpired,
    Snapshot,
    SourceInfo,
    SourceRef,
)

_ID = r"[0-9a-f]{12}"
_ID_RE = re.compile(rf"^{_ID}$")
_CAMP_PATH_RE = re.compile(rf"^/camps/(?P<id>{_ID})(?:/(?P<slug>[^/?#]{{1,120}}))?(?:/.*)?$")
_HAL = {"Accept": "application/hal+json"}
# Sitzung gilt als abgelaufen, wenn sie in weniger als dieser Zeit endet (dann Refresh)
_EXPIRY_MARGIN = timedelta(minutes=5)
_COOKIE_SUFFIXES = ("jwt_hp", "jwt_s", "refresh_token")
_WALL_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2})(?::(\d{2}))?")



# Führende Programmnummern («7.1 », «2.a », «12) », «3 »; nicht «1. August») gehören nicht in den Titel einer Aktivität: die
# Nummer steht in den Metadaten («number»), im Titel stört sie Sortierung und Suche (User 2026-11-29).
_LEADING_NUMBER = re.compile(r"^\s*\d+(?:\.[0-9A-Za-z]+)*\)?\s+")


def strip_leading_number(title: str | None) -> str | None:
    """Entfernt eine Nummer am Titelanfang; bleibt danach nichts übrig, gilt der Originaltitel."""
    if not title:
        return title
    stripped = _LEADING_NUMBER.sub("", title, count=1).strip()
    return stripped or title


def _now() -> datetime:
    return datetime.now(UTC)


def wall_clock(value: Any) -> datetime:
    """eCamp-Zeit «2026-07-12T14:00:00+00:00» → naive 2026-07-12 14:00 (Offset bewusst ignoriert)."""
    if not isinstance(value, str):
        raise InvalidSourceData("bad_time")
    match = _WALL_RE.match(value.strip())
    if not match:
        raise InvalidSourceData("bad_time")
    year, month, day, hour, minute, second = (int(part) if part else 0 for part in match.groups())
    try:
        return datetime(year, month, day, hour, minute, second)
    except ValueError as exc:
        raise InvalidSourceData("bad_time") from exc


def _date(value: Any) -> date:
    if not isinstance(value, str):
        raise InvalidSourceData("bad_time")
    try:
        return date.fromisoformat(value.strip()[:10])
    except ValueError as exc:
        raise InvalidSourceData("bad_time") from exc


def _text(value: Any, limit: int) -> str | None:
    if not isinstance(value, str):
        return None
    cleaned = " ".join(value.split())
    return cleaned[:limit] or None


def _id_from_href(href: Any) -> str | None:
    if not isinstance(href, str):
        return None
    tail = href.split("{", 1)[0].rstrip("/").rsplit("/", 1)[-1]
    return tail if _ID_RE.match(tail) else None


def _href(obj: dict, name: str) -> str | None:
    links = obj.get("_links")
    if isinstance(links, dict):
        link = links.get(name)
        if isinstance(link, dict) and isinstance(link.get("href"), str):
            return link["href"]
    value = obj.get(name)
    return value if isinstance(value, str) else None


def _embedded(obj: dict, name: str) -> list[dict]:
    embedded = obj.get("_embedded")
    value = embedded.get(name) if isinstance(embedded, dict) else None
    if value is None:
        value = obj.get(name)
    if isinstance(value, dict):
        value = [value]
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


def _entity_id(obj: dict) -> str | None:
    value = obj.get("id")
    if isinstance(value, str) and _ID_RE.match(value):
        return value
    return _id_from_href(_href(obj, "self"))


def _cookie_pairs(lines: list[str]) -> dict[str, str]:
    cookies: dict[str, str] = {}
    for line in lines:
        pair = line.split(";", 1)[0]
        if "=" not in pair:
            continue
        name, value = pair.split("=", 1)
        name, value = name.strip(), value.strip()
        if name.endswith(_COOKIE_SUFFIXES) and len(name) <= 120 and len(value) <= 8192:
            cookies[name] = value
    return cookies


def _jwt_expiry(cookies: dict[str, str]) -> datetime | None:
    header_payload = next((value for name, value in cookies.items() if name.endswith("jwt_hp")), None)
    if not header_payload or header_payload.count(".") != 1:
        return None
    payload = header_payload.split(".", 1)[1]
    try:
        data = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
        return datetime.fromtimestamp(int(data["exp"]), UTC)
    except (ValueError, KeyError, TypeError):
        return None


class ECamp3Provider(IntegrationProvider):
    key = "ecamp3"

    def host(self) -> str:
        return settings.ecamp3_host.strip().lower()

    # --- URLs ----------------------------------------------------------------------------------

    def _api(self, path: str) -> str:
        # Nur Pfade relativ zum Host (aus HAL-Links oder fest); Templates «{?…}» abschneiden
        path = path.split("{", 1)[0]
        if not path.startswith("/") or path.startswith("//") or "\\" in path:
            raise ProviderError("bad_response", detail="link")
        return f"https://{self.host()}{path}"

    def parse_source_url(self, url: str) -> SourceRef:
        """Lager-URL ``https://<host>/camps/<12 hex>/<kurztitel>/…`` oder nur die Lager-ID."""
        raw = (url or "").strip()
        if _ID_RE.match(raw):
            return SourceRef(raw)
        try:
            parts = urlsplit(raw)
            port = parts.port
        except ValueError as exc:
            raise InvalidSourceData("invalid_camp_url") from exc
        if parts.scheme != "https" or (parts.hostname or "").lower() != self.host() or port not in (None, 443):
            raise InvalidSourceData("invalid_camp_url")
        if parts.username or parts.password:
            raise InvalidSourceData("invalid_camp_url")
        match = _CAMP_PATH_RE.match(parts.path)
        if not match:
            raise InvalidSourceData("invalid_camp_url")
        slug = match.group("slug")
        return SourceRef(match.group("id"), slug if slug and re.fullmatch(r"[A-Za-z0-9_.~%-]+", slug) else None)

    def camp_url(self, camp_id: str, slug: str | None = None) -> str:
        return f"https://{self.host()}/camps/{camp_id}/{slug or 'camp'}/dashboard"

    def activity_url(self, camp_id: str, slug: str | None, schedule_entry_id: str) -> str:
        return f"https://{self.host()}/camps/{camp_id}/{slug or 'camp'}/program/activities/{schedule_entry_id}"

    # --- Anmeldung -----------------------------------------------------------------------------

    def login(self, client: SafeHttpClient, identifier: str, password: str) -> ProviderSession:
        response = client.request(
            "POST", self._api("/api/authentication_token"), headers={"Accept": "application/json"},
            json_body={"identifier": identifier, "password": password},
        )
        if response.status in (400, 401):
            raise AuthFailed()
        if 300 <= response.status < 400:
            raise ProviderError("bad_response", status=response.status, detail="redirect")
        if response.status == 403:
            # Cloudflare/Bot-Schutz o. Ä.: nie umgehen, als Ablehnung melden
            raise ProviderError("login_rejected", status=403)
        raise_for_status(response)
        cookies = _cookie_pairs(response.set_cookies)
        if not any(name.endswith("jwt_s") for name in cookies):
            raise ProviderError("bad_response", status=response.status, detail="no_session")
        return ProviderSession(cookies=cookies, expires_at=_jwt_expiry(cookies))

    def refresh(self, client: SafeHttpClient, session: ProviderSession) -> ProviderSession:
        refresh_cookie = {name: value for name, value in session.cookies.items() if name.endswith("refresh_token")}
        if not refresh_cookie:
            raise SessionExpired()
        response = client.request(
            "POST", self._api("/api/token/refresh"), headers={"Accept": "application/json", "Cookie": _cookie_header(refresh_cookie)},
        )
        if response.status in (400, 401, 403):
            raise SessionExpired()
        raise_for_status(response)
        fresh = _cookie_pairs(response.set_cookies)
        if not any(name.endswith("jwt_s") for name in fresh):
            raise SessionExpired()
        cookies = {**session.cookies, **fresh}
        return ProviderSession(cookies=cookies, expires_at=_jwt_expiry(cookies))

    def session_valid(self, session: ProviderSession | None) -> bool:
        if session is None or not any(name.endswith("jwt_s") for name in session.cookies):
            return False
        return session.expires_at is None or session.expires_at - _EXPIRY_MARGIN > _now()

    def _get(self, client: SafeHttpClient, session: ProviderSession, path: str) -> dict:
        jwt = {name: value for name, value in session.cookies.items() if name.endswith(("jwt_hp", "jwt_s"))}
        response = client.request("GET", self._api(path), headers={**_HAL, "Cookie": _cookie_header(jwt)})
        if response.status == 401:
            raise SessionExpired()
        if 300 <= response.status < 400:
            raise ProviderError("bad_response", status=response.status, detail="redirect")
        raise_for_status(response)
        return response.json()

    # --- Lesen ---------------------------------------------------------------------------------

    def list_sources(self, client: SafeHttpClient, session: ProviderSession) -> list[SourceInfo]:
        data = self._get(client, session, "/api/camps")
        result = []
        for camp in _embedded(data, "items")[:200]:
            camp_id = _entity_id(camp)
            if camp_id is None or camp.get("isPrototype") is True:
                continue
            title = _text(camp.get("title"), MAX_TITLE) or camp_id
            result.append(SourceInfo(camp_id, title, self.camp_url(camp_id)))
        return result

    def fetch_snapshot(self, client: SafeHttpClient, session: ProviderSession, source_external_id: str) -> Snapshot:
        if not _ID_RE.match(source_external_id):
            raise InvalidSourceData("invalid_camp_url")
        camp = self._get(client, session, f"/api/camps/{source_external_id}")
        activities_path = _href(camp, "activities") or f"/api/camps/{source_external_id}/activities"
        categories_path = _href(camp, "categories") or f"/api/camps/{source_external_id}/categories"
        activities = self._get(client, session, activities_path)
        categories = self._get(client, session, categories_path)
        return self.normalize(source_external_id, camp=camp, activities=activities, categories=categories)

    def parse_upload(self, documents: list[bytes], source_external_id: str | None) -> Snapshot:
        """Rückfall für Konten ohne eCamp-Passwort: im angemeldeten Browser gespeicherte Antworten
        (``/api/camps/<id>/activities.jsonhal`` Pflicht, ``/api/camps/<id>.jsonhal`` und
        ``…/categories.jsonhal`` optional). Erkannt am Inhalt, nicht am Dateinamen."""
        camp = activities = categories = None
        for raw in documents:
            if len(raw) > MAX_JSON_BYTES:
                raise InvalidSourceData("file_too_large")
            try:
                data = json.loads(raw.decode("utf-8-sig"))
            except (UnicodeDecodeError, ValueError, RecursionError, MemoryError) as exc:
                # RecursionError/MemoryError: böswillig tief verschachteltes oder aufgeblähtes JSON
                # ist ein Eingabefehler (400), kein Serverfehler
                raise InvalidSourceData("file_not_json") from exc
            if not isinstance(data, dict):
                raise InvalidSourceData("file_unknown")
            items = _embedded(data, "items")
            if items and any(_embedded(item, "scheduleEntries") for item in items):
                activities = data
            elif items and all("short" in item or "name" in item for item in items):
                categories = data
            elif _embedded(data, "periods") or "shortTitle" in data:
                camp = data
            else:
                raise InvalidSourceData("file_unknown")
        if activities is None:
            raise InvalidSourceData("file_missing_activities")
        camp_id = source_external_id or (camp and _entity_id(camp)) or _camp_id_of(activities)
        if not camp_id or not _ID_RE.match(camp_id):
            raise InvalidSourceData("file_unknown_camp")
        found = _camp_id_of(activities)
        if found and found != camp_id or camp is not None and _entity_id(camp) not in (None, camp_id):
            raise InvalidSourceData("file_other_camp")
        return self.normalize(camp_id, camp=camp, activities=activities, categories=categories)

    # --- Normalisieren -------------------------------------------------------------------------

    def normalize(self, camp_id: str, *, camp: dict | None, activities: dict, categories: dict | None) -> Snapshot:
        slug = None
        title = camp_id
        records: list[MarkerRecord] = []
        if camp is not None:
            title = _text(camp.get("title"), MAX_TITLE) or camp_id
            short = camp.get("shortTitle")
            if isinstance(short, str) and re.fullmatch(r"[A-Za-z0-9_.~-]{1,60}", short):
                slug = short
            for period in _embedded(camp, "periods"):
                period_id = _entity_id(period)
                if period_id is None or "start" not in period or "end" not in period:
                    continue
                start, end = _date(period["start"]), _date(period["end"])
                if end < start:
                    continue
                records.append(
                    MarkerRecord(
                        external_id=f"period:{period_id}", kind="period",
                        title=_text(period.get("description"), MAX_TITLE) or title,
                        starts_at=datetime(start.year, start.month, start.day),
                        ends_at=datetime(end.year, end.month, end.day) + timedelta(days=1), all_day=True,
                        url=self.camp_url(camp_id, slug),
                    )
                )
        category_by_id: dict[str, tuple[str | None, str | None]] = {}
        for category in _embedded(categories or {}, "items"):
            category_id = _entity_id(category)
            if category_id:
                category_by_id[category_id] = (_text(category.get("short"), 16), _text(category.get("name"), 64))
        for activity in _embedded(activities, "items"):
            activity_title = strip_leading_number(_text(activity.get("title"), MAX_TITLE))
            if not activity_title:
                continue
            category_short, category_name = category_by_id.get(_id_from_href(_href(activity, "category")) or "", (None, None))
            for entry in _embedded(activity, "scheduleEntries"):
                entry_id = _entity_id(entry)
                if entry_id is None:
                    continue
                starts, ends = wall_clock(entry.get("start")), wall_clock(entry.get("end"))
                if ends <= starts:
                    continue
                number = _text(entry.get("number"), 16)
                period_id = _id_from_href(_href(entry, "period"))
                metadata = {"activity_id": _entity_id(activity), "number": number, "category_short": category_short, "category_name": category_name}
                records.append(
                    MarkerRecord(
                        external_id=f"se:{entry_id}", kind="activity",
                        title=activity_title,
                        starts_at=starts, ends_at=ends, location=_text(activity.get("location"), MAX_LOCATION),
                        description=None, url=self.activity_url(camp_id, slug, entry_id),
                        parent_external_id=f"period:{period_id}" if period_id else None,
                        metadata={key: value for key, value in metadata.items() if value},
                    )
                )
                if len(records) > MAX_MARKERS_PER_SOURCE:
                    raise InvalidSourceData("too_many_markers")
        return Snapshot(SourceInfo(camp_id, title, self.camp_url(camp_id, slug)), records, complete=True)

    def fake_transport(self):
        from app.services.connections import fake_ecamp3

        return fake_ecamp3.transport()


def _cookie_header(cookies: dict[str, str]) -> str:
    return "; ".join(f"{name}={value}" for name, value in cookies.items())


def _camp_id_of(activities: dict) -> str | None:
    href = _href(activities, "self") or ""
    match = re.search(rf"/camps/({_ID})/activities", href)
    if match:
        return match.group(1)
    for item in _embedded(activities, "items"):
        camp_id = _id_from_href(_href(item, "camp"))
        if camp_id:
            return camp_id
    return None
