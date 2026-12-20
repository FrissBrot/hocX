"""Swiss QR-bill payload builder (SIX Implementation Guidelines QR-bill 2.3).

Dieser eigene Payload-Bauer ersetzt die Bibliothek ``qrbill`` bewusst: ``qrbill`` erzeugt
weiterhin kombinierte Adressen (Typ K) und dokumentiert IG 2.3 nicht. Hier gilt strikt:

* Kopf ``SPC`` / Version ``0200`` / Kodierung ``1`` (erweiterter Latin-Zeichensatz, UTF-8).
* **Nur Adresstyp S** (strukturierte Adresse). Typ K wird abgelehnt.
* Betrag ``0.01``–``999999999.99`` oder leer; Rappen-Integer, Formatierung mit genau zwei
  Nachkommastellen ohne Tausendertrennung.
* Referenz ausschliesslich serverseitig:
    - ``QRR`` (27 Ziffern, Mod-10 rekursiv) **nur** mit QR-IBAN (IID 30000–31999, CH/LI).
    - ``SCOR`` (ISO 11649, ``RF`` + Mod-97) mit normaler IBAN.
    - ``NON`` ohne Referenz.
  EUR erhält **nie** QRR (IG 2.4 Vorgriff; Release 1.18 ist ohnehin nur CHF).
* Zeichensatz: jedes Textfeld wird gegen den zulässigen Zeichensatz geprüft; nicht zulässige
  Zeichen führen zu ``ValueError``. ``sanitize_for_qr`` normalisiert vorab die häufigen Fälle
  (typografische Anführungszeichen, Gedankenstriche, geschütztes Leerzeichen).

Die eigentliche QR-Matrix wird durch die Typst-Vorlage ``documents/typst/qr_bill.typ`` (Zint über
tiaoma, Fehlerkorrektur M) erzeugt; dieser Modul liefert nur den Nutzinhalt (Payload) und die
geprüften Darstellungsdaten.

Prüfziffern sind gegen die Normbeispiele verifiziert (siehe ``tests/test_qr_bill.py``):
ISO 11649 Beispiel ``RF18 5390 0754 7034`` und SIX-QRR-Beispiel ``21 00000 00003 13947 14300 09017``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

# --- Zeichensatz (SIX IG 2.3, erweiterter Latin-Zeichensatz) -----------------------------------
# Zulässig: ASCII-Buchstaben/Ziffern, Leerzeichen, eine feste Interpunktionsmenge und die im
# Schweizer Zahlungsverkehr üblichen akzentuierten Latin-Buchstaben. Alles andere wird abgelehnt.
_ALLOWED_PUNCT = " .,;:'+-/()?*[]{}\\`´~!\"#%&<>÷=@_$£€"
_ALLOWED_ACCENTS = (
    "àáâäçèéêëìíîïñòóôöùúûüýÿ"
    "ÀÁÂÄÇÈÉÊËÌÍÎÏÑÒÓÔÖÙÚÛÜ"
    "ßœŒ"
)
_ALLOWED_CHARS = frozenset(
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"
    + _ALLOWED_PUNCT
    + _ALLOWED_ACCENTS
)

# Häufige, unschädliche Normalisierungen vor der Zeichensatzprüfung.
_SANITIZE_MAP = {
    " ": " ",  # geschütztes Leerzeichen
    " ": " ",
    " ": " ",
    "‘": "'", "’": "'", "‚": "'", "′": "'",
    "“": '"', "”": '"', "„": '"', "″": '"',
    "‐": "-", "‑": "-", "‒": "-", "–": "-",
    "—": "-", "―": "-", "−": "-",
    "…": "...",
    "⁄": "/",
    "\t": " ",
}

_PO_BOX_RE = re.compile(
    r"\b(postfach|case\s*postale|casella\s*postale|p\.?\s*o\.?\s*box|boite\s*postale|cp)\b",
    re.IGNORECASE,
)

# QR-IBAN: IID (Stellen 5–9 der IBAN, d. h. Ziffern 1–5 der BBAN bei CH/LI) im Bereich 30000–31999.
_QR_IID_MIN = 30000
_QR_IID_MAX = 31999

_LF = "\r\n"
_TRAILER = "EPD"

# Mod-10 rekursiv (ESR/QRR), Übertragstabelle der Schweizer Post.
_MOD10_TABLE = (0, 9, 4, 6, 8, 2, 7, 1, 3, 5)


class QrBillError(ValueError):
    """Fachlicher Fehler beim Bau des QR-Zahlteils (abgeleitet von ValueError = kuratiert)."""


# --- Datenmodell -------------------------------------------------------------------------------

@dataclass(frozen=True)
class QrAddress:
    """Strukturierte Adresse (Typ S). ``address_type`` ist immer ``S``; ``K`` wird abgelehnt."""

    name: str
    postal_code: str
    town: str
    country: str
    street: str = ""
    building_number: str = ""
    address_type: str = "S"


@dataclass(frozen=True)
class QrBill:
    iban: str
    creditor: QrAddress
    currency: str
    amount_rappen: int | None
    reference_type: str  # QRR | SCOR | NON
    reference: str
    debtor: QrAddress | None = None
    message: str = ""
    billing_info: str = ""
    additional_info_blocks: tuple[str, ...] = field(default_factory=tuple)


# --- Hilfsfunktionen ---------------------------------------------------------------------------

def sanitize_for_qr(text: str | None) -> str:
    """Normalisiert typografische Sonderzeichen auf den erlaubten Zeichensatz (keine Ablehnung)."""
    if not text:
        return ""
    out = []
    for ch in text:
        out.append(_SANITIZE_MAP.get(ch, ch))
    return "".join(out)


def _check_charset(value: str, field_name: str) -> str:
    bad = {ch for ch in value if ch not in _ALLOWED_CHARS}
    if bad:
        shown = ", ".join(sorted(repr(c) for c in bad))
        raise QrBillError(
            f"Feld {field_name!r} enthält Zeichen ausserhalb des QR-Zeichensatzes: {shown}"
        )
    return value


def normalize_iban(iban: str) -> str:
    """Entfernt Leerzeichen und prüft IBAN-Grundform (CH/LI, 21 Stellen, Mod-97)."""
    raw = (iban or "").replace(" ", "").replace("\t", "").upper()
    if not re.fullmatch(r"[A-Z]{2}[0-9A-Z]+", raw):
        raise QrBillError("IBAN hat kein gültiges Format.")
    country = raw[:2]
    if country not in ("CH", "LI"):
        raise QrBillError("QR-Rechnung nur mit IBAN aus CH oder LI.")
    if len(raw) != 21:
        raise QrBillError("CH/LI-IBAN muss 21 Zeichen lang sein.")
    if not _iban_mod97_ok(raw):
        raise QrBillError("IBAN-Prüfziffer ist ungültig.")
    return raw


def _iban_mod97_ok(iban: str) -> bool:
    rearranged = iban[4:] + iban[:4]
    digits = "".join(str(ord(c) - 55) if c.isalpha() else c for c in rearranged)
    return int(digits) % 97 == 1


def is_qr_iban(iban: str) -> bool:
    """QR-IBAN: IID (BBAN-Stellen 1–5, d. h. IBAN-Stellen 5–9) im Bereich 30000–31999."""
    raw = normalize_iban(iban)
    iid = raw[4:9]
    if not iid.isdigit():
        return False
    return _QR_IID_MIN <= int(iid) <= _QR_IID_MAX


# --- Prüfziffern -------------------------------------------------------------------------------

def mod10_recursive(number: str) -> int:
    """Mod-10 rekursiv (ESR/QRR). Erwartet eine Ziffernfolge, liefert die Prüfziffer."""
    if not number.isdigit():
        raise QrBillError("Mod-10 erwartet nur Ziffern.")
    carry = 0
    for ch in number:
        carry = _MOD10_TABLE[(carry + int(ch)) % 10]
    return (10 - carry) % 10


def _alnum_to_number(text: str) -> str:
    out = []
    for ch in text:
        if ch.isdigit():
            out.append(ch)
        elif "A" <= ch <= "Z":
            out.append(str(ord(ch) - 55))
        else:
            raise QrBillError("ISO-11649-Referenz erlaubt nur A–Z und 0–9.")
    return "".join(out)


def scor_check_digits(reference_body: str) -> str:
    """ISO 11649: Prüfziffern über ``<body>RF00`` mod 97, Ergebnis ``98 - rest`` zweistellig."""
    body = reference_body.upper()
    numeric = _alnum_to_number(body) + _alnum_to_number("RF") + "00"
    check = 98 - (int(numeric) % 97)
    return f"{check:02d}"


def format_scor(reference_body: str) -> str:
    """Baut eine vollständige ``RF``-Referenz (ISO 11649) aus dem Referenzinhalt."""
    body = reference_body.upper()
    if not re.fullmatch(r"[0-9A-Z]{1,21}", body):
        raise QrBillError("ISO-11649-Referenzinhalt muss 1–21 alphanumerische Zeichen haben.")
    return "RF" + scor_check_digits(body) + body


def validate_scor(reference: str) -> bool:
    ref = reference.replace(" ", "").upper()
    if not re.fullmatch(r"RF[0-9]{2}[0-9A-Z]{1,21}", ref):
        return False
    rearranged = ref[4:] + ref[:4]
    return int(_alnum_to_number(rearranged)) % 97 == 1


def format_qrr(reference_26: str) -> str:
    """Baut eine QRR-Referenz (27 Ziffern) aus 26 Ziffern + Mod-10-Prüfziffer."""
    body = reference_26.replace(" ", "")
    if not re.fullmatch(r"[0-9]{26}", body):
        raise QrBillError("QRR-Referenz braucht genau 26 Ziffern vor der Prüfziffer.")
    return body + str(mod10_recursive(body))


def validate_qrr(reference: str) -> bool:
    ref = reference.replace(" ", "")
    if not re.fullmatch(r"[0-9]{27}", ref):
        return False
    return mod10_recursive(ref[:26]) == int(ref[26])


# --- Serverseitige Referenzvergabe -------------------------------------------------------------

def build_reference(
    *,
    iban: str,
    currency: str,
    invoice_id: int,
    random_digits: str,
) -> tuple[str, str]:
    """Bestimmt Referenztyp und Referenz serverseitig.

    * QR-IBAN **und** CHF  -> QRR (26 Ziffern: 16 aus der Rechnungs-ID (eindeutig) + 10 nicht
      erratbare Zufallsziffern, dann Mod-10-Prüfziffer).
    * sonst (normale IBAN) -> SCOR (ISO 11649): 11-stellige Rechnungs-ID-Basis + 10 Zufallsziffern.
    * EUR nie QRR.

    Die Rechnungs-ID steht in den führenden Stellen (QRR 16, SCOR 11); zwei Rechnungen desselben
    Mandanten bekommen daher verschiedene Referenzen. Die abschliessende Eindeutigkeit sichert
    ``UNIQUE (tenant_id, reference)`` je Mandant (die Zufallsziffern machen die Referenz zusätzlich
    nicht erratbar). Die Referenz wird **nie** vom Client übernommen. Siehe Modul-Docstring.
    """
    if invoice_id <= 0:
        raise QrBillError("invoice_id muss positiv sein.")
    if not (len(random_digits) == 10 and random_digits.isdigit()):
        raise QrBillError("random_digits muss genau 10 Ziffern enthalten.")
    if is_qr_iban(iban) and currency != "CHF":
        # Mit einer QR-IBAN ist zwingend QRR nötig, QRR gibt es aber nur in CHF (EUR nie QRR).
        raise QrBillError("Eine QR-IBAN ist nur mit CHF zulässig (EUR braucht eine normale IBAN).")
    use_qrr = is_qr_iban(iban) and currency == "CHF"
    if use_qrr:
        id_part = f"{invoice_id % (10 ** 16):016d}"
        return "QRR", format_qrr(id_part + random_digits)
    id_part = f"{invoice_id % (10 ** 11):011d}"
    return "SCOR", format_scor(id_part + random_digits)


# --- Betrag ------------------------------------------------------------------------------------

def format_amount(amount_rappen: int | None) -> str:
    if amount_rappen is None:
        return ""
    if not isinstance(amount_rappen, int):
        raise QrBillError("Betrag muss ein Rappen-Integer sein.")
    if amount_rappen < 1 or amount_rappen > 99_999_999_999:
        raise QrBillError("Betrag muss zwischen 0.01 und 999999999.99 liegen (oder leer).")
    return f"{amount_rappen // 100}.{amount_rappen % 100:02d}"


# --- Adresse -----------------------------------------------------------------------------------

def _address_fields(addr: QrAddress | None, label: str) -> list[str]:
    if addr is None:
        return ["", "", "", "", "", "", ""]
    if addr.address_type != "S":
        raise QrBillError(f"{label}: nur Adresstyp S zulässig (Typ K abgelehnt).")
    name = sanitize_for_qr(addr.name).strip()
    street = sanitize_for_qr(addr.street).strip()
    building = sanitize_for_qr(addr.building_number).strip()
    postal = sanitize_for_qr(addr.postal_code).strip()
    town = sanitize_for_qr(addr.town).strip()
    country = (addr.country or "").strip().upper()
    if not name:
        raise QrBillError(f"{label}: Name fehlt.")
    if not postal or not town:
        raise QrBillError(f"{label}: Postleitzahl und Ort sind bei Typ S Pflicht.")
    if not re.fullmatch(r"[A-Z]{2}", country):
        raise QrBillError(f"{label}: Ländercode muss zweistellig sein (ISO 3166).")
    if _PO_BOX_RE.search(street) and not building:
        raise QrBillError(f"{label}: Postfach-Adresse ohne Strasse ist für die QR-Rechnung unzulässig.")
    _check_charset(name, f"{label}.name")
    _check_charset(street, f"{label}.street")
    _check_charset(building, f"{label}.building")
    _check_charset(postal, f"{label}.postal")
    _check_charset(town, f"{label}.town")
    if len(name) > 70:
        raise QrBillError(f"{label}: Name höchstens 70 Zeichen.")
    if len(street) > 70 or len(building) > 16 or len(postal) > 16 or len(town) > 35:
        raise QrBillError(f"{label}: Adressfeld überschreitet die zulässige Länge.")
    return ["S", name, street, building, postal, town, country]


# --- Payload-Bau -------------------------------------------------------------------------------

def build_qr_payload(bill: QrBill) -> str:
    """Baut den vollständigen SPC-Payload (Typ S) nach SIX IG 2.3.

    Gibt den Payload als CRLF-getrennte Zeichenkette zurück. Wirft ``QrBillError`` bei jeder
    Regelverletzung (Adresstyp K, QRR ohne QR-IBAN, EUR+QRR, Zeichensatz, Betrag, Referenz).
    """
    iban = normalize_iban(bill.iban)
    currency = (bill.currency or "").upper()
    if currency not in ("CHF", "EUR"):
        raise QrBillError("Währung muss CHF oder EUR sein.")

    ref_type = bill.reference_type.upper()
    reference = (bill.reference or "").replace(" ", "")
    if ref_type == "QRR":
        if not is_qr_iban(iban):
            raise QrBillError("QRR-Referenz ist nur mit einer QR-IBAN zulässig.")
        if currency == "EUR":
            raise QrBillError("EUR-Rechnungen dürfen keine QRR-Referenz tragen.")
        if not validate_qrr(reference):
            raise QrBillError("QRR-Referenz ist ungültig (Mod-10).")
    elif ref_type == "SCOR":
        if is_qr_iban(iban):
            raise QrBillError("Mit einer QR-IBAN muss QRR verwendet werden, nicht SCOR.")
        if not validate_scor(reference):
            raise QrBillError("SCOR-Referenz (ISO 11649) ist ungültig.")
    elif ref_type == "NON":
        if is_qr_iban(iban):
            raise QrBillError("Eine QR-IBAN verlangt zwingend eine QRR-Referenz.")
        if reference:
            raise QrBillError("Referenztyp NON darf keine Referenz tragen.")
    else:
        raise QrBillError("Referenztyp muss QRR, SCOR oder NON sein.")

    message = sanitize_for_qr(bill.message).strip()
    billing = sanitize_for_qr(bill.billing_info).strip()
    _check_charset(message, "message")
    _check_charset(billing, "billing_info")
    if len(message) + len(billing) > 140:
        raise QrBillError("Mitteilung und Rechnungsinformationen zusammen höchstens 140 Zeichen.")

    fields: list[str] = [
        "SPC",
        "0200",
        "1",
        iban,
    ]
    fields += _address_fields(bill.creditor, "Gläubiger")
    # Endgläubiger (reserviert, leer):
    fields += ["", "", "", "", "", "", ""]
    fields += [format_amount(bill.amount_rappen), currency]
    fields += _address_fields(bill.debtor, "Schuldner")
    fields += [ref_type, reference]
    fields += [message, _TRAILER]
    if billing:
        fields.append(billing)
    for block in bill.additional_info_blocks:
        clean = sanitize_for_qr(block).strip()
        _check_charset(clean, "additional_info")
        fields.append(clean)

    return _LF.join(fields)
