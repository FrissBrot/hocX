"""CalDAV-Endpunkt nur für Pendenzen (Apple Erinnerungen, DAVx⁵, Thunderbird) - siehe
services/caldav. Öffentliche Route: Anmeldung per Basic-Auth mit dem App-Passwort einer Verbindung.

Aufbau (eine Liste je Verbindung):
    /api/caldav/                                   Kontext-Pfad (RFC 6764; /.well-known/caldav leitet hierher)
    /api/caldav/principals/<verbindung>/           Principal
    /api/caldav/calendars/<verbindung>/            calendar-home-set
    /api/caldav/calendars/<verbindung>/todos/      die Liste (nur VTODO)
    /api/caldav/calendars/<verbindung>/todos/<pendenz>.ics

Methoden: OPTIONS, PROPFIND (Depth 0/1), REPORT (calendar-query, calendar-multiget,
sync-collection), GET/HEAD, PUT (nur Status erledigt/wieder offen einer bestehenden Pendenz).
Alles andere (neu anlegen, löschen, Titel/Fälligkeit ändern, Listen anlegen, Eigenschaften
setzen) wird mit 403 abgelehnt - ohne ETag, damit das Gerät beim nächsten Abruf den Stand des
Servers übernimmt und nicht in eine Wiederholschleife gerät.

Antworten ohne Existenz-Orakel: eine fremde Verbindungs-ID im Pfad oder eine Pendenz, die die
Person nicht (mehr) sieht, ergeben 404 wie Unbekanntes."""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from xml.etree.ElementTree import Element

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app.core.client_ip import rate_limit_source
from app.core.db import get_db
from app.core.permissions import P
from app.core.rate_limit import consume_attempt, enforce_rate_limit, release_attempt
from app.core.security import CurrentUser, require_permission
from app.models import CalDavConnection
from app.models.entities import ProtocolTodo
from app.services import todo_fine_service, todo_status_service
from app.services.caldav import connections, ical, xmlio
from app.services.caldav.origin import public_origin
from app.services.caldav.xmlio import APPLE, CALDAV, CS, DAV, qname

router = APIRouter()

BASE = "/api/caldav"
METHODS = ["OPTIONS", "GET", "HEAD", "PROPFIND", "REPORT", "PUT", "DELETE", "PROPPATCH", "MKCOL", "MKCALENDAR", "MOVE", "COPY", "POST", "LOCK", "UNLOCK", "ACL"]
MAX_BODY_BYTES = 256 * 1024
_ALLOW = "OPTIONS, GET, HEAD, PROPFIND, REPORT, PUT, DELETE, PROPPATCH"
_DAV_HEADER = "1, 3, calendar-access"
_XML = "application/xml; charset=utf-8"
_ICS = "text/calendar; charset=utf-8"
# Kein Speichern in Zwischenspeichern, kein Index
_BASE_HEADERS = {"Cache-Control": "private, no-store", "X-Robots-Tag": "noindex, nofollow", "DAV": _DAV_HEADER}

_PROP_RESOURCETYPE = qname(DAV, "resourcetype")
_PROP_DISPLAYNAME = qname(DAV, "displayname")
_PROP_PRINCIPAL = qname(DAV, "current-user-principal")
_PROP_PRINCIPAL_URL = qname(DAV, "principal-URL")
_PROP_OWNER = qname(DAV, "owner")
_PROP_HOME = qname(CALDAV, "calendar-home-set")
_PROP_ADDRESS = qname(CALDAV, "calendar-user-address-set")
_PROP_COMPONENTS = qname(CALDAV, "supported-calendar-component-set")
_PROP_DESCRIPTION = qname(CALDAV, "calendar-description")
_PROP_CTAG = qname(CS, "getctag")
_PROP_SYNC_TOKEN = qname(DAV, "sync-token")
_PROP_PRIVILEGES = qname(DAV, "current-user-privilege-set")
_PROP_REPORTS = qname(DAV, "supported-report-set")
_PROP_ETAG = qname(DAV, "getetag")
_PROP_CONTENT_TYPE = qname(DAV, "getcontenttype")
_PROP_CALENDAR_DATA = qname(CALDAV, "calendar-data")
_PROP_ORDER = qname(APPLE, "calendar-order")


def _response(status: int, body: bytes = b"", *, content_type: str | None = None, headers: dict[str, str] | None = None) -> Response:
    merged = dict(_BASE_HEADERS)
    merged.update(headers or {})
    return Response(content=body, status_code=status, media_type=content_type, headers=merged)


