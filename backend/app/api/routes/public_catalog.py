"""Oeffentlicher (unauthentifizierter) Preiskatalog fuer die Landing Page auf der Hauptdomain.
Liefert nur buchbare Plaene - Aenderungen im Adminportal (Preise, Limits, Features,
"Beliebteste Wahl") erscheinen damit ohne Deployment auf der Website. Kein IP-Rate-Limit: der
Abruf kommt serverseitig vom Frontend (eine IP fuer alle Besucher) und ist ein reiner,
kleiner Katalog-Read ohne Enumerations-Risiko.

Kundenliste: nur Namen (und Logo-URLs) von Mandanten, die im Adminportal ausdruecklich fuer die
Website freigegeben wurden (show_on_website, Standard aus); alle anderen zaehlen nur in der
abgerundeten Anzahl (/public/customers/count, erst ab einer Mindestzahl). Beide Antworten sind kurz
zwischengespeichert und haben ein grosszuegiges Rate-Limit (Schutz vor Dauerabfragen).

Mail-Logo (1.15, notifications/mail_logo.py): das Vereinslogo im Kopf der hocX-Mails, ueber eine
nicht erratbare, fuer alle Empfaenger gleiche Kennung (HMAC, kein Tracking), nur das neu
gerenderte Logo, gleiche Rate-Limits und 404 ohne Orakel wie die Kundenlogos.

Die Logos selbst laedt der Browser des Besuchers: diese Route hat deshalb ein IP-Rate-Limit
(gesamt und strenger fuer Fehlversuche) und liefert nur Logos gelisteter Mandanten."""

from __future__ import annotations

import re
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.core.client_ip import rate_limit_source
from app.core.db import get_db, system_scope_dependency
from app.core.rate_limit import enforce_rate_limit
from app.notifications import mail_logo
from app.schemas.public_catalog import PublicCustomerCountRead, PublicCustomerRead, PublicPlanComparisonRead, PublicPlanRead
from app.services import subprocessor_service, website_customer_logo_service
from app.services.admin_tenant_service import AdminTenantService

# Öffentlicher Katalog der Website (Pläne, gelistete Vereine): bewusst mandantenübergreifend, Systemkontext (M8)
router = APIRouter(dependencies=[Depends(system_scope_dependency("public:catalog"))])
service = AdminTenantService()


class PublicSubprocessorRead(BaseModel):
    name: str
    purpose: str
    country: str
    data_categories: str


class PublicSubprocessorsRead(BaseModel):
    items: list[PublicSubprocessorRead]
    # Zeitpunkt der letzten Änderung der Liste («Stand»); None, solange nie etwas eingetragen wurde
    changed_at: datetime | None


# Die Website ruft die Liste serverseitig ab (eine Quell-IP für alle Besucher, wie die Preise) und
# cacht sie kurz; das Limit ist deshalb grosszügig und schützt nur vor Dauerabfragen von aussen.
SUBPROCESSORS_LIMIT_PER_MINUTE = 300


@router.get("/public/subprocessors", response_model=PublicSubprocessorsRead)
def list_public_subprocessors(request: Request, response: Response, db: Session = Depends(get_db)):
    """Liste der Unterauftragsbearbeiter für die öffentliche Seite der Website (LEG-004): nur die
    vom Betreiber gepflegten Angaben Anbieter, Zweck, Staat, Datenkategorien - keine Daten einer
    Organisation, keine internen IDs. Leere Liste = «wird ergänzt»."""
    enforce_rate_limit(f"public-subprocessors:{rate_limit_source(request)}", limit=SUBPROCESSORS_LIMIT_PER_MINUTE, period_seconds=60, fail_open=True)
    response.headers["Cache-Control"] = "public, max-age=300"
    return PublicSubprocessorsRead(
        items=[
            PublicSubprocessorRead(name=row.name, purpose=row.purpose, country=row.country, data_categories=row.data_categories)
            for row in subprocessor_service.list_entries(db)
        ],
        changed_at=subprocessor_service.changed_at(db),
    )


@router.get("/public/plans", response_model=list[PublicPlanRead])
def list_public_plans(db: Session = Depends(get_db)):
    return service.list_public_plans(db)


@router.get("/public/plan-comparison", response_model=PublicPlanComparisonRead)
def get_public_plan_comparison(db: Session = Depends(get_db)):
    """Abos und Features für die Vergleichstabelle der Website (gleiche Regeln wie /public/plans)."""
    return service.public_plan_comparison(db)


# Wie die Unterauftragsbearbeiter: die Website ruft serverseitig ab (eine Quell-IP); das Frontend
# hält die Antworten selbst 60 s (lib/website/public-data.ts), damit Besucher dieses Limit nie
# gemeinsam ausschöpfen. Es trifft nur Dauerabfragen von aussen.
CUSTOMERS_LIMIT_PER_MINUTE = 600
CUSTOMERS_CACHE_CONTROL = "public, max-age=60"


@router.get("/public/customers", response_model=list[PublicCustomerRead])
def list_public_customers(request: Request, response: Response, db: Session = Depends(get_db)):
    """Namen und Logo-URLs der freigegebenen Vereine. Feste Felder (name, logo), keine IDs, Slugs
    oder Personendaten."""
    enforce_rate_limit(f"public-customers:{rate_limit_source(request)}", limit=CUSTOMERS_LIMIT_PER_MINUTE, period_seconds=60, fail_open=True)
    response.headers["Cache-Control"] = CUSTOMERS_CACHE_CONTROL
    return website_customer_logo_service.cached_listing("customers", lambda: service.list_public_customers(db))


