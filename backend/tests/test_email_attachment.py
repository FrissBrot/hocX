"""E-Mail-Anhang (F4): OutgoingEmail trägt genau ein PDF (≤ 2 MB); bestehende Aufrufer ohne Anhang
bleiben unverändert."""

from __future__ import annotations

import pytest

from app.notifications import email_transport as et

_CONFIG = et.EmailConfig(
    host="localhost", port=25, security="none", username=None, password=None,
    from_address="noreply@example.org", from_name="hocX", link_base_url=None, reply_to=None,
)


def _email(**kw):
    base = dict(to="a@example.org", subject="Rechnung 2027-0001", text="Text", html="<p>Text</p>", organisation="Testorg")
    base.update(kw)
    return et.OutgoingEmail(**base)


def test_message_without_attachment_unchanged():
    message = et._message(_CONFIG, _email())
    assert message.get_content_maintype() == "multipart"
    assert not any(part.get_filename() for part in message.walk())


def test_message_with_pdf_attachment():
    att = et.Attachment(filename="Rechnung 2027-0001.pdf", content=b"%PDF-1.7 ...")
    message = et._message(_CONFIG, _email(attachments=(att,)))
    names = [part.get_filename() for part in message.walk() if part.get_filename()]
    assert names == ["Rechnung 2027-0001.pdf"]
    pdf_parts = [p for p in message.walk() if p.get_content_type() == "application/pdf"]
    assert len(pdf_parts) == 1


def test_reject_non_pdf_attachment():
    att = et.Attachment(filename="x.txt", content=b"hi", content_type="text/plain")
    with pytest.raises(ValueError):
        et._message(_CONFIG, _email(attachments=(att,)))


def test_reject_oversize_attachment():
    att = et.Attachment(filename="big.pdf", content=b"x" * (et.MAX_ATTACHMENT_BYTES + 1))
    with pytest.raises(ValueError):
        et._message(_CONFIG, _email(attachments=(att,)))
