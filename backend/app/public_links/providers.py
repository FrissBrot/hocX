"""Anbieter der Zugangslinks-Übersicht (app/public_links/__init__.py). Jede Funktion liefert nur
Links, die gerade gelten: widerrufene, abgelaufene und benutzte erscheinen nicht."""
from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.models.entities import (
    AccountToken,
    AppUser,
    CalendarFeed,
    PhotoAlbum,
    PhotoAlbumTenantShare,
    ShareLink,
    SubmissionAccessToken,
    SubmissionAssignment,
    SubmissionLink,
    Tenant,
    submission_assignment_link_table,
)
from app.public_links import Provider, PublicLink, register
from app.services.content_access import INTERNAL, PUBLIC


def _names(db: Session, user_ids: set[int | None]) -> dict[int, str]:
    ids = [uid for uid in user_ids if uid is not None]
    if not ids:
        return {}
    return dict(db.execute(select(AppUser.id, AppUser.display_name).where(AppUser.id.in_(ids))).all())


# ── Freigabelinks für Dateien und Alben ─────────────────────────────


def _partner_name(db: Session, partner_tenant_id: int, trusted: set[int]) -> str:
    """Name einer Partner-Organisation nur bei Trust (tenant_trust_service, wie GET /tenants/lookup
    und der Teilen-Dialog); sonst leer - die Oberfläche zeigt dann «Unbekannte Organisation»."""
    if partner_tenant_id not in trusted:
        return ""
    return db.scalar(select(Tenant.name).where(Tenant.id == partner_tenant_id)) or ""


def _share_links(db: Session, tenant_id: int) -> list[PublicLink]:
    from app.services import share_link_service, tenant_trust_service

    trusted = tenant_trust_service.trusted_tenant_ids(db, tenant_id)
    rows = [row for row in share_link_service.list_for_tenant(db, tenant_id) if share_link_service.status_for(row.link) == "active"]
    links = []
    for row in rows:
        link = row.link
        album = link.album_id is not None
        # Partner-Link auf ein eigenes Album: der Partner verwaltet ihn, wir sehen ihn trotzdem
        partner = link.tenant_id != tenant_id
        params: dict[str, str | int] = {"count": row.file_count}
        if album:
            params["album"] = row.album_name or ""
        if partner:
            params["partner"] = _partner_name(db, link.tenant_id, trusted)
        links.append(PublicLink(
            kind="share_album_partner" if partner else ("share_album" if album else "share_files"),
            id=str(link.id), label=link.name, params=params, created_at=link.created_at,
            created_by=None if partner else row.created_by_name,
            expiry="date" if link.expires_at else "never", expires_at=link.expires_at,
            manage_href=None if partner else "/shared-links",
        ))
    return links


register(Provider(
    kind="share_link", token_columns=("share_link.token",), public_routes=("/api/public/share/",), collect=_share_links,
    # Geteilte Links: bis «intern», «vertraulich» nie (Entscheid 10.12.2026) - beim Anlegen und je Abruf
    channel="share", max_classification=INTERNAL,
    classification_guards=(
        "app.services.share_link_service:ensure_shareable_files", "app.services.share_link_service:ensure_shareable_album",
        "app.services.share_link_service:resolve_active", "app.services.share_link_service:file_ids_for_link",
        "app.services.share_link_service:link_contains_file",
    ),
))


# ── Abgabebox ────────────────────────────────────────────────────────


