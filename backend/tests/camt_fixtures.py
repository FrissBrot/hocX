"""Erzeugt camt.053/054-XML für die Tests (F6). Reine Standardbibliothek.

``build_camt053`` baut einen Auszug mit beliebigen Buchungen; die Tests spritzen die (dynamisch
erzeugte) Rechnungsreferenz und den Betrag ein. Die statischen Referenzdateien unter
``tests/fixtures/camt/`` entstehen aus derselben Funktion (siehe ``_write_fixtures``) und dienen den
Parser-Tests (Einzel-, Sammel-, Teil-, Über-, Doppelzahlung, Rückbuchung, EUR).
"""

from __future__ import annotations

from dataclasses import dataclass, field

NS_053 = "urn:iso:std:iso:20022:tech:xsd:camt.053.001.08"
NS_054 = "urn:iso:std:iso:20022:tech:xsd:camt.054.001.08"


@dataclass
class Tx:
    amount: str                       # z. B. "49.95" (positiver Betrag; Vorzeichen über credit)
    credit: bool = True               # CRDT (Gutschrift) oder DBIT (Belastung)
    reference: str | None = None      # strukturierte QRR/SCOR-Referenz
    remittance: str | None = None     # unstrukturierte Mitteilung
    debtor_name: str | None = None     # Zahler (bei Gutschrift)
    debtor_iban: str | None = None
    acct_svcr_ref: str | None = None
    currency: str = "CHF"


@dataclass
class Entry:
    txs: list[Tx] = field(default_factory=list)
    reversal: bool = False
    booking_date: str = "2027-01-15"
    value_date: str = "2027-01-15"
    acct_svcr_ref: str | None = None
    # Sammelbuchung ohne TxDtls: dann zählt amount_total/credit der Ntry selbst.
    amount_total: str | None = None
    credit: bool = True
    currency: str = "CHF"


def _esc(value: str) -> str:
    return value.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _tx_xml(tx: Tx) -> str:
    cd = "CRDT" if tx.credit else "DBIT"
    parts = [f'<Amt Ccy="{tx.currency}">{tx.amount}</Amt>', f"<CdtDbtInd>{cd}</CdtDbtInd>"]
    refs = []
    if tx.acct_svcr_ref:
        refs.append(f"<AcctSvcrRef>{_esc(tx.acct_svcr_ref)}</AcctSvcrRef>")
    if refs:
        parts.append("<Refs>" + "".join(refs) + "</Refs>")
    rmt = []
    if tx.reference:
        rmt.append(f"<Strd><CdtrRefInf><Ref>{_esc(tx.reference)}</Ref></CdtrRefInf></Strd>")
    if tx.remittance:
        rmt.append(f"<Ustrd>{_esc(tx.remittance)}</Ustrd>")
    if rmt:
        parts.append("<RmtInf>" + "".join(rmt) + "</RmtInf>")
    related = []
    if tx.debtor_name:
        related.append(f"<Dbtr><Nm>{_esc(tx.debtor_name)}</Nm></Dbtr>")
    if tx.debtor_iban:
        related.append(f"<DbtrAcct><Id><IBAN>{_esc(tx.debtor_iban)}</IBAN></Id></DbtrAcct>")
    if related:
        parts.append("<RltdPties>" + "".join(related) + "</RltdPties>")
    return "<TxDtls>" + "".join(parts) + "</TxDtls>"


def _entry_xml(entry: Entry) -> str:
    out = ["<Ntry>"]
    if entry.amount_total is not None:
        out.append(f'<Amt Ccy="{entry.currency}">{entry.amount_total}</Amt>')
        out.append(f"<CdtDbtInd>{'CRDT' if entry.credit else 'DBIT'}</CdtDbtInd>")
    if entry.reversal:
        out.append("<RvslInd>true</RvslInd>")
    out.append("<Sts><Cd>BOOK</Cd></Sts>")
    out.append(f"<BookgDt><Dt>{entry.booking_date}</Dt></BookgDt>")
    out.append(f"<ValDt><Dt>{entry.value_date}</Dt></ValDt>")
    if entry.acct_svcr_ref:
        out.append(f"<AcctSvcrRef>{_esc(entry.acct_svcr_ref)}</AcctSvcrRef>")
    if entry.txs:
        out.append("<NtryDtls>" + "".join(_tx_xml(tx) for tx in entry.txs) + "</NtryDtls>")
    out.append("</Ntry>")
    return "".join(out)


