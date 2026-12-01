"""Login-Adressen sind genau eine Adresse (Security-Review der 1.10-Integration): sonst ginge ein
Bestätigungs- oder Reset-Link an mehrere Empfänger."""
from __future__ import annotations

import pytest

from app.notifications.account import is_single_address
from app.notifications.email_transport import EmailConfig, OutgoingEmail, _message

CONFIG = EmailConfig(host="smtp.example.test", port=587, security="starttls", username=None, password=None,
                     from_address="noreply@example.test", from_name="hocX", link_base_url=None)


@pytest.mark.parametrize("value", ["anna@example.test", "a.b+c@sub.example.test"])
def test_single_address_accepted(value):
    assert is_single_address(value)
    assert _message(CONFIG, OutgoingEmail(to=value, subject="s", text="t", html="<p>t</p>"))["To"] == value


@pytest.mark.parametrize("value", [
    "anna@example.test,boss@example.test", "anna@example.test; boss@example.test", "Anna <anna@example.test>",
    "anna@example.test\nBcc: boss@example.test", "anna", "", "a@b@c", '"a"@example.test',
])
def test_lists_names_and_control_characters_rejected(value):
    assert not is_single_address(value)


@pytest.mark.parametrize("value", ["anna@example.test,boss@example.test", "anna@example.test; boss@example.test"])
def test_transport_refuses_more_than_one_recipient(value):
    with pytest.raises(ValueError):
        _message(CONFIG, OutgoingEmail(to=value, subject="s", text="t", html="<p>t</p>"))