def _submission_links(db: Session, tenant_id: int) -> list[PublicLink]:
    now = datetime.now(UTC)
    links = db.scalars(
        select(SubmissionLink).where(
            SubmissionLink.tenant_id == tenant_id,
            # Abgelaufene gelten nicht mehr (Modulkommentar oben)
            or_(SubmissionLink.expires_at.is_(None), SubmissionLink.expires_at > now),
        ).order_by(SubmissionLink.name)
    ).all()
    if not links:
        return []
    titles: dict[int, list[str]] = {}
    for link_id, title in db.execute(
        select(submission_assignment_link_table.c.link_id, SubmissionAssignment.title)
        .join(SubmissionAssignment, SubmissionAssignment.id == submission_assignment_link_table.c.assignment_id)
        .where(
            submission_assignment_link_table.c.link_id.in_([link.id for link in links]),
            SubmissionAssignment.tenant_id == tenant_id, SubmissionAssignment.is_active.is_(True),
        )
        .order_by(SubmissionAssignment.title)
    ):
        titles.setdefault(link_id, []).append(title)
    return [
        PublicLink(
            kind="submission_link", id=str(link.public_id), label=link.name,
            params={"count": len(titles.get(link.id, [])), "assignments": ", ".join(titles.get(link.id, []))},
            created_at=link.created_at, expiry="date" if link.expires_at else "window", expires_at=link.expires_at,
            manage_href="/submission-assignments",
        )
        for link in links
    ]


register(Provider(
    kind="submission_link", token_columns=("submission_link.token",), public_routes=(), collect=_submission_links,
    services=("abgabebox-backend: /api/public/{link_token}/…",),
    # Zeigt Titel/Beschreibung offener Aufträge und nimmt Dateien an (gibt keine heraus). Vertrauliche
    # Aufträge (K5) fehlen: Filter in der Abgabebox und RESTRICTIVE-Policy für hocx_abgabebox (Migration 1180)
    channel="share", max_classification=INTERNAL,
    classification_guards=(
        "abgabebox-backend/app/repository.py:_shareable", "abgabebox-backend/app/repository.py:list_active_assignments",
        "abgabebox-backend/app/repository.py:get_assignment_by_slug", "abgabebox-backend/app/repository.py:_assignment_reachable",
    ),
))


# ── Kalender-Abos (ICS) ──────────────────────────────────────────────


def _calendar_feeds(db: Session, tenant_id: int) -> list[PublicLink]:
    feeds = db.scalars(select(CalendarFeed).where(CalendarFeed.tenant_id == tenant_id).order_by(CalendarFeed.created_at)).all()
    names = _names(db, {feed.user_id for feed in feeds})
    return [
        PublicLink(
            kind=f"calendar_{feed.kind}", id=str(feed.public_id), label=feed.calendar_name,
            params={"person": names.get(feed.user_id, ""), "scope": feed.todo_scope if feed.kind == "todos" else ""},
            created_at=feed.token_created_at, created_by=names.get(feed.user_id), expiry="never",
            last_used_at=feed.last_accessed_at, manage_href=None,
        )
        for feed in feeds
    ]


register(Provider(
    kind="calendar_feed", token_columns=("calendar_feed.token_hash", "calendar_feed.token_encrypted"),
    public_routes=("/api/public/calendar/",), collect=_calendar_feeds,
    # Persönliches Abo ohne Anmeldung/MFA: bis «intern» (F2); vertrauliche Termine fehlen
    channel="feed", max_classification=INTERNAL,
    classification_guards=("app.services.calendar_feed_service:event_entries", "app.services.calendar_feed_service:visible_todos"),
))


# ── Einladung und Passwort-Links ─────────────────────────────────────


def _account_links(db: Session, tenant_id: int) -> list[PublicLink]:
    now = datetime.now(UTC)
    tokens = db.scalars(
        select(AccountToken).where(
            AccountToken.tenant_id == tenant_id, AccountToken.used_at.is_(None), AccountToken.revoked_at.is_(None),
            or_(AccountToken.expires_at.is_(None), AccountToken.expires_at > now),
        ).order_by(AccountToken.created_at)
    ).all()
    names = _names(db, {token.user_id for token in tokens} | {token.created_by_user_id for token in tokens})
    people = dict(db.execute(select(AppUser.id, AppUser.public_id).where(AppUser.id.in_([token.user_id for token in tokens] or [-1]))).all())
    return [
        PublicLink(
            kind=f"account_{token.purpose}", id=str(token.id), label=names.get(token.user_id, ""),
            params={"person": names.get(token.user_id, ""), "sent": 1 if token.sent_at else 0},
            created_at=token.created_at, created_by=names.get(token.created_by_user_id) if token.created_by_user_id else None,
            expiry="single_use", expires_at=token.expires_at,
            manage_href=f"/participants?open={people[token.user_id]}" if token.user_id in people else None,
        )
        for token in tokens
    ]