def build_camt053(entries: list[Entry], *, iban: str = "CH4431999123000889012", msg_id: str = "MSG-TEST-1",
                  namespace: str = NS_053, period_from: str = "2027-01-01", period_to: str = "2027-01-31") -> bytes:
    container = "BkToCstmrStmt" if "camt.053" in namespace else "BkToCstmrDbtCdtNtfctn"
    stmt_tag = "Stmt" if "camt.053" in namespace else "Ntfctn"
    body = "".join(_entry_xml(entry) for entry in entries)
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        f'<Document xmlns="{namespace}">'
        f"<{container}>"
        f"<GrpHdr><MsgId>{_esc(msg_id)}</MsgId><CreDtTm>2027-02-01T00:00:00</CreDtTm></GrpHdr>"
        f"<{stmt_tag}>"
        f"<Id>STMT-1</Id>"
        f"<Acct><Id><IBAN>{iban}</IBAN></Id></Acct>"
        f"<FrToDt><FrDtTm>{period_from}T00:00:00</FrDtTm><ToDtTm>{period_to}T23:59:59</ToDtTm></FrToDt>"
        f"{body}"
        f"</{stmt_tag}>"
        f"</{container}>"
        "</Document>"
    )
    return xml.encode("utf-8")


# ── Angriffs-/Grenzfall-Nutzlasten (Parser-Sicherheit) ────────────────────────────────────────

XXE_PAYLOAD = (
    '<?xml version="1.0"?>'
    '<!DOCTYPE Document [<!ENTITY xxe SYSTEM "file:///etc/passwd">]>'
    f'<Document xmlns="{NS_053}"><BkToCstmrStmt><GrpHdr><MsgId>&xxe;</MsgId></GrpHdr></BkToCstmrStmt></Document>'
).encode("utf-8")

BILLION_LAUGHS = (
    '<?xml version="1.0"?>'
    '<!DOCTYPE lolz [<!ENTITY lol "lol">'
    '<!ENTITY lol2 "&lol;&lol;&lol;&lol;&lol;&lol;&lol;&lol;&lol;&lol;">'
    '<!ENTITY lol3 "&lol2;&lol2;&lol2;&lol2;&lol2;&lol2;&lol2;&lol2;&lol2;&lol2;">]>'
    f'<Document xmlns="{NS_053}"><BkToCstmrStmt><GrpHdr><MsgId>&lol3;</MsgId></GrpHdr></BkToCstmrStmt></Document>'
).encode("utf-8")

EXTERNAL_DTD = (
    '<?xml version="1.0"?>'
    '<!DOCTYPE Document SYSTEM "http://example.invalid/evil.dtd">'
    f'<Document xmlns="{NS_053}"><BkToCstmrStmt><GrpHdr><MsgId>x</MsgId></GrpHdr></BkToCstmrStmt></Document>'
).encode("utf-8")

WRONG_NAMESPACE = build_camt053(
    [Entry(txs=[Tx(amount="10.00", reference="210000000003139471430009017")])],
    namespace="urn:iso:std:iso:20022:tech:xsd:camt.053.001.04",
)


if __name__ == "__main__":  # Referenzdateien schreiben: python3 backend/tests/camt_fixtures.py
    import pathlib

    out = pathlib.Path(__file__).with_name("fixtures") / "camt"
    out.mkdir(parents=True, exist_ok=True)
    ref = "210000000003139471430009017"
    files = {
        "single_payment.xml": build_camt053([Entry(acct_svcr_ref="ACCTSVCR-1", txs=[
            Tx(amount="49.95", reference=ref, debtor_name="Pia Muster", debtor_iban="CH9300762011623852957")])]),
        "batch_payment.xml": build_camt053([Entry(amount_total="100.00", acct_svcr_ref="BATCH-1", txs=[
            Tx(amount="40.00", reference=ref, debtor_name="A"),
            Tx(amount="60.00", reference="210000000003139471430009018", debtor_name="B")])]),
        "partial_payment.xml": build_camt053([Entry(acct_svcr_ref="PART-1", txs=[Tx(amount="20.00", reference=ref)])]),
        "over_payment.xml": build_camt053([Entry(acct_svcr_ref="OVER-1", txs=[Tx(amount="60.00", reference=ref)])]),
        "double_payment.xml": build_camt053([Entry(acct_svcr_ref="DBL-1", txs=[Tx(amount="49.95", reference=ref)])]),
        "reversal.xml": build_camt053([Entry(reversal=True, acct_svcr_ref="REV-1", txs=[
            Tx(amount="49.95", credit=False, reference=ref)])]),
        "eur_payment.xml": build_camt053([Entry(acct_svcr_ref="EUR-1", txs=[
            Tx(amount="49.95", reference=ref, currency="EUR")])]),
    }
    for name, content in files.items():
        (out / name).write_bytes(content)
    print(f"wrote {len(files)} fixtures to {out}")