def _unauthorized() -> Response:
    # Gleiche Antwort für fehlend, falsch, widerrufen, Konto inaktiv, Recht entzogen
    return _response(401, b"", headers={"WWW-Authenticate": 'Basic realm="hocX", charset="UTF-8"'})


def _forbidden(*conditions: str) -> Response:
    return _response(403, xmlio.error(*(conditions or (qname(DAV, "need-privileges"),))), content_type=_XML)


def _not_found() -> Response:
    return _response(404)


def _multistatus(root: Element) -> Response:
    return _response(207, xmlio.serialize(root), content_type=_XML)


@dataclass
class _Ctx:
    db: Session
    connection: CalDavConnection
    user: CurrentUser
    method: str
    segments: list[str]
    depth: str
    body: bytes
    headers: dict[str, str]
    link_base: str
    _members: list[connections.Member] | None = None
    _writable: bool | None = None

    @property
    def cid(self) -> str:
        return str(self.connection.public_id)

    @property
    def principal(self) -> str:
        return f"{BASE}/principals/{self.cid}/"

    @property
    def home(self) -> str:
        return f"{BASE}/calendars/{self.cid}/"

    @property
    def list_href(self) -> str:
        return f"{BASE}/calendars/{self.cid}/todos/"

    def item_href(self, name: str) -> str:
        return f"{self.list_href}{name}"

    def members(self) -> list[connections.Member]:
        if self._members is None:
            def link(todo) -> str:
                return f"{self.link_base}/protocols/{todo.protocol_id}" if todo.protocol_id else f"{self.link_base}/todos"
            self._members = connections.members(self.db, self.connection, self.user, link_for=link)
        return self._members

    def writable(self) -> bool:
        if self._writable is None:
            self._writable = connections.write_state(self.db, self.connection, self.user) == "on"
        return self._writable


# --- Einstieg ----------------------------------------------------------------------------------


@router.api_route("/caldav", methods=METHODS, include_in_schema=False)
async def caldav_root(request: Request, db: Session = Depends(get_db)):
    return await _entry(request, "", db)


@router.api_route("/caldav/{path:path}", methods=METHODS, include_in_schema=False)
async def caldav_endpoint(path: str, request: Request, db: Session = Depends(get_db)):
    return await _entry(request, path, db)


async def _entry(request: Request, path: str, db: Session) -> Response:
    method = request.method.upper()
    if method == "OPTIONS":
        # Ohne Anmeldung: verrät nur, was der Server kann
        return _response(200, headers={"Allow": _ALLOW})
    headers = {key.lower(): value for key, value in request.headers.items()}
    # Ohne lesbare Anmeldung den Body gar nicht erst lesen (Security-Review N2); Grösse vorab prüfen
    if connections.parse_basic(headers.get("authorization")) is None:
        return _unauthorized()
    try:
        declared = int(headers.get("content-length") or 0)
    except ValueError:
        declared = 0
    if declared > MAX_BODY_BYTES:
        return _response(413)
    body = await request.body() if method in ("PROPFIND", "REPORT", "PUT", "PROPPATCH") else b""
    if len(body) > MAX_BODY_BYTES:
        return _response(413)
    return await run_in_threadpool(
        _handle, db, method, path, body, headers, rate_limit_source(request), request.url.scheme,
    )


