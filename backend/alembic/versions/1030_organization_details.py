"""Stammdaten der Organisation (Kontakt- und Rechnungsangaben) und Logo der Organisation in der Bibliothek (1.15).

1. Neue Tabelle ``tenant_organization_details`` (eine Zeile je Mandant): Adresse in Teilen
   (Strasse, Hausnummer, Adresszusatz, PLZ, Ort, Land), Telefon, E-Mail, Website, Bank, IBAN,
   UID/Handelsregister und freier Text für die Fusszeile von Dokumenten. Die Längen passen zur
   Schweizer QR-Rechnung (Strasse 70, Hausnummer 16, PLZ 16, Ort 35), damit Finanzen IBAN und Adresse später
   übernehmen kann. Prüfung der Formate (IBAN-Prüfziffer, UID CHE-…, E-Mail, Website) im Dienst
   ``services/organization_details_service.py``; die Datenbank begrenzt Längen und Grundformat.
   ``tenant_id`` ist Primärschlüssel, RLS ``tenant_isolation`` wie 0970. Der Claude-Connector
   (``hocx_connector``) bekommt keine Rechte (Bank/IBAN sind intern).
2. Bestand: Was eine Organisation bisher in der A4-Fusszeile ihrer Brand-Profile erfasst hat
   (``organization.address/phone/email/website/iban/uid``, ``layout.header_footer.footer_text``),
   wird in die neuen Felder übernommen - je Feld der Wert des Standardprofils, sonst des ersten
   Profils mit Wert, nur wenn er gültig ist. Profile mit genau diesem Wert bekommen eine neue
   Revision, in der das Feld leer ist (= «folgt der Organisation»); abweichende Werte bleiben als
   Übersteuerung im Profil. Hatte ein Profil mit eingeschalteter A4-Fusszeile eine Angabe bisher
   leer, wird sie dort ausgeblendet, damit nach dem Update nichts neu erscheint (z. B. eine IBAN). Revisionen sind unveränderlich (Exporte halten die verwendete fest).
   Eine freie Adresse wird bestmöglich zerlegt ([Zusatz…, Strasse Nr., PLZ Ort, (Land)], z. B.
   «Sagengässli 4A, 6072 Sachseln»); passt sie nicht, bleibt sie vollständig im Adresszusatz.
   Abweichende Adressen anderer Profile werden ebenso in die Teilfelder des Profils zerlegt, wenn
   das eindeutig geht, sonst bleiben sie als bisheriger Freitext im Profil.
3. ``document_asset.tenant_logo_source``: markiert den Bibliothekseintrag, der das Logo der
   Organisation spiegelt (Pfad des Profilbilds, aus dem er zuletzt übernommen wurde). Höchstens
   einer je Mandant. Gefüllt wird er vom Backend (``documents/tenant_logo.py``) beim Ändern des
   Logos und beim ersten Öffnen von Bibliothek bzw. Erscheinungsbild nach dem Update - Dateien im
   Objektspeicher legt keine Migration an.

Downgrade: entfernt die Tabelle und die von hier angelegten Brand-Revisionen, solange sie noch
die gültigen sind (die Profile tragen dann wieder ihre bisherigen Angaben).

Revision ID: 1030_organization_details
Revises: 1020_classification_foundation
Create Date: 2026-12-11
"""

from __future__ import annotations

import copy
import hashlib
import json
import re

import sqlalchemy as sa
from alembic import op

revision = "1030_organization_details"
down_revision = "1020_classification_foundation"
branch_labels = None
depends_on = None

SCOPE = "(SELECT public.hocx_rls_tenant())"
BASE = f"({SCOPE} IS NULL OR tenant_id = {SCOPE})"
_NOTE = "Angaben der Fusszeile in die Organisationsangaben übernommen (Update)"

# Längen wie services/organization_details_service.py (Migrationen importieren keinen App-Code)
_LIMITS = {
    "street": 70,
    "house_number": 16,
    "address_extra": 300,
    "postal_code": 16,
    "city": 35,
    "phone": 40,
    "email": 200,
    "website": 200,
    "bank_name": 120,
    "iban": 34,
    "uid": 120,
    "footer_note": 300,
}