register(Provider(
    kind="account_link", token_columns=("account_token.token_hash", "account_token.veto_token_hash"),
    # Einlösen über /api/auth/account-link/… (Anmeldebereich, siehe EXEMPT_PUBLIC_ROUTES); «Das war
    # ich nicht» (1.13) gehört zur offenen Adressänderung und erscheint mit ihr in der Liste
    public_routes=("/api/auth/account-link/", "/api/auth/email-change/veto"), collect=_account_links,
    channel="public", max_classification=PUBLIC, classification_guards=(),
    classification_note="Zeigt keine Inhalte der Organisation: setzt nur ein Passwort bzw. bestätigt eine Adresse; danach gilt die Anmeldung (Kanal app).",
    serves_content=False,
))


# ── Alben, die mit anderen Vereinen geteilt sind ─────────────────────


def _album_partners(db: Session, tenant_id: int) -> list[PublicLink]:
    from app.services import tenant_trust_service

    # Eine offene Einladung geht an eine beliebige Mandanten-ID: Name erst mit Trust
    trusted = tenant_trust_service.trusted_tenant_ids(db, tenant_id)
    rows = db.execute(
        select(PhotoAlbumTenantShare, PhotoAlbum.name, Tenant.name.label("partner"), Tenant.public_id.label("partner_public_id"))
        .join(PhotoAlbum, PhotoAlbum.id == PhotoAlbumTenantShare.album_id)
        .join(Tenant, Tenant.id == PhotoAlbumTenantShare.tenant_id)
        .where(PhotoAlbum.tenant_id == tenant_id, PhotoAlbumTenantShare.tenant_id != tenant_id, PhotoAlbumTenantShare.status.in_(("pending", "accepted")))
        .order_by(PhotoAlbum.name)
    ).all()
    names = _names(db, {row.PhotoAlbumTenantShare.invited_by for row in rows})
    return [
        PublicLink(
            # Partner nur über die public_id (keine fortlaufende Mandanten-ID nach aussen)
            kind="album_partner", id=f"{row.PhotoAlbumTenantShare.album_id}:{row.partner_public_id}", label=row.name,
            params={"partner": row.partner if row.PhotoAlbumTenantShare.tenant_id in trusted else "", "status": row.PhotoAlbumTenantShare.status,
                    "publicLinks": 1 if row.PhotoAlbumTenantShare.partner_public_links else 0},
            created_at=getattr(row.PhotoAlbumTenantShare, "created_at", None),
            created_by=names.get(row.PhotoAlbumTenantShare.invited_by), expiry="never", manage_href="/photos",
        )
        for row in rows
    ]


register(Provider(
    kind="album_partner", token_columns=(), public_routes=(), collect=_album_partners,
    # Partner-Organisation: weder «intern» noch «öffentlich» - bis «intern», nie «vertraulich» (Plan K, Risiko 8);
    # öffentliche Links des Partners auf das Album prüft share_link (oben)
    # Partner sehen das Album angemeldet in ihrer eigenen App: Album und Fotos höchstens «intern» (K5)
    channel="share", max_classification=INTERNAL,
    classification_guards=(
        "app.services.photo_album_share_service:get_accessible_album", "app.services.photo_album_share_service:accessible_album_ids_for_tenant",
        "app.services.photo_album_share_service:invite", "app.services.file_classification:file_allows",
        "app.services.file_classification:foreign_file_clause",
    ),
))



# ── Persönliche Abgabe-Links (Verantwortliche ohne Login) ────────────