def _handle(db: Session, method: str, path: str, body: bytes, headers: dict[str, str], source: str, scheme: str) -> Response:
    credentials = connections.parse_basic(headers.get("authorization"))
    if credentials is None:
        return _unauthorized()
    # Versuch vor der Prüfung zählen (gesperrt = 429 ohne Hash-Vergleich), bei Erfolg zurückgeben:
    # so zählen nur Fehlversuche und ein Treffer nach der Grenze wird nicht mehr angenommen (N3).
    # Der Benutzernamen-Zähler gilt je Quelle (wie login_lockout_keys: Konto + Quelle): sonst könnte
    # jemand, der den Benutzernamen kennt, das Gerät mit Fehlversuchen von aussen aussperren. Raten
    # über viele Quellen hilft nicht, das Gerätepasswort ist zufällig erzeugt (generate_password).
    miss_keys = (f"caldav:miss:{source}", f"caldav:miss-user:{source}:{credentials[0]}")
    consume_attempt(miss_keys[0], limit=20, period_seconds=60, code="rate_limited")
    try:
        consume_attempt(miss_keys[1], limit=10, period_seconds=60, code="rate_limited")
    except HTTPException:
        release_attempt(miss_keys[0])
        raise
    resolved = connections.authenticate(db, *credentials)
    if resolved is None:
        return _unauthorized()
    for key in miss_keys:
        release_attempt(key)
    connection, user = resolved
    try:
        require_permission(user, P.MEETINGS_READ)
    except HTTPException:
        return _unauthorized()
    enforce_rate_limit(f"caldav:connection:{connection.id}", limit=240, period_seconds=60)
    connections.touch(db, connection, headers.get("user-agent"))
    origin = public_origin(db, connection.tenant_id, request_host=headers.get("x-forwarded-host") or headers.get("host"), request_scheme=scheme)
    ctx = _Ctx(
        db=db, connection=connection, user=user, method=method,
        segments=[segment for segment in path.split("/") if segment], depth=(headers.get("depth") or "0").strip().lower(),
        body=body, headers=headers, link_base=origin.base,
    )
    try:
        return _dispatch(ctx)
    except xmlio.XmlRequestError:
        return _response(400)
    except ical.IcsRequestError:
        return _forbidden(qname(CALDAV, "valid-calendar-data"))


def _target(ctx: _Ctx) -> tuple[str, str | None] | None:
    """(Art, Ressourcenname) - Arten: root, principal, home, list, item. None = unbekannt/fremd."""
    seg = ctx.segments
    if not seg:
        return "root", None
    if len(seg) < 2 or seg[1] != ctx.cid:
        return None
    if seg[0] == "principals" and len(seg) == 2:
        return "principal", None
    if seg[0] != "calendars":
        return None
    if len(seg) == 2:
        return "home", None
    if seg[2] != "todos":
        return None
    if len(seg) == 3:
        return "list", None
    if len(seg) == 4 and seg[3].endswith(".ics"):
        return "item", seg[3]
    return None


def _dispatch(ctx: _Ctx) -> Response:
    target = _target(ctx)
    if target is None:
        # Neue Liste/Sammlung im eigenen Home anlegen: verboten (kein bind-Recht) statt «gibt es nicht»
        if ctx.method in ("MKCALENDAR", "MKCOL") and ctx.segments[:2] == ["calendars", ctx.cid]:
            return _forbidden()
        return _not_found()
    kind, name = target
    method = ctx.method
    if method == "PROPFIND":
        return _propfind(ctx, kind, name)
    if method == "REPORT":
        return _report(ctx, kind) if kind == "list" else _forbidden(qname(DAV, "supported-report"))
    if method in ("GET", "HEAD"):
        return _get(ctx, kind, name, head=method == "HEAD")
    if method == "PUT":
        return _put(ctx, kind, name)
    if method == "PROPPATCH":
        return _proppatch(ctx, kind)
    if method == "POST":
        return _response(405, headers={"Allow": _ALLOW})
    # DELETE, MKCOL, MKCALENDAR, MOVE, COPY, LOCK, ACL: nichts davon erlaubt
    return _forbidden()


# --- Eigenschaften -----------------------------------------------------------------------------


def _privileges(ctx: _Ctx, *, item_or_list: bool) -> list:
    privileges = [(qname(DAV, "privilege"), [qname(DAV, "read")]), (qname(DAV, "privilege"), [qname(DAV, "read-current-user-privilege-set")])]
    if item_or_list and ctx.writable():
        # Nur Inhalt ändern (Status), kein bind/unbind: Erinnerungen bietet dann weder «Neu» noch «Löschen» an
        privileges.append((qname(DAV, "privilege"), [qname(DAV, "write-content")]))
    return privileges


def _href(value: str) -> list:
    return [(qname(DAV, "href"), value)]


