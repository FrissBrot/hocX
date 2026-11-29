"""Apple-Konfigurationsprofil (.mobileconfig) mit einem CalDAV-Konto (Payload
``com.apple.caldav.account``). Das Profil richtet das Konto auf iPhone, iPad und Mac selbst ein -
Server, Benutzername, Passwort und Pfad stehen darin.

Unsigniert: iOS zeigt deshalb «Nicht überprüft». Das Profil enthält das App-Passwort und wird
nur einmal über ein kurzlebiges Ticket ausgeliefert (connections.redeem_ticket)."""
from __future__ import annotations

import plistlib
import uuid

CONTENT_TYPE = "application/x-apple-aspen-config"


def _identifier_base(host: str) -> str:
    """Reverse-DNS aus dem eigenen Host (keine feste Domain im Code)."""
    labels = [label for label in host.split(":")[0].lower().split(".") if label]
    return ".".join(reversed(labels)) or "local.hocx"


def build(*, host: str, port: int, use_ssl: bool, principal_url: str, username: str, password: str,
          account_description: str, profile_name: str, organization: str, connection_id: uuid.UUID) -> bytes:
    base = _identifier_base(host)
    # Feste UUIDs je Verbindung: erneutes Installieren ersetzt das Profil statt es zu verdoppeln
    profile_uuid = str(uuid.uuid5(connection_id, "profile")).upper()
    payload_uuid = str(uuid.uuid5(connection_id, "caldav")).upper()
    profile = {
        "PayloadContent": [
            {
                "PayloadType": "com.apple.caldav.account",
                "PayloadVersion": 1,
                "PayloadIdentifier": f"{base}.hocx.caldav.{connection_id}",
                "PayloadUUID": payload_uuid,
                "PayloadDisplayName": account_description,
                "CalDAVAccountDescription": account_description,
                "CalDAVHostName": host.split(":")[0],
                "CalDAVPort": port,
                "CalDAVUseSSL": use_ssl,
                "CalDAVPrincipalURL": principal_url,
                "CalDAVUsername": username,
                "CalDAVPassword": password,
            }
        ],
        "PayloadType": "Configuration",
        "PayloadVersion": 1,
        "PayloadIdentifier": f"{base}.hocx.profile.{connection_id}",
        "PayloadUUID": profile_uuid,
        "PayloadDisplayName": profile_name,
        "PayloadDescription": account_description,
        "PayloadOrganization": organization,
        "PayloadRemovalDisallowed": False,
    }
    return plistlib.dumps(profile, fmt=plistlib.FMT_XML, sort_keys=True)