@router.get("/public/customers/count", response_model=PublicCustomerCountRead)
def get_public_customer_count(request: Request, response: Response, db: Session = Depends(get_db)):
    """Abgerundete Anzahl Organisationen («über N»), erst ab einer Mindestzahl - ohne Namen."""
    enforce_rate_limit(f"public-customer-count:{rate_limit_source(request)}", limit=CUSTOMERS_LIMIT_PER_MINUTE, period_seconds=60, fail_open=True)
    response.headers["Cache-Control"] = CUSTOMERS_CACHE_CONTROL
    return website_customer_logo_service.cached_listing("count", lambda: service.public_customer_count(db))


# Ein Seitenaufruf laedt alle Logos der Kundenleiste; Fehlversuche (Raten von Kennungen) strenger.
CUSTOMER_LOGO_LIMIT_PER_MINUTE = 300
CUSTOMER_LOGO_MISS_LIMIT_PER_MINUTE = 30
# Die URL wechselt mit jedem neuen Logo; eine Stunde begrenzt, wie lange ein entlisteter Mandant
# in Browser- und Proxy-Caches sichtbar bleibt (danach genügt meist ein 304).
CUSTOMER_LOGO_CACHE_CONTROL = "public, max-age=3600"
_LOGO_KEY = re.compile(website_customer_logo_service.LOGO_KEY_PATTERN)
_LOGO_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "Content-Security-Policy": "default-src 'none'; sandbox",
    "Cross-Origin-Resource-Policy": "same-site",
}


def _etag_matches(header: str | None, etag: str) -> bool:
    if not header:
        return False
    candidates = [part.strip().removeprefix("W/") for part in header.split(",")]
    return "*" in candidates or etag in candidates


@router.get("/public/customers/logos/{key}.png")
def get_public_customer_logo(key: str, request: Request, db: Session = Depends(get_db)):
    """Logo eines auf der Website gelisteten Mandanten als neu gerendertes PNG. Unbekannte,
    fehlerhafte und nicht (mehr) gelistete Kennungen ergeben dieselbe 404 - kein Orakel."""
    ip = rate_limit_source(request)
    enforce_rate_limit(f"public-customer-logo:{ip}", limit=CUSTOMER_LOGO_LIMIT_PER_MINUTE, period_seconds=60, fail_open=True)
    logo = website_customer_logo_service.find_listed_logo(db, key) if _LOGO_KEY.fullmatch(key) else None
    if logo is None:
        enforce_rate_limit(f"public-customer-logo:miss:{ip}", limit=CUSTOMER_LOGO_MISS_LIMIT_PER_MINUTE, period_seconds=60, fail_open=True)
        raise HTTPException(status_code=404, detail="Not found")
    # Kennung enthaelt den Speicherschluessel des Logos: gleiche Kennung = gleicher Inhalt
    etag = f'"{key}"'
    headers = {**_LOGO_HEADERS, "Cache-Control": CUSTOMER_LOGO_CACHE_CONTROL, "ETag": etag}
    if _etag_matches(request.headers.get("if-none-match"), etag):
        return Response(status_code=304, headers=headers)
    return Response(content=logo.content, media_type="image/png", headers=headers)


# Mail-Logo (1.15): Mailprogramme laden das Bild direkt oder über ihren Bild-Proxy (Gmail, Outlook).
# Andere Herkunft als die App -> Cross-Origin-Resource-Policy cross-origin, sonst blockieren
# Webmail-Oberflächen das Bild. Eine Stunde Cache wie bei den Kundenlogos: begrenzt, wie lange Bild-
# Proxys das Logo einer gesperrten Organisation noch zeigen (die URL wechselt mit jedem neuen Logo).
MAIL_LOGO_CACHE_CONTROL = "public, max-age=3600"
_MAIL_LOGO_KEY = re.compile(mail_logo.MAIL_LOGO_KEY_PATTERN)
_MAIL_LOGO_HEADERS = {**_LOGO_HEADERS, "Cross-Origin-Resource-Policy": "cross-origin"}


@router.get("/public/mail-logo/{key}.png")
def get_mail_logo(key: str, request: Request, db: Session = Depends(get_db)):
    """Logo einer Organisation für den Kopf ihrer hocX-Mails als neu gerendertes PNG. Unbekannte,
    fehlerhafte und veraltete Kennungen sowie gesperrte Organisationen ergeben dieselbe 404."""
    ip = rate_limit_source(request)
    enforce_rate_limit(f"public-mail-logo:{ip}", limit=CUSTOMER_LOGO_LIMIT_PER_MINUTE, period_seconds=60, fail_open=True)
    logo = mail_logo.find_mail_logo(db, key) if _MAIL_LOGO_KEY.fullmatch(key) else None
    if logo is None:
        enforce_rate_limit(f"public-mail-logo:miss:{ip}", limit=CUSTOMER_LOGO_MISS_LIMIT_PER_MINUTE, period_seconds=60, fail_open=True)
        raise HTTPException(status_code=404, detail="Not found")
    etag = f'"{key}"'
    headers = {**_MAIL_LOGO_HEADERS, "Cache-Control": MAIL_LOGO_CACHE_CONTROL, "ETag": etag}
    if _etag_matches(request.headers.get("if-none-match"), etag):
        return Response(status_code=304, headers=headers)
    return Response(content=logo.content, media_type="image/png", headers=headers)