def _collection_props(ctx: _Ctx, kind: str) -> dict[str, object]:
    common: dict[str, object] = {
        _PROP_PRINCIPAL: _href(ctx.principal),
        _PROP_PRINCIPAL_URL: _href(ctx.principal),
        _PROP_HOME: _href(ctx.home),
        _PROP_OWNER: _href(ctx.principal),
        _PROP_REPORTS: [],
    }
    if kind == "root":
        return {**common, _PROP_RESOURCETYPE: [qname(DAV, "collection")], _PROP_DISPLAYNAME: "hocX",
                _PROP_PRIVILEGES: _privileges(ctx, item_or_list=False)}
    if kind == "principal":
        return {**common, _PROP_RESOURCETYPE: [qname(DAV, "collection"), qname(DAV, "principal")],
                _PROP_DISPLAYNAME: ctx.connection.name, _PROP_ADDRESS: [], _PROP_PRIVILEGES: _privileges(ctx, item_or_list=False)}
    if kind == "home":
        return {**common, _PROP_RESOURCETYPE: [qname(DAV, "collection")], _PROP_DISPLAYNAME: ctx.connection.list_name,
                _PROP_PRIVILEGES: _privileges(ctx, item_or_list=False)}
    # Liste
    items = ctx.members()
    token = connections.sync_token(items, ctx.connection)
    connections.remember(ctx.db, ctx.connection, token, items)
    reports = [
        (qname(DAV, "supported-report"), [(qname(DAV, "report"), [qname(CALDAV, "calendar-query")])]),
        (qname(DAV, "supported-report"), [(qname(DAV, "report"), [qname(CALDAV, "calendar-multiget")])]),
        (qname(DAV, "supported-report"), [(qname(DAV, "report"), [qname(DAV, "sync-collection")])]),
    ]
    return {
        **common,
        _PROP_RESOURCETYPE: [qname(DAV, "collection"), qname(CALDAV, "calendar")],
        _PROP_DISPLAYNAME: ctx.connection.list_name,
        _PROP_DESCRIPTION: ctx.connection.list_name,
        _PROP_COMPONENTS: [(qname(CALDAV, "comp"), [], {"name": "VTODO"})],
        _PROP_CTAG: token,
        _PROP_SYNC_TOKEN: token,
        _PROP_PRIVILEGES: _privileges(ctx, item_or_list=True),
        _PROP_REPORTS: reports,
        _PROP_ORDER: "1",
    }


def _item_props(ctx: _Ctx, member: connections.Member, *, with_data: bool) -> dict[str, object]:
    props: dict[str, object] = {
        _PROP_RESOURCETYPE: [],
        _PROP_ETAG: member.etag,
        _PROP_CONTENT_TYPE: "text/calendar; charset=utf-8; component=VTODO",
        _PROP_PRIVILEGES: _privileges(ctx, item_or_list=True),
        _PROP_DISPLAYNAME: member.todo.task,
    }
    if with_data:
        props[_PROP_CALENDAR_DATA] = member.ics
    return props


def _pick(available: dict[str, object], request: xmlio.PropRequest) -> tuple[dict[str, object], list[str]]:
    if request.allprop:
        return {name: value for name, value in available.items() if name != _PROP_CALENDAR_DATA}, []
    if request.propname:
        return {name: [] for name in available}, []
    found = {name: available[name] for name in request.names if name in available}
    missing = [name for name in request.names if name not in available]
    return found, missing


def _propfind(ctx: _Ctx, kind: str, name: str | None) -> Response:
    request = xmlio.prop_request(xmlio.parse(ctx.body))
    root = xmlio.multistatus()
    if kind == "item":
        member = next((item for item in ctx.members() if item.name == name), None)
        if member is None:
            return _not_found()
        found, missing = _pick(_item_props(ctx, member, with_data=True), request)
        xmlio.add_response(root, ctx.item_href(member.name), found, missing)
        return _multistatus(root)
    href = {"root": f"{BASE}/", "principal": ctx.principal, "home": ctx.home, "list": ctx.list_href}[kind]
    found, missing = _pick(_collection_props(ctx, kind), request)
    xmlio.add_response(root, href, found, missing)
    if ctx.depth != "0":
        # Depth 1 (infinity behandeln wir wie 1 - die Hierarchie ist flach)
        if kind == "home":
            found, missing = _pick(_collection_props(ctx, "list"), request)
            xmlio.add_response(root, ctx.list_href, found, missing)
        elif kind == "list":
            for member in ctx.members():
                found, missing = _pick(_item_props(ctx, member, with_data=True), request)
                xmlio.add_response(root, ctx.item_href(member.name), found, missing)
    return _multistatus(root)


# --- REPORT ------------------------------------------------------------------------------------