def _submission_access(db: Session, tenant_id: int) -> list[PublicLink]:
    now = datetime.now(UTC)
    rows = db.execute(
        select(SubmissionAccessToken, SubmissionAssignment.title, SubmissionAssignment.owner_access)
        .join(SubmissionAssignment, SubmissionAssignment.id == SubmissionAccessToken.assignment_id)
        .where(
            SubmissionAccessToken.tenant_id == tenant_id, SubmissionAssignment.tenant_id == tenant_id,
            SubmissionAccessToken.revoked_at.is_(None), SubmissionAccessToken.expires_at > now,
            SubmissionAssignment.owner_access != "off",
        )
        .order_by(SubmissionAccessToken.created_at.desc())
    ).all()
    names = _names(db, {row.SubmissionAccessToken.participant_id for row in rows})
    return [
        PublicLink(
            kind="submission_access", id=str(row.SubmissionAccessToken.id), label=row.title,
            params={"person": names.get(row.SubmissionAccessToken.participant_id, ""), "assignment": row.title, "level": row.owner_access},
            created_at=row.SubmissionAccessToken.created_at, created_by=None, expiry="date",
            expires_at=row.SubmissionAccessToken.expires_at, last_used_at=row.SubmissionAccessToken.last_used_at,
            manage_href="/submission-assignments",
        )
        for row in rows
    ]


register(Provider(
    kind="submission_access", token_columns=("submission_access_token.token_hash",),
    public_routes=("/api/public/submission-access/",), collect=_submission_access,
    # Persönlicher Link auf einen Auftrag und dessen Abgaben: Auftrag und Dateien höchstens «intern» (K5)
    channel="share", max_classification=INTERNAL,
    classification_guards=(
        "app.services.submission_access_service:assignment_shareable", "app.services.submission_access_service:shareable_file_ids",
    ),
))


# ── Claude-Zugriff (MCP-Connector, 1.8) ──────────────────────────────


def _claude_connections(db: Session, tenant_id: int) -> list[PublicLink]:
    """Offene Verbindungen (vorbereitet/aktiv, nicht abgelaufen): Person, Bereiche, Ablauf, letzter
    Zugriff. Verwaltet und widerrufen unter Mandant-Einstellungen › Claude-Zugriff."""
    from app.claude_access.config_schema import parse_stored
    from app.models import ClaudeConnection

    now = datetime.now(UTC)
    rows = db.scalars(select(ClaudeConnection).where(
        ClaudeConnection.tenant_id == tenant_id, ClaudeConnection.status.in_(("pending", "active")), ClaudeConnection.expires_at > now,
    ).order_by(ClaudeConnection.created_at)).all()
    names = _names(db, {row.user_id for row in rows})
    links = []
    for row in rows:
        config = parse_stored(row.config)
        links.append(PublicLink(
            kind="claude_connection", id=str(row.public_id), label=row.name,
            params={"name": row.name, "person": names.get(row.user_id, ""), "areas": ", ".join(config.areas()) if config else "",
                    "status": row.status, "client": row.client_host or ""},
            created_at=row.created_at, created_by=names.get(row.user_id), expiry="date", expires_at=row.expires_at,
            last_used_at=row.last_used_at, manage_href="/tenant-settings/claude",
        ))
    return links


register(Provider(
    kind="claude_connection", token_columns=("claude_connection_token.token_hash",), public_routes=(), collect=_claude_connections,
    services=("claude-connector: /mcp, /oauth/token, /oauth/revoke (eigener Container, app/claude_access/connector_app.py)",),
    # Vertrauliches geht nie über den Connector (Opt-in frühestens 1.16)
    channel="connector", max_classification=INTERNAL,
    classification_guards=("app.claude_access.rights:cut_user", "app.claude_access.policy:emit", "app.claude_access.policy:classification_allowed"),
))




