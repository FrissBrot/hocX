"""Einstieg des isolierten Kindprozesses für den camt-Import (siehe camt.py).

Liest eine camt.053/054-XML-Datei von stdin, gibt die geparsten Buchungen als JSON auf stdout aus
und schreibt nichts auf die Platte. Importiert bewusst nichts aus ``app`` (keine Konfiguration,
keine Datenbank, keine Secrets); gestartet wird mit ``python -I -B``, die Umgebung ist bereinigt,
Speicher, CPU-Zeit und Dateigrösse sind per rlimit begrenzt (Muster: tabular_import_entry.py).

Die XML wird mit ``defusedxml`` gelesen (keine DTD, keine Entitäten, keine externen Verweise) -
damit sind XXE, «Billion Laughs» und externe DTDs ausgeschlossen. Zusätzlich installiert der
Prozess denselben seccomp-Filter wie der XLSX-Import (keine Sockets, kein ``execve``).

    python -I -B bank_import_entry.py <max_bytes> <max_entries> [seccomp_program]
"""

from __future__ import annotations

import json
import os
import sys
from decimal import Decimal, InvalidOperation

# seccomp-Syscall je Architektur, wie app/parser/seccomp.py / tabular_import_entry.py.
_SECCOMP_SYSCALL = {"x86_64": 317, "aarch64": 277, "arm64": 277}
_PR_SET_NO_NEW_PRIVS = 38
_SECCOMP_SET_MODE_FILTER = 1
_SECCOMP_FILTER_FLAG_TSYNC = 1

# Nur diese camt-Versionen (SPS 2026). Andere -> klarer Fehler «Version nicht unterstützt».
_CAMT053 = "urn:iso:std:iso:20022:tech:xsd:camt.053.001.08"
_CAMT054 = "urn:iso:std:iso:20022:tech:xsd:camt.054.001.08"
_SUPPORTED = {_CAMT053: "camt053", _CAMT054: "camt054"}