def _report(ctx: _Ctx, kind: str) -> Response:
    root_el = xmlio.parse(ctx.body)
    if root_el is None:
        return _response(400)
    request = xmlio.prop_request(root_el)
    tag = root_el.tag
    if tag == qname(CALDAV, "calendar-multiget"):
        return _multiget(ctx, root_el, request)
    if tag == qname(CALDAV, "calendar-query"):
        return _query(ctx, root_el, request)
    if tag == qname(DAV, "sync-collection"):
        return _sync(ctx, root_el, request)
    return _forbidden(qname(DAV, "supported-report"))


def _multiget(ctx: _Ctx, root_el: Element, request: xmlio.PropRequest) -> Response:
    by_href = {ctx.item_href(item.name): item for item in ctx.members()}
    root = xmlio.multistatus()
    hrefs = [(href.text or "").strip() for href in root_el.findall(qname(DAV, "href"))][:1000]
    for raw in dict.fromkeys(hrefs):
        href = _normalize_href(raw)
        member = by_href.get(href)
        if member is None:
            xmlio.add_status_response(root, raw[:300], "HTTP/1.1 404 Not Found")
            continue
        found, missing = _pick(_item_props(ctx, member, with_data=True), request)
        xmlio.add_response(root, href, found, missing)
    return _multistatus(root)


def _normalize_href(raw: str) -> str:
    """Absolute URLs und %-Kodierung auf unseren Pfad zurückführen."""
    from urllib.parse import unquote, urlsplit

    try:
        path = urlsplit(raw).path if "://" in raw else raw
    except ValueError:
        # Kaputte URL (z. B. «http://[»): kein Eintrag von uns, im Multistatus also 404
        return raw
    return unquote(path)


def _wants_only_open(root_el: Element) -> bool | None:
    """Liest den VTODO-Filter von calendar-query: False = keine VTODOs gefragt (z. B. VEVENT),
    True = nur unerledigte (COMPLETED is-not-defined bzw. STATUS != COMPLETED), None = alle."""
    filter_el = root_el.find(qname(CALDAV, "filter"))
    if filter_el is None:
        return None
    calendar = filter_el.find(qname(CALDAV, "comp-filter"))
    if calendar is None or (calendar.get("name") or "").upper() != "VCALENDAR":
        return None
    inner = calendar.find(qname(CALDAV, "comp-filter"))
    if inner is None:
        return None
    if (inner.get("name") or "").upper() != "VTODO":
        return False
    for prop_filter in inner.findall(qname(CALDAV, "prop-filter")):
        prop = (prop_filter.get("name") or "").upper()
        if prop == "COMPLETED" and prop_filter.find(qname(CALDAV, "is-not-defined")) is not None:
            return True
        match = prop_filter.find(qname(CALDAV, "text-match"))
        if prop == "STATUS" and match is not None and (match.text or "").strip().upper() == "COMPLETED" and (match.get("negate-condition") or "").lower() == "yes":
            return True
    return None


def _query(ctx: _Ctx, root_el: Element, request: xmlio.PropRequest) -> Response:
    only_open = _wants_only_open(root_el)
    root = xmlio.multistatus()
    if only_open is not False:
        for member in ctx.members():
            if only_open and ical.vtodo_status(member.todo) == ical.STATUS_DONE:
                continue
            found, missing = _pick(_item_props(ctx, member, with_data=True), request)
            xmlio.add_response(root, ctx.item_href(member.name), found, missing)
    return _multistatus(root)


def _sync(ctx: _Ctx, root_el: Element, request: xmlio.PropRequest) -> Response:
    token_el = root_el.find(qname(DAV, "sync-token"))
    client_token = (token_el.text or "").strip() if token_el is not None else ""
    items = ctx.members()
    current = connections.sync_token(items, ctx.connection)
    if client_token:
        diff = connections.changes_since(ctx.connection, client_token, items)
        if diff is None:
            return _forbidden(qname(DAV, "valid-sync-token"))
        changed, removed = diff
    else:
        changed, removed = items, []
    connections.remember(ctx.db, ctx.connection, current, items)
    root = xmlio.multistatus()
    for member in changed:
        found, missing = _pick(_item_props(ctx, member, with_data=True), request)
        xmlio.add_response(root, ctx.item_href(member.name), found, missing)
    for name in removed:
        xmlio.add_status_response(root, ctx.item_href(name), "HTTP/1.1 404 Not Found")
    token_out = Element("d:sync-token")
    token_out.text = current
    root.append(token_out)
    return _multistatus(root)


# --- GET / PUT / PROPPATCH ---------------------------------------------------------------------


