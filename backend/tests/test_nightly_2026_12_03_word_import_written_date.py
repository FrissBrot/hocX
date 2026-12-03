"""Word-Import: ausgeschriebenes Datum am Zeilenanfang (Bug-Bounty 2026-12-03, dokumente/logik).

`_strip_leading_ordinal` entfernt eine Listennummer («4. 25.09.2024»), nahm aber auch den Tag
eines ausgeschriebenen Datums weg: aus «3. März 2026» wurde «März 2026», und die Datumserkennung
fand nichts mehr. Stand das Protokolldatum so auf einer eigenen Zeile, bekam das Protokoll das
nächste Datum im Dokument (z. B. das der nächsten Sitzung); Terminzeilen «3. März 2026 Ausflug»
blieben ohne Datum."""
from __future__ import annotations

from datetime import date
from io import BytesIO

from docx import Document

from app.services import word_import_service as svc


def test_written_date_at_the_start_of_a_line_is_recognised():
    assert svc._extract_date("3. März 2026") == date(2026, 3, 3)
    assert svc._extract_date("12. Dezember 2026, 19:30 Uhr") == date(2026, 12, 12)
    assert svc._extract_date("3) März 2026") is None  # keine Datumsschreibweise


def test_list_number_before_a_date_is_still_stripped():
    assert svc._extract_date("4. 25.09.2024") == date(2024, 9, 25)
    assert svc._extract_date("4. 25. September 2024") == date(2024, 9, 25)
    assert svc._starts_with_date("4. 25.09.2024")


def test_protocol_date_on_its_own_line_wins_over_later_dates():
    document = Document()
    document.add_paragraph("Protokoll Leiterhock")
    document.add_paragraph("3. März 2026")
    document.add_paragraph("Nächste Sitzung: 07.04.2026")
    buffer = BytesIO()
    document.save(buffer)

    parsed = svc.parse_docx(buffer.getvalue())

    assert parsed.protocol_date == date(2026, 3, 3)


def test_event_row_with_written_date_keeps_date_and_title():
    assert svc._extract_event_row(["3. März 2026 Ausflug"]) == ("Ausflug", date(2026, 3, 3), None)
    assert svc._extract_event_row(["3. März 2026", "Ausflug"]) == ("Ausflug", date(2026, 3, 3), None)