def _claude_original_links(db: Session, tenant_id: int) -> list[PublicLink]:
    """Offene Download-Links für Originalfotos (1.11, Werkzeug photo_get_original_file): höchstens
    10 Minuten gültig, einmalig. Beenden über die Verbindung (Widerruf macht offene Links wertlos)."""
    from app.models import ClaudeConnection, ClaudeOriginalLink, StoredFile

    now = datetime.now(UTC)
    rows = db.execute(
        select(ClaudeOriginalLink, ClaudeConnection.name, ClaudeConnection.user_id, StoredFile.original_name)
        .join(ClaudeConnection, ClaudeConnection.id == ClaudeOriginalLink.connection_id)
        .join(StoredFile, StoredFile.id == ClaudeOriginalLink.stored_file_id)
        .where(ClaudeOriginalLink.tenant_id == tenant_id, ClaudeOriginalLink.used_at.is_(None), ClaudeOriginalLink.expired_at.is_(None),
               ClaudeOriginalLink.expires_at > now)
        .order_by(ClaudeOriginalLink.created_at)
    ).all()
    names = _names(db, {row.user_id for row in rows})
    return [
        PublicLink(
            kind="claude_original_link", id=str(row.ClaudeOriginalLink.id), label=row.original_name,
            params={"file": row.original_name, "connection": row.name, "person": names.get(row.user_id, "")},
            created_at=row.ClaudeOriginalLink.created_at, created_by=names.get(row.user_id), expiry="single_use",
            expires_at=row.ClaudeOriginalLink.expires_at, manage_href="/tenant-settings/claude",
        )
        for row in rows
    ]


register(Provider(
    kind="claude_original_link", token_columns=("claude_original_link.token_hash",), public_routes=(), collect=_claude_original_links,
    services=("claude-connector: GET /download/{token} (Originaldatei, einmalig, 10 Minuten; app/claude_access/downloads.py)",),
    channel="connector", max_classification=INTERNAL,
    # Beim Einlösen dieselbe Prüfung wie das Werkzeug (Fotos der Verbindung höchstens «intern»)
    classification_guards=("app.claude_access.original_links:check", "app.claude_access.sources.photos:verify"),
))


# ── Termine und Pendenzen in Kalender-Apps (CalDAV, 1.9/1.10) ─────────────────────────


def _caldav_connections(db: Session, tenant_id: int) -> list[PublicLink]:
    """Eine Zeile je Gerät: Person, Umfang, ob Abhaken erlaubt ist, letzter Abruf. Widerrufen kann
    nur die Person selbst (Verknüpfungen); der Verein kann das Abhaken für alle sperren."""
    from app.models import CalDavConnection

    rows = db.scalars(select(CalDavConnection).where(CalDavConnection.tenant_id == tenant_id).order_by(CalDavConnection.created_at)).all()
    names = _names(db, {row.user_id for row in rows})
    return [
        PublicLink(
            kind="caldav_connection", id=str(row.public_id), label=row.name,
            params={"person": names.get(row.user_id, ""), "device": row.name, "scope": row.todo_scope,
                    "write": 1 if row.allow_complete else 0, "tags": len(row.filter_tags or []),
                    # 1.10: Sammlungen des Geräts (Termine nur lesend, Pendenzen wie bisher)
                    "events": 1 if row.include_events else 0, "todos": 1 if row.include_todos else 0},
            created_at=row.secret_created_at, created_by=names.get(row.user_id), expiry="never",
            last_used_at=row.last_accessed_at, manage_href=None,
        )
        for row in rows
    ]


register(Provider(
    kind="caldav_connection",
    token_columns=("caldav_connection.secret_hash", "caldav_profile_ticket.token_hash", "caldav_profile_ticket.secret_encrypted"),
    # App-Passwort per Basic-Auth bzw. Einmal-Ticket für das Apple-Profil im POST-Body; der Präfix
    # deckt auch den kurzlebigen GET-Download /api/public/caldav-profile/d/<id>/… ab (Redis, TTL
    # 120 s, keine Token-Spalte; entsteht nur aus einem eingelösten Ticket dieser Verbindung)
    public_routes=("/api/caldav", "/api/public/caldav-profile"), collect=_caldav_connections,
    channel="feed", max_classification=INTERNAL,
    classification_guards=("app.services.calendar_feed_service:event_entries", "app.services.calendar_feed_service:visible_todos"),
))


# ── Persönliche Termin-Links (An-/Abmelden ohne Login, 1.19 D1) ──────