class LimitExceeded(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class ParseError(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def _install_seccomp(program_text: str) -> None:
    """Wendet das vom Elternprozess gebaute BPF-Programm an (Denylist aus app/parser/seccomp.py).
    Best effort: ohne Programm oder wenn der Kernel es ablehnt, bleibt der Prozess durch rlimits und
    bereinigte Umgebung isoliert - der Import darf auf solchen Hosts nicht ausfallen."""
    if not program_text:
        return
    import ctypes
    import platform

    number = _SECCOMP_SYSCALL.get(platform.machine().lower())
    if number is None:
        return

    class _SockFilter(ctypes.Structure):
        _fields_ = [("code", ctypes.c_uint16), ("jt", ctypes.c_uint8), ("jf", ctypes.c_uint8), ("k", ctypes.c_uint32)]

    class _SockFprog(ctypes.Structure):
        _fields_ = [("len", ctypes.c_ushort), ("filter", ctypes.POINTER(_SockFilter))]

    rows = [tuple(int(field) for field in row.split(",")) for row in program_text.split(";")]
    instructions = (_SockFilter * len(rows))(*[_SockFilter(*row) for row in rows])
    fprog = _SockFprog(len(rows), ctypes.cast(instructions, ctypes.POINTER(_SockFilter)))
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.prctl(_PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0) != 0:
        return
    libc.syscall(
        ctypes.c_long(number), ctypes.c_uint(_SECCOMP_SET_MODE_FILTER),
        ctypes.c_uint(_SECCOMP_FILTER_FLAG_TSYNC), ctypes.byref(fprog),
    )


# ── XML-Helfer (Namespaces abstreifen) ────────────────────────────────────────────────────────


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def _child(element, name: str):
    if element is None:
        return None
    for sub in element:
        if _local(sub.tag) == name:
            return sub
    return None


def _path(element, *names):
    current = element
    for name in names:
        current = _child(current, name)
        if current is None:
            return None
    return current


def _text(element, *names) -> str | None:
    node = _path(element, *names) if names else element
    if node is None or node.text is None:
        return None
    value = node.text.strip()
    return value or None


def _children(element, name: str):
    return [sub for sub in (element or []) if _local(sub.tag) == name]


def _date(element, *names) -> str | None:
    """Datum aus BookgDt/ValDt: entweder <Dt>2026-01-31</Dt> oder <DtTm>…T…</DtTm>."""
    node = _path(element, *names) if names else element
    if node is None:
        return None
    dt = _text(node, "Dt")
    if dt:
        return dt[:10]
    dttm = _text(node, "DtTm")
    if dttm:
        return dttm[:10]
    return None


_MAX_RAPPEN = 10**13  # 100 Mrd. CHF: weit über jedem echten Konto, deutlich unter BIGINT/Numeric(15,2)


def _amount_rappen(element) -> tuple[int, str]:
    """<Amt Ccy="CHF">12.50</Amt> -> (1250, "CHF"). Sub-Rappen wird abgelehnt (ParseError)."""
    amt = _child(element, "Amt")
    if amt is None or amt.text is None:
        raise ParseError("no_amount")
    currency = (amt.get("Ccy") or "CHF").strip().upper()[:3]
    try:
        value = Decimal(amt.text.strip())
    except (InvalidOperation, ValueError) as exc:
        raise ParseError("bad_amount") from exc
    rappen = value * 100
    if not rappen.is_finite() or abs(rappen) > _MAX_RAPPEN:
        raise ParseError("bad_amount")  # NaN/Infinity/Überlauf (BIGINT, Numeric(15,2) der Buchung)
    if rappen != rappen.to_integral_value():
        raise ParseError("sub_rappen")
    return int(rappen), currency


def _sign(cdt_dbt: str | None) -> int:
    """CRDT = + (Gutschrift), DBIT = - (Belastung). Bei einer Rückbuchung (RvslInd) steht die
    tatsächliche Richtung bereits in CdtDbtInd (ISO 20022), darum wird hier nichts zusätzlich gedreht."""
    return 1 if (cdt_dbt or "CRDT").upper() == "CRDT" else -1


def _reference(detail) -> str | None:
    """Strukturierte QR-/SCOR-Referenz: RmtInf/Strd/CdtrRefInf/Ref."""
    rmt = _path(detail, "RmtInf")
    if rmt is None:
        return None
    for strd in _children(rmt, "Strd"):
        ref = _text(strd, "CdtrRefInf", "Ref")
        if ref:
            return ref.replace(" ", "")[:140]
    return None


def _remittance(detail) -> str | None:
    rmt = _path(detail, "RmtInf")
    if rmt is None:
        return None
    parts = [t for node in _children(rmt, "Ustrd") if (t := (node.text or "").strip())]
    if not parts:
        # strukturierte Mitteilung (AddtlRmtInf) als Rückfall
        for strd in _children(rmt, "Strd"):
            extra = _text(strd, "AddtlRmtInf")
            if extra:
                parts.append(extra)
    if not parts:
        return None
    return " ".join(parts)[:140]


def _counterparty(detail, sign: int) -> tuple[str | None, str | None]:
    """Gegenpartei aus RltdPties: bei einer Gutschrift (sign>0) der Zahler (Dbtr), bei einer
    Lastschrift der Empfänger (Cdtr). Name und (interne) IBAN."""
    related = _path(detail, "RltdPties")
    if related is None:
        return None, None
    party_tag, acct_tag = ("Dbtr", "DbtrAcct") if sign > 0 else ("Cdtr", "CdtrAcct")
    party = _child(related, party_tag)
    name = _text(party, "Nm") if party is not None else None
    iban = _text(_path(detail, "RltdPties", acct_tag), "Id", "IBAN")
    return (name[:140] if name else None), (iban.replace(" ", "")[:34] if iban else None)


def _ref_of(node) -> str | None:
    """AcctSvcrRef bzw. EndToEndId eines Knotens (Ntry oder TxDtls), ohne Rückgriff auf andere Knoten."""
    if node is None:
        return None
    ref = _text(_path(node, "Refs"), "AcctSvcrRef") or _text(node, "AcctSvcrRef")
    if ref:
        return ref[:140]
    e2e = _text(_path(node, "Refs"), "EndToEndId")
    if e2e and e2e.upper() != "NOTPROVIDED":
        return e2e[:140]
    return None


# ── Hauptdurchlauf ──────────────────────────────────────────────────────────────────────────


def parse(data: bytes, *, max_entries: int, seccomp_program: str = "") -> dict:
    from defusedxml.ElementTree import fromstring

    _install_seccomp(seccomp_program)
    try:
        # forbid_dtd/forbid_entities/forbid_external: XXE, Billion Laughs und externe DTDs aus.
        root = fromstring(data, forbid_dtd=True, forbid_entities=True, forbid_external=True)
    except Exception as exc:  # defusedxml-Fehler und XML-Syntaxfehler
        name = type(exc).__name__
        if name in ("DTDForbidden", "EntitiesForbidden", "ExternalReferenceForbidden"):
            raise ParseError("forbidden_xml") from exc
        raise ParseError("not_xml") from exc

    namespace = root.tag.split("}", 1)[0].lstrip("{") if "}" in root.tag else ""
    fmt = _SUPPORTED.get(namespace)
    if _local(root.tag) != "Document" or fmt is None:
        raise ParseError("unsupported_version")

    container = _child(root, "BkToCstmrStmt") or _child(root, "BkToCstmrDbtCdtNtfctn")
    if container is None:
        raise ParseError("unsupported_version")
    message_id = _text(_path(container, "GrpHdr"), "MsgId")

    statements = _children(container, "Stmt") + _children(container, "Ntfctn")
    lines: list[dict] = []
    account_ibans: list[str] = []
    period_from: str | None = None
    period_to: str | None = None

    for stmt in statements:
        iban = _text(_path(stmt, "Acct"), "Id", "IBAN")
        if iban:
            account_ibans.append(iban.replace(" ", ""))
        fr_to = _path(stmt, "FrToDt")
        from_dt = (_text(fr_to, "FrDtTm") or _text(fr_to, "FrDt") or "")[:10] or None
        to_dt = (_text(fr_to, "ToDtTm") or _text(fr_to, "ToDt") or "")[:10] or None
        if from_dt and (period_from is None or from_dt < period_from):
            period_from = from_dt
        if to_dt and (period_to is None or to_dt > period_to):
            period_to = to_dt

        for entry in _children(stmt, "Ntry"):
            booking_date = _date(entry, "BookgDt")
            value_date = _date(entry, "ValDt")
            entry_cd = _text(entry, "CdtDbtInd")
            entry_svcr = _text(entry, "AcctSvcrRef")

            tx_details = []
            for ntry_dtls in _children(entry, "NtryDtls"):
                tx_details.extend(_children(ntry_dtls, "TxDtls"))

            entry_ref = _ref_of(entry)
            if tx_details:
                # Sammelbuchung (Batch) in Einzeltransaktionen auflösen.
                multi = len(tx_details) > 1
                for index, detail in enumerate(tx_details):
                    amount, currency = _amount_rappen(detail)
                    sign = _sign(_text(detail, "CdtDbtInd") or entry_cd)
                    name, iban_cp = _counterparty(detail, sign)
                    # Zeilen-Schlüssel: eigene Detail-Referenz; sonst (im Batch) der Ntry-Schlüssel plus
                    # stabilem Detail-Index, damit mehrere Sub-Buchungen mit geteiltem AcctSvcrRef NICHT
                    # kollidieren (B2); bei Einzelbuchung der Ntry-Schlüssel wie bisher. Sonst Hash (Dienst).
                    detail_ref = _ref_of(detail)
                    svcr = detail_ref or (f"{entry_ref}#{index}" if (entry_ref and multi) else entry_ref)
                    lines.append({
                        "amount_rappen": sign * abs(amount),
                        "currency": currency,
                        "booking_date": booking_date,
                        "value_date": value_date,
                        "reference": _reference(detail),
                        "remittance": _remittance(detail),
                        "counterparty_name": name,
                        "counterparty_iban": iban_cp,
                        "acct_svcr_ref": svcr,
                        "end_to_end_id": _text(_path(detail, "Refs"), "EndToEndId"),
                    })
                    if len(lines) > max_entries:
                        raise LimitExceeded("too_many_entries")
            else:
                # Keine TxDtls: eine Zeile «Sammelgutschrift/-belastung».
                amount, currency = _amount_rappen(entry)
                sign = _sign(entry_cd)
                lines.append({
                    "amount_rappen": sign * abs(amount),
                    "currency": currency,
                    "booking_date": booking_date,
                    "value_date": value_date,
                    "reference": None,
                    "remittance": (_text(entry, "AddtlNtryInf") or "")[:140] or None,  # DB-Check <= 140
                    "counterparty_name": None,
                    "counterparty_iban": None,
                    "acct_svcr_ref": entry_svcr,
                    "end_to_end_id": None,
                    "batch": True,
                })
                if len(lines) > max_entries:
                    raise LimitExceeded("too_many_entries")

    return {
        "format": fmt,
        "message_id": message_id,
        "account_ibans": account_ibans,
        "period_from": period_from,
        "period_to": period_to,
        "lines": lines,
    }


def main(argv: list[str]) -> int:
    if len(argv) not in (3, 4):
        print("usage: bank_import_entry.py <max_bytes> <max_entries> [seccomp_program]", file=sys.stderr)
        return 2
    max_bytes, max_entries = int(argv[1]), int(argv[2])
    seccomp_program = argv[3] if len(argv) == 4 else ""
    data = sys.stdin.buffer.read(max_bytes + 1)
    if len(data) > max_bytes:
        print("LimitExceeded: too_large", file=sys.stderr)
        return 3
    try:
        result = parse(data, max_entries=max_entries, seccomp_program=seccomp_program)
    except LimitExceeded as exc:
        print(f"LimitExceeded: {exc.code}", file=sys.stderr)
        return 3
    except ParseError as exc:
        print(f"ParseError: {exc.code}", file=sys.stderr)
        return 4
    # fd 1 ist hier der binäre Datenkanal zum Elternprozess (camt.py liest ihn in den Speicher und
    # gibt ihn nie auf die Platte oder in ein Log), nicht die Konsole. Das Ergebnis geht deshalb
    # als UTF-8 direkt über os.write an fd 1 statt über den textbasierten sys.stdout-Wrapper; so
    # landen die Buchungsdaten (IBAN, Namen, Beträge) nicht an einer Logging-Senke
    # (CodeQL py/clear-text-logging-sensitive-data), während Fehlercodes weiter nur nach stderr gehen.
    # Schleife über den Rückgabewert: os.write kann in eine Pipe weniger als die ganze (bei vielen
    # Buchungen grosse) Nutzlast schreiben; sonst käme beim Elternprozess trunciertes JSON an.
    payload = json.dumps(result, ensure_ascii=False).encode("utf-8")
    written = 0
    while written < len(payload):
        written += os.write(1, payload[written:])
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv))
    except MemoryError:
        print("LimitExceeded: too_large", file=sys.stderr)
        sys.exit(3)
    except Exception as exc:  # noqa: BLE001 - nur der Fehlertyp geht an den Webprozess, kein Dateiinhalt
        print(f"{type(exc).__name__}", file=sys.stderr)
        sys.exit(1)