def _get(ctx: _Ctx, kind: str, name: str | None, *, head: bool) -> Response:
    if kind != "item":
        # Sammlungen haben keinen GET-Inhalt; ein kurzer Hinweis für Neugierige im Browser
        return _response(200, b"" if head else b"hocX CalDAV\n", content_type="text/plain; charset=utf-8")
    member = next((item for item in ctx.members() if item.name == name), None)
    if member is None:
        return _not_found()
    if ctx.headers.get("if-none-match") == member.etag:
        return _response(304, headers={"ETag": member.etag})
    return _response(200, b"" if head else member.ics.encode(), content_type=_ICS, headers={"ETag": member.etag})


def _put(ctx: _Ctx, kind: str, name: str | None) -> Response:
    if kind != "item":
        return _forbidden()
    member = next((item for item in ctx.members() if item.name == name), None)
    if member is None or ctx.headers.get("if-none-match", "").strip() == "*":
        # Neue Erinnerung anlegen geht nicht (hocX ist die Quelle) - kein bind-Recht
        return _forbidden()
    if_match = ctx.headers.get("if-match")
    if if_match and if_match.strip() not in (member.etag, "*"):
        # Stand des Geräts veraltet: Server gewinnt, Gerät lädt neu
        return _response(412)
    if not ctx.writable():
        return _forbidden()
    enforce_rate_limit(f"caldav:write:{ctx.connection.id}", limit=30, period_seconds=60)
    incoming = ical.parse_put(ctx.body)
    todo_item = member.todo
    if incoming.uid != ical.uid_for(todo_item.id):
        return _forbidden(qname(CALDAV, "valid-calendar-data"))
    if incoming.summary is not None and " ".join(incoming.summary.split()) != " ".join(todo_item.task.split()):
        return _forbidden()
    if incoming.has_due != bool(todo_item.resolved_due_date) or (incoming.has_due and incoming.due != todo_item.resolved_due_date):
        return _forbidden()
    current = ical.vtodo_status(todo_item)
    wants_done = incoming.status == ical.STATUS_DONE
    if incoming.status not in (ical.STATUS_DONE, "NEEDS-ACTION", "IN-PROCESS"):
        return _forbidden()
    is_done = current == ical.STATUS_DONE
    if wants_done == is_done:
        # Nichts Erlaubtes geändert (z. B. nur eine Erinnerungszeit am Gerät): annehmen, ohne ETag
        return _response(204)
    todo = ctx.db.get(ProtocolTodo, _todo_internal_id(ctx, todo_item.id))
    if todo is None or not todo_status_service.may_change_status(ctx.db, ctx.user, todo):
        return _forbidden()
    try:
        todo_status_service.change_status(
            ctx.db, ctx.user, todo, "done" if wants_done else "open",
            audit_action="todo.completed_via_caldav" if wants_done else "todo.reopened_via_caldav",
            audit_details={"caldav_connection_id": ctx.connection.id},
        )
    except todo_fine_service.TodoFineError:
        ctx.db.rollback()
        return _forbidden()
    except ValueError:
        ctx.db.rollback()
        return _forbidden()
    # Ohne ETag (RFC 4791 5.3.4): der Server hat den Inhalt verändert (COMPLETED-Zeitpunkt usw.)
    return _response(204)


def _todo_internal_id(ctx: _Ctx, public_id: uuid.UUID) -> int | None:
    from app.services import public_id_service

    todo = public_id_service.get_by_public_id(ctx.db, ProtocolTodo, public_id, tenant_id=ctx.user.current_tenant_id)
    return todo.id if todo is not None else None


def _proppatch(ctx: _Ctx, kind: str) -> Response:
    """Eigenschaften (Farbe, Reihenfolge, Name) lassen sich nicht setzen: 207 mit 403 je
    Eigenschaft - Clients behalten ihre lokale Darstellung und versuchen es nicht erneut."""
    root_el = xmlio.parse(ctx.body)
    names: list[str] = []
    if root_el is not None:
        for action in root_el:
            prop = action.find(qname(DAV, "prop"))
            if prop is not None:
                names.extend(child.tag for child in prop if isinstance(child.tag, str))
    href = {"root": f"{BASE}/", "principal": ctx.principal, "home": ctx.home, "list": ctx.list_href}.get(kind, f"{BASE}/")
    root = xmlio.multistatus()
    xmlio.add_propstat_status(root, href, names[:50], "HTTP/1.1 403 Forbidden")
    return _multistatus(root)