def _event_rsvp(db: Session, tenant_id: int) -> list[PublicLink]:
    """Eine Zeile je Termin (nicht je Person): Anzahl aktiver Links, spätester Ablauf, letzter
    Gebrauch. Termine höchstens «intern» (Titel); Links gesperrter Termine bis zum Widerruf.
    Keine Personennamen; widerrufen über die Zeile oder im Termin-Dialog («Links zurückziehen»)."""
    from sqlalchemy import func

    from app.models import Event, EventRsvpToken
    from app.services import content_access

    now = datetime.now(UTC)
    rows = db.execute(
        select(
            Event.public_id, Event.title, Event.event_date, func.count(EventRsvpToken.id).label("count"),
            func.min(EventRsvpToken.created_at).label("created"), func.max(EventRsvpToken.expires_at).label("expires"),
            func.max(EventRsvpToken.last_used_at).label("used"),
        )
        .join(Event, (Event.id == EventRsvpToken.event_id) & (Event.tenant_id == EventRsvpToken.tenant_id))
        .where(
            EventRsvpToken.tenant_id == tenant_id, EventRsvpToken.revoked_at.is_(None), EventRsvpToken.expires_at > now,
            # Ohne Filter auf Schalter/Anwesenheit: gesperrte, noch nicht widerrufene Links bleiben
            # sichtbar und widerrufbar (SECURITY-RULES 3.6). Vertrauliche Termine nicht (Titel; ihre
            # Links widerruft resolve bzw. der Job event_attendance_sync)
            content_access.Clearance.share(tenant_id).allows(Event),
        )
        .group_by(Event.public_id, Event.title, Event.event_date)
        .order_by(Event.event_date, Event.title)
    ).all()
    return [
        PublicLink(
            kind="event_rsvp", id=str(row.public_id), label=row.title,
            params={"count": int(row.count), "date": row.event_date.strftime("%d.%m.%Y")},
            created_at=row.created, created_by=None, expiry="date", expires_at=row.expires, last_used_at=row.used,
            manage_href=f"/events?event={row.public_id}",
        )
        for row in rows
    ]


register(Provider(
    kind="event_rsvp", token_columns=("event_rsvp_token.token_hash",),
    public_routes=("/api/public/event-rsvp/",), collect=_event_rsvp,
    # Zeigt Titel, Datum, Zeit und Ort eines Termins und nimmt Zu-/Absagen an: höchstens «intern»,
    # vertrauliche Termine nie (Entscheid 10.12.2026, R1) - beim Ausstellen und bei jedem Abruf
    channel="share", max_classification=INTERNAL,
    classification_guards=("app.services.event_rsvp_link_service:event_linkable", "app.services.event_rsvp_link_service:link_available"),
))


# ── Persönliche Auslagen-Links (Auslagen ohne Login, 1.20 K13 FU5) ───


def _expense_links(db: Session, tenant_id: int) -> list[PublicLink]:
    """Eine Zeile je Person mit aktivem Link (Name der Person, Ablauf, zuletzt benutzt). Widerrufen in «Meine Aufgaben»
    (Freigaben › Auslagen-Links) bzw. über die Zeile."""
    from app.services import expense_link_service

    rows = expense_link_service.active(db, tenant_id)
    names = _names(db, {row.created_by for row, _ in rows if row.created_by})
    return [
        PublicLink(
            kind="expense_link", id=str(row.public_id), label=person.display_name or "", params={},
            created_at=row.created_at, created_by=names.get(row.created_by) if row.created_by else None, expiry="date", expires_at=row.expires_at, last_used_at=row.last_used_at,
            manage_href="/my-tasks?view=links",
        )
        for row, person in rows
    ]


register(Provider(
    kind="expense_link", token_columns=("expense_link_token.token_hash",),
    public_routes=("/api/public/expense-link/",), collect=_expense_links,
    # Zeigt nur Organisation, Vorname und Titel/Betrag/Stand der eigenen Auslagen der Person des Links; nimmt Auslagen an.
    # Inhalte der Organisation über Stufen gibt es dort nicht (Auslagen sind nicht klassifiziert, Belege bleiben intern).
    channel="share", max_classification=INTERNAL, classification_guards=(),
    classification_note="Nur eigene Auslagen der Person (Titel, Betrag, Stand) - keine klassifizierten Inhalte der Organisation",
))
