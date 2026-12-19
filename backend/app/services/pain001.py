"""pain.001.001.09-Bauer (ISO 20022 / Swiss Payment Standards) für ausgehende Zahlungsaufträge.

Dieser Modul erzeugt aus einem Zahlungsauftrag (``payment_order`` + ``payment_order_line``) die
XML-Datei «Kundenauftrag Überweisung» (``pain.001.001.09``), die der Nutzer **selbst** in sein
E-Banking hochlädt. hocX sendet **nichts** an die Bank und spricht keinen externen Dienst an - es
wird nur XML erzeugt und zum Download angeboten (Gegenstück zum QR-Zahlteil ``qr_bill.py`` F4, dort
EMPFANGEN wir, hier ZAHLEN wir aus).

Strikt nach der ISO-20022-Nachricht ``pain.001.001.09`` (``urn:iso:std:iso:20022:tech:xsd``) und den
Swiss Payment Standards (SPS). Aufbau:

* ``GrpHdr`` – MsgId (eindeutig, ≤35), CreDtTm, NbOfTxs (Summe aller Zeilen), CtrlSum (Summe aller
  Beträge), InitgPty (Verein).
* genau eine ``PmtInf`` je Auftrag – PmtInfId, PmtMtd ``TRF``, NbOfTxs/CtrlSum, ReqdExctnDt (Datum),
  Dbtr (Verein), DbtrAcct (IBAN des Vereins-Geldkontos), DbtrAgt (aus der Schweizer IID der
  Debitor-IBAN abgeleitet, ClrSysMmbId/CHBCC – die Bank ist eindeutig in der IBAN enthalten).
* je Zahlungszeile eine ``CdtTrfTxInf`` – EndToEndId, InstdAmt (CHF, zwei Nachkommastellen aus den
  Rappen), Cdtr (Empfänger, strukturierte Adresse) + CdtrAcct (IBAN/QR-IBAN) und RmtInf:
    - QR-IBAN  → ``Strd/CdtrRefInf`` mit ``Prtry=QRR`` und 27-stelliger QR-Referenz (Mod-10).
    - normale IBAN + Referenz → ``Strd/CdtrRefInf`` mit ``Cd=SCOR`` und ISO-11649-Referenz (RF…).
    - sonst → ``Ustrd`` (unstrukturierte Mitteilung). Strukturiert und unstrukturiert schliessen
      sich je Zahlung aus (SPS).

Beträge sind durchgehend Rappen-Ganzzahlen; die Dezimaldarstellung entsteht genau einmal hier.
IBAN-Prüfziffer, QR-/SCOR-Referenz und der Zeichensatz werden gegen die Regeln aus ``qr_bill`` (SIX
IG) geprüft; jeder Regelverstoss ist ein ``Pain001Error`` (abgeleitet von ``ValueError`` →
kuratiert, keine Fehlerprotokoll-Zeile). Das XML wird mit ``lxml`` gebaut, das Sonderzeichen
(``& < >``) normgerecht maskiert; es wird nie per String-Interpolation zusammengesetzt.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal

from lxml import etree

from app.services import qr_bill

# Namespace der ISO-Nachricht pain.001.001.09.
NAMESPACE = "urn:iso:std:iso:20022:tech:xsd:pain.001.001.09"
_XSI = "http://www.w3.org/2001/XMLSchema-instance"
_QNS = f"{{{NAMESPACE}}}"

# SPS/ISO-Feldlängen.
_MAX_ID = 35          # MsgId, PmtInfId, EndToEndId, Ref (Max35Text)
_MAX_NAME = 70        # Cdtr/Dbtr Nm (SPS: 70, nicht die ISO-140)
_MAX_USTRD = 140      # unstrukturierte Mitteilung
_MAX_STREET = 70
_MAX_BLDG = 16
_MAX_POSTAL = 16
_MAX_TOWN = 35

# Schweizer Clearing-System (BC-/IID-Nummer) in ExternalClearingSystemIdentification1Code.
_CH_CLEARING = "CHBCC"

# Zulässige Zeichen für die reinen Identifikatoren (MsgId/PmtInfId/EndToEndId): SPS-Zeichensatz der
# Referenzfelder, konservativ auf alphanumerisch plus Punkt/Bindestrich begrenzt.
_ID_RE = re.compile(r"^[A-Za-z0-9.\-]{1,35}$")


class Pain001Error(ValueError):
    """Fachlicher Fehler beim Bau der pain.001 (ValueError = kuratiert, nicht ins Fehlerprotokoll)."""


# --- Datenmodell (rein, ohne DB) ----------------------------------------------------------------

@dataclass(frozen=True)
class Pain001Address:
    name: str
    postal_code: str
    town: str
    country: str = "CH"
    street: str = ""
    building_number: str = ""


@dataclass(frozen=True)
class Pain001Line:
    end_to_end_id: str
    creditor: Pain001Address
    creditor_iban: str
    amount_rappen: int
    reference_type: str  # QRR | SCOR | NON
    reference: str = ""
    message: str = ""


@dataclass(frozen=True)
class Pain001Order:
    message_id: str
    payment_info_id: str
    initiating_party: str
    debtor_name: str
    debtor_iban: str
    requested_execution_date: date
    lines: tuple[Pain001Line, ...]
    creation_datetime: datetime | None = None
    currency: str = "CHF"
    debtor_address: Pain001Address | None = None


# --- Hilfen -------------------------------------------------------------------------------------

def _clean_text(value: str | None, *, field_name: str, max_len: int, required: bool = False) -> str:
    text = qr_bill.sanitize_for_qr(value).strip()
    if not text:
        if required:
            raise Pain001Error(f"Feld {field_name!r} fehlt.")
        return ""
    bad = {ch for ch in text if ch not in qr_bill._ALLOWED_CHARS}
    if bad:
        shown = ", ".join(sorted(repr(c) for c in bad))
        raise Pain001Error(f"Feld {field_name!r} enthält unzulässige Zeichen: {shown}")
    if len(text) > max_len:
        raise Pain001Error(f"Feld {field_name!r} ist länger als {max_len} Zeichen.")
    return text


def _check_id(value: str, field_name: str) -> str:
    raw = (value or "").strip()
    if not _ID_RE.fullmatch(raw):
        raise Pain001Error(f"{field_name} muss 1-35 Zeichen aus [A-Za-z0-9.-] sein.")
    return raw


def _normalize_iban(iban: str) -> str:
    """IBAN-Grundform (CH/LI, 21 Stellen, Mod-97) prüfen; QrBillError → Pain001Error (kuratiert)."""
    try:
        return qr_bill.normalize_iban(iban)
    except qr_bill.QrBillError as exc:
        raise Pain001Error(str(exc)) from exc


def _is_qr_iban(iban: str) -> bool:
    try:
        return qr_bill.is_qr_iban(iban)
    except qr_bill.QrBillError as exc:
        raise Pain001Error(str(exc)) from exc


def format_amount_chf(amount_rappen: int) -> str:
    """Rappen-Ganzzahl → CHF-Dezimaldarstellung mit genau zwei Nachkommastellen (Punkt)."""
    if not isinstance(amount_rappen, int) or isinstance(amount_rappen, bool):
        raise Pain001Error("Betrag muss ein Rappen-Integer sein.")
    if amount_rappen < 1 or amount_rappen > 99_999_999_999:
        raise Pain001Error("Betrag muss zwischen 0.01 und 999999999.99 liegen.")
    return f"{amount_rappen // 100}.{amount_rappen % 100:02d}"


def swiss_iid(iban: str) -> str:
    """Schweizer Institut-ID (BC-/IID-Nummer): Stellen 5-9 der CH/LI-IBAN (fünf Ziffern)."""
    raw = _normalize_iban(iban)  # prüft CH/LI, 21 Stellen, Mod-97
    iid = raw[4:9]
    if not iid.isdigit():
        raise Pain001Error("IBAN enthält keine gültige Schweizer Institut-ID.")
    return iid


def _sub(parent: etree._Element, tag: str) -> etree._Element:
    return etree.SubElement(parent, _QNS + tag)


def _leaf(parent: etree._Element, tag: str, text: str) -> etree._Element:
    el = _sub(parent, tag)
    el.text = text
    return el


def _address(parent: etree._Element, addr: Pain001Address, label: str) -> None:
    name = _clean_text(addr.name, field_name=f"{label}.name", max_len=_MAX_NAME, required=True)
    _leaf(parent, "Nm", name)
    pstl = _sub(parent, "PstlAdr")
    street = _clean_text(addr.street, field_name=f"{label}.street", max_len=_MAX_STREET)
    building = _clean_text(addr.building_number, field_name=f"{label}.building", max_len=_MAX_BLDG)
    postal = _clean_text(addr.postal_code, field_name=f"{label}.postal", max_len=_MAX_POSTAL, required=True)
    town = _clean_text(addr.town, field_name=f"{label}.town", max_len=_MAX_TOWN, required=True)
    country = (addr.country or "").strip().upper()
    if not re.fullmatch(r"[A-Z]{2}", country):
        raise Pain001Error(f"{label}: Ländercode muss zweistellig sein (ISO 3166).")
    # Reihenfolge nach PostalAddress24 (StrtNm, BldgNb, PstCd, TwnNm, Ctry) - strukturiert (SPS 2022+).
    if street:
        _leaf(pstl, "StrtNm", street)
    if building:
        _leaf(pstl, "BldgNb", building)
    _leaf(pstl, "PstCd", postal)
    _leaf(pstl, "TwnNm", town)
    _leaf(pstl, "Ctry", country)


def _remittance(parent: etree._Element, line: Pain001Line) -> None:
    ref_type = (line.reference_type or "NON").upper()
    iban = _normalize_iban(line.creditor_iban)
    is_qr = _is_qr_iban(iban)
    reference = (line.reference or "").replace(" ", "")

    if ref_type == "QRR":
        if not is_qr:
            raise Pain001Error("QRR-Referenz nur mit einer QR-IBAN (IID 30000-31999).")
        if not qr_bill.validate_qrr(reference):
            raise Pain001Error("QRR-Referenz ist ungültig (Mod-10).")
        rmt = _sub(parent, "RmtInf")
        strd = _sub(rmt, "Strd")
        cdtr_ref = _sub(strd, "CdtrRefInf")
        tp = _sub(cdtr_ref, "Tp")
        cd_or = _sub(tp, "CdOrPrtry")
        _leaf(cd_or, "Prtry", "QRR")
        _leaf(cdtr_ref, "Ref", reference)
    elif ref_type == "SCOR":
        if is_qr:
            raise Pain001Error("Mit einer QR-IBAN ist QRR zu verwenden, nicht SCOR.")
        if not qr_bill.validate_scor(reference):
            raise Pain001Error("SCOR-Referenz (ISO 11649) ist ungültig.")
        rmt = _sub(parent, "RmtInf")
        strd = _sub(rmt, "Strd")
        cdtr_ref = _sub(strd, "CdtrRefInf")
        tp = _sub(cdtr_ref, "Tp")
        cd_or = _sub(tp, "CdOrPrtry")
        _leaf(cd_or, "Cd", "SCOR")
        _leaf(cdtr_ref, "Ref", reference)
    elif ref_type == "NON":
        if is_qr:
            raise Pain001Error("Eine QR-IBAN verlangt eine QRR-Referenz.")
        if reference:
            raise Pain001Error("Referenztyp NON darf keine Referenz tragen.")
        # Unstrukturierte Mitteilung nur beim Typ NON (bei QRR/SCOR schliesst Strd ein Ustrd aus und
        # eine mitgegebene Mitteilung würde sonst stumm verworfen).
        message = _clean_text(line.message, field_name="Zeile.message", max_len=_MAX_USTRD)
        if message:
            rmt = _sub(parent, "RmtInf")
            _leaf(rmt, "Ustrd", message)
    else:
        raise Pain001Error("Referenztyp muss QRR, SCOR oder NON sein.")


def _debtor_agent(parent: etree._Element, debtor_iban: str) -> None:
    # Die Debitor-Bank ist in der IBAN eindeutig enthalten; wir füllen ClrSysMmbId aus der IID
    # (Schweizer BC-/Clearing-Nummer), kein BIC nötig. DbtrAgt ist in pain.001.001.09 Pflicht.
    agt = _sub(parent, "DbtrAgt")
    fin = _sub(agt, "FinInstnId")
    clr = _sub(fin, "ClrSysMmbId")
    sys = _sub(clr, "ClrSysId")
    _leaf(sys, "Cd", _CH_CLEARING)
    _leaf(clr, "MmbId", swiss_iid(debtor_iban))


# --- Bau ----------------------------------------------------------------------------------------

def build_pain001_xml(order: Pain001Order) -> bytes:
    """Baut die vollständige pain.001.001.09-Datei als UTF-8-Bytes (mit XML-Deklaration).

    Wirft ``Pain001Error`` bei jeder Regelverletzung (Währung, IBAN, Referenz, Zeichensatz, Betrag,
    leerer Auftrag). Die Beträge werden aus den Rappen genau einmal in CHF-Dezimalform gebracht.
    """
    currency = (order.currency or "").upper()
    if currency != "CHF":
        raise Pain001Error("Release 1.18: Zahlungsauftrag nur in CHF.")
    if not order.lines:
        raise Pain001Error("Zahlungsauftrag ohne Zeilen.")

    msg_id = _check_id(order.message_id, "MsgId")
    pmt_inf_id = _check_id(order.payment_info_id, "PmtInfId")
    debtor_iban = _normalize_iban(order.debtor_iban)
    # Von einer QR-IBAN kann man nicht belasten; ihre virtuelle IID (3xxxx) wäre kein echtes
    # Clearing-Mitglied und die Bank würde die Datei ablehnen. Früh und deutlich ablehnen.
    if _is_qr_iban(debtor_iban):
        raise Pain001Error("Das Vereinskonto (Debitor) darf keine QR-IBAN sein.")
    created = order.creation_datetime or datetime.now().astimezone()

    total_rappen = 0
    for line in order.lines:
        format_amount_chf(line.amount_rappen)  # validiert Grenzen je Zeile
        total_rappen += line.amount_rappen
    if total_rappen < 1 or total_rappen > 99_999_999_999:
        raise Pain001Error("Gesamtbetrag ausserhalb des zulässigen Bereichs.")
    ctrl_sum = f"{Decimal(total_rappen) / Decimal(100):.2f}"
    nb_tx = str(len(order.lines))

    root = etree.Element(_QNS + "Document", nsmap={None: NAMESPACE, "xsi": _XSI})
    root.set(f"{{{_XSI}}}schemaLocation", f"{NAMESPACE} pain.001.001.09.xsd")
    cstmr = _sub(root, "CstmrCdtTrfInitn")

    # --- GrpHdr ---
    grp = _sub(cstmr, "GrpHdr")
    _leaf(grp, "MsgId", msg_id)
    _leaf(grp, "CreDtTm", created.replace(microsecond=0).isoformat())
    _leaf(grp, "NbOfTxs", nb_tx)
    _leaf(grp, "CtrlSum", ctrl_sum)
    initg = _sub(grp, "InitgPty")
    _leaf(initg, "Nm", _clean_text(order.initiating_party, field_name="InitgPty", max_len=_MAX_NAME, required=True))

    # --- PmtInf (genau eine je Auftrag) ---
    pmt = _sub(cstmr, "PmtInf")
    _leaf(pmt, "PmtInfId", pmt_inf_id)
    _leaf(pmt, "PmtMtd", "TRF")
    _leaf(pmt, "BtchBookg", "true")
    _leaf(pmt, "NbOfTxs", nb_tx)
    _leaf(pmt, "CtrlSum", ctrl_sum)
    reqd = _sub(pmt, "ReqdExctnDt")
    _leaf(reqd, "Dt", order.requested_execution_date.isoformat())
    dbtr = _sub(pmt, "Dbtr")
    if order.debtor_address is not None:
        _address(dbtr, order.debtor_address, "Dbtr")
    else:
        _leaf(dbtr, "Nm", _clean_text(order.debtor_name, field_name="Dbtr.name", max_len=_MAX_NAME, required=True))
    dbtr_acct = _sub(pmt, "DbtrAcct")
    dbtr_acct_id = _sub(dbtr_acct, "Id")
    _leaf(dbtr_acct_id, "IBAN", debtor_iban)
    _debtor_agent(pmt, debtor_iban)

    # --- CdtTrfTxInf je Zeile ---
    for line in order.lines:
        tx = _sub(pmt, "CdtTrfTxInf")
        pmt_id = _sub(tx, "PmtId")
        _leaf(pmt_id, "EndToEndId", _check_id(line.end_to_end_id, "EndToEndId"))
        amt = _sub(tx, "Amt")
        instd = _leaf(amt, "InstdAmt", format_amount_chf(line.amount_rappen))
        instd.set("Ccy", currency)
        cdtr_iban = _normalize_iban(line.creditor_iban)
        cdtr = _sub(tx, "Cdtr")
        _address(cdtr, line.creditor, "Cdtr")
        cdtr_acct = _sub(tx, "CdtrAcct")
        cdtr_acct_id = _sub(cdtr_acct, "Id")
        _leaf(cdtr_acct_id, "IBAN", cdtr_iban)
        _remittance(tx, line)

    return etree.tostring(root, xml_declaration=True, encoding="UTF-8", pretty_print=True)
