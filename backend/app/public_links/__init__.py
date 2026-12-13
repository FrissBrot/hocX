"""Register aller Wege, über die jemand ohne Anmeldung an Daten eines Vereins kommt.

Die Übersicht «Zugangslinks» (Mandant-Einstellungen, ``GET /api/public-links``) listet alles, was
die registrierten Anbieter liefern: Freigabelinks für Dateien und Alben, Abgabebox-Links,
Kalender-Abos, offene Einladungs- und Passwort-Links und Alben, die mit anderen Vereinen geteilt
sind.

**Neue Art von öffentlichem Link?** Einen Anbieter in ``providers.py`` registrieren - mit den
Tabellen, die das Token halten, und den öffentlichen Routen, die es annehmen.
``tests/test_public_link_registry.py`` schlägt fehl, solange eine Tabelle mit Token-Spalte oder
eine Route ohne Anmeldung keinem Anbieter zugeordnet und auch nicht begründet ausgenommen ist
(``EXEMPT_COLUMNS`` / ``EXEMPT_PUBLIC_ROUTES`` unten). So kann kein Link-Typ an der Übersicht
vorbei entstehen.

**Klassifizierung (1.15, K4 - harte Grenze):** jeder Anbieter erklärt Pflicht-Felder
``max_classification`` (höchste Stufe, die der Ausgang je zeigt - nie «vertraulich») und
``classification_guards`` (die Funktionen, die diese Stufe beim Ausliefern prüfen). Zeigt ein
Ausgang keine klassifizierten Inhalte oder ist deren Stufe noch nicht änderbar, bleibt die Liste
leer und ``classification_note`` sagt warum. ``tests/test_public_exit_classification.py`` prüft das
Inventar: jeder Anbieter erfasst, jede Obergrenze höchstens «intern» und gleich der Kanal-Obergrenze
aus dem Katalog, jeder Prüfpunkt importierbar.

**Kanal ``public`` (hocX CMS, 1.16 K9):** ein Anbieter, der Inhalte im Kanal ``public`` ausliefert,
muss einen Prüfpunkt aus ``content_access.PUBLIC_CHANNEL_GUARDS`` nennen (Stufe 0 UND
veröffentlicht); sonst scheitert die Registrierung.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Callable, Literal

from sqlalchemy.orm import Session

# date: läuft am expires_at ab · never: gilt bis zum Widerruf · single_use: Einmal-Link, verfällt
# nach Gebrauch oder am expires_at · window: gilt, solange die verknüpften Abgaben offen sind
Expiry = Literal["date", "never", "single_use", "window"]


@dataclass(frozen=True)
class PublicLink:
    kind: str
    id: str
    # Bezeichnung aus den Daten (Name des Links, Album, Person …)
    label: str
    # Platzhalter für den übersetzten Grund (frontend: tenantSettings.publicLinks.reason.<kind>)
    params: dict[str, str | int] = field(default_factory=dict)
    created_at: datetime | None = None
    created_by: str | None = None
    expiry: Expiry = "never"
    expires_at: datetime | None = None
    last_used_at: datetime | None = None
    # Seite in der App, auf der man den Link verwaltet oder widerruft (None: nur die Person selbst)
    manage_href: str | None = None


@dataclass(frozen=True)
class Provider:
    kind: str
    # Tabellen (``tabelle.spalte``), deren Werte Zugang geben - Abgleich im Registry-Test
    token_columns: tuple[str, ...]
    # Routen ohne Anmeldung (Pfad-Präfix unter /api), die ein solches Token annehmen
    public_routes: tuple[str, ...]
    collect: Callable[[Session, int], list[PublicLink]]
    # Klassifizierung (K4, Pflicht): Kanal aus dem Katalog (permissions/catalog.json, classification.
    # channels) und höchste Stufe, die dieser Ausgang je zeigt - gleich der Kanal-Obergrenze
    channel: str = field(kw_only=True)
    max_classification: int = field(kw_only=True)
    # Prüfpunkte («modul:funktion»), die die Stufe bei jeder Auslieferung durchsetzen
    classification_guards: tuple[str, ...] = field(kw_only=True)
    # Pflicht bei leeren Prüfpunkten: warum der Ausgang keine Stufe prüfen muss (bzw. ab wann)
    classification_note: str = field(default="", kw_only=True)
    # Dienste ausserhalb des Haupt-Backends, die das Token ebenfalls annehmen (nur Doku)
    services: tuple[str, ...] = ()
    # Kanal public (K9): False nur für Wege ohne Inhalte der Organisation (Konto-Links); jeder andere
    # Anbieter im Kanal public muss einen Prüfpunkt «veröffentlicht» nennen
    serves_content: bool = field(default=True, kw_only=True)


PROVIDERS: dict[str, Provider] = {}


def register(provider: Provider) -> Provider:
    if provider.kind in PROVIDERS:
        raise ValueError(f"Link-Art doppelt registriert: {provider.kind}")
    if provider.channel == "public" and (provider.serves_content or provider.classification_guards):
        # Kanal public (hocX CMS, K9): nur veröffentlichte Inhalte der Stufe 0 - die Stufe allein
        # genügt nie, ein Prüfpunkt muss published_at prüfen
        from app.services.content_access import PUBLIC_CHANNEL_GUARDS

        if not set(provider.classification_guards) & set(PUBLIC_CHANNEL_GUARDS):
            raise ValueError(f"{provider.kind}: Kanal public ohne Prüfpunkt für «veröffentlicht»")
    PROVIDERS[provider.kind] = provider
    return provider


def collect_all(db: Session, tenant_id: int) -> list[PublicLink]:
    from app.public_links import providers  # noqa: F401 - registriert die Anbieter

    links: list[PublicLink] = []
    for provider in PROVIDERS.values():
        links.extend(provider.collect(db, tenant_id))
    return links


# Spalten mit Token- oder Slug-Charakter, die bewusst KEINEN Zugang zu Vereinsdaten geben.
EXEMPT_COLUMNS: dict[str, str] = {
    "tenant_domain.verification_token": "DNS-Nachweis für eigene Domains, gibt keinen Zugriff auf Daten",
    "submission_assignment.public_slug": "Adresse einer Abgabe innerhalb eines Abgabebox-Links; ohne gültigen Link wertlos",
    "platform_notification_settings.status_token_hash": "Plattform-Statusseite (hocX-Betrieb), kein Mandant",
    "platform_notification_settings.status_token_encrypted": "Plattform-Statusseite (hocX-Betrieb), kein Mandant",
    "platform_notification_settings.ntfy_token_encrypted": "Zugang zum ntfy-Server für Betriebsalarme, kein Link",
    "user_mfa_factor.secret_encrypted": "TOTP-Schlüssel des zweiten Faktors, kein Link",
    "user_mfa_factor.veto_token_hash": "«Das war ich nicht» im Sicherheitshinweis «Neuer Faktor» an die Person selbst (1.13): entfernt nur diesen Faktor und beendet Sitzungen, gibt keinen Zugang zu Daten; einmalig, 7 Tage, nur Hash",
    "storage_profile.secret_key_enc": "Zugangsdaten zum Objektspeicher (Betrieb), kein Link",
    "storage_profile.restricted_secret_key_enc": "Zugangsdaten zum Objektspeicher (Betrieb), kein Link",
    "storage_profile.readonly_secret_key_enc": "Nur-Lese-Zugangsdaten des Foto-Workers (Betrieb), kein Link",
    "storage_state.fence_token": "Sperrzähler gegen parallele Speicher-Migrationen, kein Zugang",
    "storage_migration.fencing_token": "Sperrzähler gegen parallele Speicher-Migrationen, kein Zugang",
    "backup_job.fencing_token": "Sperrzähler gegen parallele Backups, kein Zugang",
    "backup_restore_job.fencing_token": "Sperrzähler gegen parallele Wiederherstellungen, kein Zugang",
    "import_connection.access_token_encrypted": "OAuth-Token zum Cloud-Konto einer Person (Datei-Import), verschlüsselt; nur bei Google Drive geht es kurzlebig (drive.file) an den Picker derselben angemeldeten Person, kein Link",
    "import_connection.refresh_token_encrypted": "OAuth-Token zum Cloud-Konto einer Person (Datei-Import), verschlüsselt, verlässt den Server nie, kein Link",
    "integration_connection.secret_encrypted": "Passwort einer externen Quelle (eCamp), nur mit Zustimmung und verschlüsselt gespeichert; geht ausschliesslich an den Anbieter, kein Link",
}

# Routen ohne Anmeldung, die keinen Zugang zu Vereinsdaten über einen Link geben (Pfad-Präfix).
EXEMPT_PUBLIC_ROUTES: dict[str, str] = {
    "/api/auth/": "Anmeldung, MFA, Session, Domain-Bridge; Passwort- und Einladungslinks prüft der Anbieter account_link",
    "/api/admin/auth/": "Anmeldung Plattform-Admin",
    "/api/health": "Betriebsprüfung ohne Daten",
    "/api/public/maintenance-status": "öffentlicher Wartungsstatus",
    "/api/public/plans": "Preise der Website, keine Daten einer Organisation",
    "/api/public/plan-comparison": "Funktionsvergleich der Website, keine Daten einer Organisation",
    "/api/public/subprocessors": "Liste der Unterauftragsbearbeiter für die Website (Anbieter, Zweck, Staat, Datenkategorien): vom Betreiber gepflegte Plattformangaben, keine Daten einer Organisation; Rate-Limit",
    "/api/public/customers": "Namen und Logos der Organisationen, die auf der Website erscheinen wollen (show_on_website), sonst nichts; dazu nur eine abgerundete Gesamtzahl ab Mindestzahl (/count); Logo nur über nicht erratbare Kennung (HMAC); Rate-Limit",
    "/api/public/mail-logo/": "Logo einer Organisation im Kopf ihrer hocX-Mails (1.15): nur das neu gerenderte Logo, sonst nichts; nicht erratbare, für alle Empfänger gleiche Kennung (HMAC, kein Tracking); Rate-Limit; 404 ohne Orakel",
    "/api/system-status/summary": "Plattform-Statusseite mit eigenem Token, kein Mandant",
    "/api/cloud-import/picker/google-drive/": "Google-Picker auf eigener Origin ohne hocX-Sitzung (Datei-Import, Security-Review 1.6): Tickets einmalig, 10 min, an Person und Auftrag gebunden, vom Wizard mit Sitzung ausgestellt; Rate-Limit; keine Dauer-Links",
    "/api/cloud-import/oauth/{provider_key}/callback": "OAuth-Rückkehr vom Cloud-Anbieter (Datei-Import): einmaliger state + PKCE, Rate-Limit; legt nichts an - die Verbindung entsteht erst mit der Sitzung derselben Person (/oauth/finish)",
    "/api/tenants/{tenant_id}/profile-image": "Logo der Organisation: ohne Anmeldung nur bei aktiver eigener App-Domain (Login-Branding) oder freigegebener Identität auf der Prüfseite, sonst nur für Angemeldete des Mandanten/vertraute Partner",
}