def upgrade() -> None:
    checks = ",\n".join(f"CONSTRAINT ck_tenant_organization_details_{name}_len CHECK (char_length({name}) <= {limit})" for name, limit in _LIMITS.items())  # sql-ok: feste Spaltennamen und Längen aus dem Code
    columns = ",\n".join(f"{name} text NOT NULL DEFAULT ''" for name in _LIMITS)  # sql-ok: feste Spaltennamen aus dem Code
    op.execute(
        f"""
        CREATE TABLE tenant_organization_details (
            tenant_id bigint PRIMARY KEY REFERENCES tenant(id) ON DELETE CASCADE,
            {columns},
            country text NOT NULL DEFAULT 'CH',
            updated_at timestamptz NOT NULL DEFAULT now(),
            updated_by bigint REFERENCES app_user(id) ON DELETE SET NULL,
            CONSTRAINT ck_tenant_organization_details_country CHECK (country ~ '^[A-Z]{{2}}$'),
            CONSTRAINT ck_tenant_organization_details_iban CHECK (iban = '' OR iban ~ '^[A-Z]{{2}}[0-9]{{2}}[A-Z0-9]{{11,30}}$'),
            {checks}
        )
        """  # sql-ok: feste Spalten und Prüfungen aus dem Code
    )
    op.execute(f"CREATE POLICY tenant_isolation ON public.tenant_organization_details FOR ALL USING {BASE} WITH CHECK {BASE}")  # sql-ok: feste Policy
    op.execute("ALTER TABLE public.tenant_organization_details ENABLE ROW LEVEL SECURITY")

    op.execute("ALTER TABLE document_asset ADD COLUMN tenant_logo_source text")
    op.execute("CREATE UNIQUE INDEX uq_document_asset_tenant_logo ON document_asset (tenant_id) WHERE tenant_logo_source IS NOT NULL")

    _adopt_footer_values(op.get_bind())


def downgrade() -> None:
    # Übernommene Fusszeilen-Angaben zurück ins Profil: die von dieser Migration angelegte Revision
    # entfernen, solange sie noch die gültige ist (danach gespeicherte Stände bleiben unberührt)
    op.execute(
        sa.text(
            "WITH ours AS (DELETE FROM document_brand_revision r USING document_brand b "
            "WHERE r.brand_id = b.id AND r.revision = b.current_revision AND r.note = :note RETURNING r.brand_id) "
            "UPDATE document_brand SET current_revision = current_revision - 1 WHERE id IN (SELECT brand_id FROM ours)"
        ).bindparams(note=_NOTE)
    )
    op.execute("DROP INDEX IF EXISTS uq_document_asset_tenant_logo")
    op.execute("ALTER TABLE document_asset DROP COLUMN IF EXISTS tenant_logo_source")
    op.execute("DROP TABLE IF EXISTS tenant_organization_details")


# ── Bestand übernehmen ────────────────────────────────────────────────────────

# Brand-Feld → Pfad in den Tokens
_BRAND_FIELDS = {
    "address": ("organization", "address"),
    "phone": ("organization", "phone"),
    "email": ("organization", "email"),
    "website": ("organization", "website"),
    "iban": ("organization", "iban"),
    "uid": ("organization", "uid"),
    "text": ("layout", "header_footer", "footer_text"),
}

_FOOTER_FIELDS = ("address", "phone", "email", "website", "iban", "uid", "text")
_ADDRESS_PARTS = ("street", "house_number", "address_extra", "postal_code", "city", "country")
_IBAN_LENGTHS = {"CH": 21, "LI": 21, "DE": 22, "AT": 20, "FR": 27, "IT": 27, "LU": 20, "NL": 18, "BE": 16, "ES": 24, "GB": 22}
_COUNTRY_WORDS = {
    "schweiz": "CH", "suisse": "CH", "svizzera": "CH", "switzerland": "CH", "ch": "CH",
    "liechtenstein": "LI", "fl": "LI", "li": "LI",
    "deutschland": "DE", "germany": "DE", "de": "DE",
    "österreich": "AT", "austria": "AT", "at": "AT",
    "frankreich": "FR", "france": "FR", "fr": "FR",
    "italien": "IT", "italia": "IT", "italy": "IT", "it": "IT",
}
_PREFIX_COUNTRY = {"CH": "CH", "FL": "LI", "LI": "LI", "D": "DE", "DE": "DE", "A": "AT", "AT": "AT", "F": "FR", "FR": "FR", "I": "IT", "IT": "IT"}
_PLZ_LINE = re.compile(r"^(?:([A-Z]{1,2})-)?(\d{4,5})\s+(\S.*)$")
_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_WEBSITE = re.compile(r"^(https?://)?[^\s/]+\.[^\s]+$", re.IGNORECASE)
_PHONE = re.compile(r"^[0-9+()/.\- ]{3,40}$")
_IBAN_IN_TEXT = re.compile(r"\b([A-Z]{2}\d{2}(?:\s?[A-Z0-9]){11,30})\b")
_UID = re.compile(r"^CHE[-\s.]?(\d{3})[.\s]?(\d{3})[.\s]?(\d{3})(\s.*)?$", re.IGNORECASE)


def _hash(payload: dict) -> str:
    # Gleich wie app.documents.hashing.json_hash
    return hashlib.sha256(json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()


def _get(tokens: dict, path: tuple[str, ...]) -> str:
    value = tokens
    for key in path:
        value = value.get(key) if isinstance(value, dict) else None
    return value.strip() if isinstance(value, str) else ""


def _iban_valid(compact: str) -> bool:
    if not re.fullmatch(r"[A-Z]{2}\d{2}[A-Z0-9]{11,30}", compact):
        return False
    expected = _IBAN_LENGTHS.get(compact[:2])
    if expected is not None and len(compact) != expected:
        return False
    digits = "".join(str(int(char, 36)) for char in compact[4:] + compact[:4])
    return int(digits) % 97 == 1


def _uid_valid(digits: str) -> bool:
    total = sum(int(d) * w for d, w in zip(digits[:8], (5, 4, 3, 2, 7, 6, 5, 4)))
    check = 11 - total % 11
    check = 0 if check == 11 else check
    return check != 10 and check == int(digits[8])


_POBOX = re.compile(r"^(postfach|case postale|casella postale|p\.?o\.? box)\b", re.IGNORECASE)
# «Sagengässli 4A», «Hauptstrasse 12-14», «Rue du Lac 3bis»; französisch/italienisch auch «12, rue …»
_STREET_NUMBER_AFTER = re.compile(r"^(?P<street>\D.*?)\s+(?P<number>\d+\s?[a-zA-Z]{0,3}(?:\s?[-/]\s?\d+\s?[a-zA-Z]?)?)$")
_STREET_NUMBER_BEFORE = re.compile(r"^(?P<number>\d+\s?[a-zA-Z]{0,3}),?\s+(?P<street>\D.*)$")


def _split_street(line: str) -> tuple[str, str]:
    for pattern in (_STREET_NUMBER_AFTER, _STREET_NUMBER_BEFORE):
        match = pattern.match(line)
        if match:
            return match.group("street").strip(" ,"), match.group("number").replace(" ", "")
    return line, ""


def _parse_address(raw: str) -> dict | None:
    """Freie Adresse → Teile (Strasse, Hausnummer, Adresszusatz, PLZ, Ort, Land). Was sich nicht
    eindeutig zerlegen lässt, bleibt vollständig im Adresszusatz; nichts wird verworfen."""
    lines = [line.strip(" ,") for line in re.split(r"[\r\n]+", raw) if line.strip(" ,")]
    if len(lines) == 1 and "," in lines[0]:
        parts = [part.strip() for part in lines[0].split(",") if part.strip()]
        lines = []
        for part in parts:
            # «12, rue de la Gare»: Hausnummer vor der Strasse wieder anhängen
            if lines and re.fullmatch(r"\d+\s?[a-zA-Z]{0,3}", lines[-1]):
                lines[-1] = f"{lines[-1]}, {part}"
            else:
                lines.append(part)
    country = "CH"
    if len(lines) >= 2 and lines[-1].lower() in _COUNTRY_WORDS:
        country = _COUNTRY_WORDS[lines[-1].lower()]
        lines = lines[:-1]
    match = _PLZ_LINE.match(lines[-1]) if lines else None
    if match and (match.group(1) is None or match.group(1) in _PREFIX_COUNTRY):
        if match.group(1):
            country = _PREFIX_COUNTRY[match.group(1)]
        before = lines[:-1]
        street = number = ""
        if before and not _POBOX.match(before[-1]):
            street, number = _split_street(before[-1])
            before = before[:-1]
        extra = ", ".join(before)
        result = {"street": street, "house_number": number, "address_extra": extra, "postal_code": match.group(2), "city": match.group(3).strip(), "country": country}
        if all(len(result[key]) <= _LIMITS[key] for key in ("street", "house_number", "address_extra", "postal_code", "city")):
            return result
    text = ", ".join(line.strip(" ,") for line in raw.splitlines() if line.strip(" ,"))
    return {"address_extra": text} if len(text) <= _LIMITS["address_extra"] else None


def _convert(field: str, value: str) -> dict | None:
    """Brand-Wert → Spalten der Organisationsangaben; None = ungültig (bleibt im Profil)."""
    if field == "address":
        return _parse_address(value)
    if field == "phone":
        return {"phone": value} if _PHONE.fullmatch(value) else None
    if field == "email":
        return {"email": value} if len(value) <= _LIMITS["email"] and _EMAIL.fullmatch(value) else None
    if field == "website":
        return {"website": value} if len(value) <= _LIMITS["website"] and _WEBSITE.fullmatch(value) else None
    if field == "iban":
        match = _IBAN_IN_TEXT.search(value.upper())
        if not match:
            return None
        compact = re.sub(r"\s", "", match.group(1))
        if not _iban_valid(compact):
            return None
        start, end = match.span(1)
        rest = (value[:start] + value[end:]).replace("IBAN", "").replace("iban", "")
        bank = re.sub(r"\s+", " ", rest).strip(" ,;:·-–")
        return {"iban": compact, "bank_name": bank} if len(bank) <= _LIMITS["bank_name"] else None
    if field == "uid":
        match = _UID.match(value)
        if match:
            digits = "".join(match.group(i) for i in (1, 2, 3))
            if not _uid_valid(digits):
                return None
            suffix = (match.group(4) or "").strip()
            normalized = f"CHE-{digits[:3]}.{digits[3:6]}.{digits[6:]}" + (f" {suffix}" if suffix else "")
            return {"uid": normalized} if len(normalized) <= _LIMITS["uid"] else None
        return {"uid": value} if len(value) <= _LIMITS["uid"] else None
    if field == "text":
        return {"footer_note": value} if len(value) <= _LIMITS["footer_note"] else None
    return None


def _clear(tokens: dict, path: tuple[str, ...]) -> None:
    target = tokens
    for key in path[:-1]:
        target = target.setdefault(key, {})
    target[path[-1]] = ""


def _adopt_footer_values(bind) -> None:
    rows = bind.execute(
        sa.text(
            "SELECT b.tenant_id, b.id, b.current_revision, r.tokens_json FROM document_brand b "
            "JOIN document_brand_revision r ON r.brand_id = b.id AND r.revision = b.current_revision "
            "ORDER BY b.tenant_id, b.is_default DESC, (b.archived_at IS NOT NULL), b.id"
        )
    ).all()
    by_tenant: dict[int, list] = {}
    for row in rows:
        by_tenant.setdefault(row.tenant_id, []).append(row)
    for tenant_id, brands in by_tenant.items():
        values: dict[str, str] = {}
        adopted: dict[str, str] = {}
        for field, path in _BRAND_FIELDS.items():
            source = next((_get(brand.tokens_json or {}, path) for brand in brands if _get(brand.tokens_json or {}, path)), "")
            converted = _convert(field, source) if source else None
            if converted is None:
                continue
            values.update(converted)
            adopted[field] = source
        if not adopted:
            continue
        columns = sorted(values)
        bind.execute(
            sa.text(
                f"INSERT INTO tenant_organization_details (tenant_id, {', '.join(columns)}) "  # sql-ok: Spaltennamen aus _convert (fest im Code)
                f"VALUES (:tenant_id, {', '.join(':' + name for name in columns)}) ON CONFLICT (tenant_id) DO NOTHING"  # sql-ok: Platzhalter fest im Code
            ),
            {"tenant_id": tenant_id, **values},
        )
        for brand in brands:
            tokens = copy.deepcopy(brand.tokens_json or {})
            changed = False
            for field, source in adopted.items():
                path = _BRAND_FIELDS[field]
                if _get(tokens, path) == source:
                    _clear(tokens, path)
                    changed = True
            # Nichts soll neu erscheinen: eine Angabe, die dieses Profil bisher leer hatte und die jetzt
            # aus der Organisation käme (z. B. die IBAN aus einem anderen Profil), wird ausgeblendet
            header_footer = (brand.tokens_json or {}).get("layout", {}).get("header_footer", {})
            if header_footer.get("footer_contact"):
                shown = header_footer.get("footer_fields")
                shown = list(shown) if isinstance(shown, list) else list(_FOOTER_FIELDS)
                newly = [field for field in adopted if field in shown and not _get(brand.tokens_json or {}, _BRAND_FIELDS[field])]
                if newly:
                    tokens.setdefault("layout", {}).setdefault("header_footer", {})["footer_fields"] = [field for field in shown if field not in newly]
                    changed = True
            # Abweichende Adresse dieses Profils: als Übersteuerung in Teilen, wenn eindeutig
            own_address = _get(tokens, ("organization", "address"))
            parsed = _parse_address(own_address) if own_address else None
            if parsed and parsed.get("postal_code"):
                organization = tokens.setdefault("organization", {})
                organization.update({key: parsed[key] for key in _ADDRESS_PARTS})
                organization["address"] = ""
                changed = True
            if not changed:
                continue
            next_revision = brand.current_revision + 1
            bind.execute(
                sa.text(
                    "INSERT INTO document_brand_revision (brand_id, revision, tokens_json, tokens_hash, note) "
                    "VALUES (:brand_id, :revision, CAST(:tokens AS jsonb), :hash, :note)"
                ),
                {"brand_id": brand.id, "revision": next_revision, "tokens": json.dumps(tokens, ensure_ascii=False), "hash": _hash(tokens), "note": _NOTE},
            )
            bind.execute(
                sa.text("UPDATE document_brand SET current_revision = :revision, lock_version = lock_version + 1 WHERE id = :id"),
                {"revision": next_revision, "id": brand.id},
            )
