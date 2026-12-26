"""E-Mail-Versand über SMTP mit der Konfiguration aus /admin/notifications (Migration 0170).

Das Passwort liegt verschlüsselt in platform_notification_settings (secret_crypto) und wird nur
für den Versand entschlüsselt. Tests ersetzen den Transport über ``override_transport``.
"""
from __future__ import annotations

import ipaddress
import re
import smtplib
import socket
import ssl
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass
from email.message import EmailMessage
from email.utils import getaddresses, formataddr, make_msgid

from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.secret_crypto import decrypt_secret
from app.models import PlatformNotificationSettings

SMTP_TIMEOUT_SECONDS = 20


# Fehlerklassen für den zentralen Versandstatus (delivery_status.py, /admin/system, ntfy). Bewusst
# grob: sie sagen, wo es klemmt, ohne Serverantworten, Adressen oder Zugangsdaten zu tragen.
REASONS = ("connection", "timeout", "tls", "auth", "sender_rejected", "recipient_rejected", "message_rejected", "rejected", "other")
# Fehler, die zu einer einzelnen Nachricht/Adresse gehören (abgelehnter Empfänger, Nicht-ASCII-Adresse
# ohne SMTPUTF8, zu gross, Inhaltsfilter): sagen nichts über den Dienst und dürfen - von einem Mandanten
# auslösbar - keine Anmeldungen anderer sperren (Security-Review M1).
MESSAGE_REASONS = frozenset({"recipient_rejected", "message_rejected"})


class EmailError(RuntimeError):
    """Versand fehlgeschlagen; die Meldung enthält keine Zugangsdaten und keine Empfängeradressen.
    ``reason`` ist eine der REASONS (Tests, die den Transport ersetzen, dürfen sie weglassen)."""

    def __init__(self, message: str, *, reason: str = "other") -> None:
        super().__init__(message)
        self.reason = reason if reason in REASONS else "other"


def classify(exc: BaseException, *, sending: bool = False) -> str:
    """Fehlerklasse einer SMTP-/Netzwerk-Ausnahme (Reihenfolge: speziell vor allgemein).
    ``sending``: der Fehler kam erst beim Übertragen der Nachricht (nach Verbindung, TLS und
    Anmeldung). Dann gilt eine Ablehnung als nachrichtenbezogen - ausser 421 (Dienst nicht verfügbar)
    und Verbindungsabbrüchen, die weiter den Dienst betreffen."""
    if sending and isinstance(exc, (smtplib.SMTPNotSupportedError, smtplib.SMTPSenderRefused, smtplib.SMTPDataError)):
        if not (isinstance(exc, smtplib.SMTPResponseException) and exc.smtp_code == 421):
            return "message_rejected"
    if isinstance(exc, smtplib.SMTPAuthenticationError):
        return "auth"
    if isinstance(exc, smtplib.SMTPRecipientsRefused):
        return "recipient_rejected"
    if isinstance(exc, smtplib.SMTPSenderRefused):
        return "sender_rejected"
    if isinstance(exc, (ssl.SSLError, smtplib.SMTPNotSupportedError)):
        return "tls"
    if isinstance(exc, (TimeoutError, socket.timeout)):
        return "timeout"
    if isinstance(exc, (smtplib.SMTPConnectError, smtplib.SMTPServerDisconnected, ConnectionError, socket.gaierror)):
        return "connection"
    if isinstance(exc, smtplib.SMTPResponseException):
        return "rejected"
    if isinstance(exc, OSError):
        return "connection"
    return "other"


def _safe_detail(exc: BaseException) -> str:
    """Fehlertext ohne Empfängeradressen: SMTPRecipientsRefused trägt im Text die abgelehnten
    Adressen (dict Adresse -> Antwort) - dort nur die Statuscodes behalten."""
    if isinstance(exc, smtplib.SMTPRecipientsRefused):
        codes = sorted({str(code) for code, _message in exc.recipients.values()})
        return f"{type(exc).__name__}: {', '.join(codes) or '-'}"
    # Serverantworten können Adressen enthalten («550 <x@y> rejected») - wie im Fehlerprotokoll maskieren
    from app.core.error_log import redact

    return redact(f"{type(exc).__name__}: {str(exc)[:300]}")


@dataclass(frozen=True)
class EmailConfig:
    host: str
    port: int
    security: str
    username: str | None
    password: str | None
    from_address: str
    from_name: str
    link_base_url: str | None
    # Antwortadresse (1.15): aus der Konfiguration, geprüft (reply_to_address), sonst None
    reply_to: str | None = None


@dataclass(frozen=True)
class Attachment:
    """Anhang einer Mail: PDF (QR-Rechnung 1.18 F4, Protokoll 1.19 D3) oder Kalenderdatei (Einladung
    1.19 D3), höchstens 2 MB."""

    filename: str
    content: bytes
    content_type: str = "application/pdf"


MAX_ATTACHMENT_BYTES = 2 * 1024 * 1024
ALLOWED_ATTACHMENT_TYPES = frozenset({"application/pdf", "text/calendar"})


@dataclass(frozen=True)
class OutgoingEmail:
    to: str
    subject: str
    text: str
    html: str
    # Organisation, in deren Namen die Mail geht: Absendername «<Organisation> via <from_name>» (1.15).
    # None für Mails der Plattform selbst. Keine eingebetteten Bilder mehr (Logo per Link, mail_logo.py).
    organisation: str | None = None
    # Anhänge (1.18 F4): nur application/pdf, je ≤ 2 MB. Bestehende Aufrufer bleiben unverändert (().
    attachments: tuple[Attachment, ...] = ()


Transport = Callable[[EmailConfig, OutgoingEmail], None]
Probe = Callable[[EmailConfig], None]
_override: Transport | None = None
_override_probe: Probe | None = None


def override_transport(transport: Transport | None) -> None:
    """Nur für Tests: Versand abfangen (None stellt SMTP wieder her)."""
    global _override
    _override = transport


def override_probe(probe: Probe | None) -> None:
    """Nur für Tests: Verbindungsprobe ersetzen (None stellt SMTP wieder her)."""
    global _override_probe
    _override_probe = probe


def link_base_url(row: PlatformNotificationSettings) -> str | None:
    if row.email_link_base_url:
        return row.email_link_base_url.rstrip("/")
    return f"https://{settings.traefik_domain}" if settings.traefik_domain else None


def load_config(db: Session, *, require_enabled: bool = True) -> EmailConfig | None:
    """Konfiguration oder None, wenn der Versand aus ist oder Angaben fehlen."""
    row = db.get(PlatformNotificationSettings, 1)
    if row is None or (require_enabled and not row.email_enabled) or not row.smtp_host or not row.email_from_address:
        return None
    return EmailConfig(
        host=row.smtp_host, port=row.smtp_port, security=row.smtp_security, username=row.smtp_username or None,
        password=decrypt_secret(row.smtp_password_encrypted) if row.smtp_password_encrypted else None,
        from_address=row.email_from_address, from_name=row.email_from_name or "hocX", link_base_url=link_base_url(row),
        reply_to=reply_to_address(),
    )


# Bewusst eng (nur ASCII, ein @, Domain mit Punkt): die Adresse kommt aus der Konfiguration, wird
# aber trotzdem nie ungeprüft in einen Header geschrieben (Header-Injection, Sammeladressen).
_PLAIN_ADDRESS = re.compile(r"[A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)+")


def reply_to_address() -> str | None:
    """Antwortadresse aller hocX-Mails (1.15): EMAIL_REPLY_TO, sonst WEBSITE_CONTACT_EMAIL (Kontakt des
    Betreibers). Nur eine einzelne, syntaktisch gültige Adresse; sonst keine (Antworten gehen dann
    wie bisher an die Absenderadresse)."""
    for candidate in (settings.email_reply_to, settings.website_contact_email):
        value = (candidate or "").strip()
        if value:
            return value if len(value) <= 254 and _PLAIN_ADDRESS.fullmatch(value) else None
    return None


# Zeichen, die im Anzeigenamen eine zweite Adresse vortäuschen oder die Kopfzeile aufbrechen könnten
_NAME_STRIP = re.compile(r'[\x00-\x1f\x7f<>@"\\,;:()\[\]]')
SENDER_ORGANISATION_MAX = 60


def sender_name(from_name: str, organisation: str | None) -> str:
    """Absendername (1.15, Zustellbarkeit): «<Organisation> via hocX» für Mails einer Organisation,
    sonst der Name aus /admin/notifications. Der Name der Organisation ist Benutzereingabe: ohne
    Steuerzeichen, Klammern, @ und Trennzeichen, gekürzt - kodiert wird beim Setzen des Headers
    (RFC 2047 über EmailMessage)."""
    # NFKC und ohne Unicode-Format-/Steuer-/Trennzeichen (Bidi-Overrides, Nullbreite): sonst liesse
    # sich «via hocX» optisch umstellen oder verstecken (Security-Review 1.15)
    normalized = unicodedata.normalize("NFKC", organisation or "")
    normalized = "".join(" " if unicodedata.category(char) in ("Cc", "Cf", "Zl", "Zp") else char for char in normalized)
    org = " ".join(_NAME_STRIP.sub(" ", normalized).split())[:SENDER_ORGANISATION_MAX].strip()
    return f"{org} via {from_name}" if org else from_name


def _message(config: EmailConfig, email: OutgoingEmail) -> EmailMessage:
    message = EmailMessage()
    message["From"] = formataddr((sender_name(config.from_name, email.organisation), config.from_address))
    # Genau ein Empfänger: eine Adresse wie «a@x.ch,b@y.ch» ginge sonst an beide (Security-Review 1.10)
    recipients = [address for _name, address in getaddresses([email.to]) if address]
    if len(recipients) != 1 or any(char in email.to for char in ",;\r\n"):
        raise ValueError("Empfängeradresse muss genau eine E-Mail-Adresse sein")
    message["To"] = recipients[0]
    message["Subject"] = email.subject
    message["Message-ID"] = make_msgid(domain=config.from_address.rpartition("@")[2] or None)
    # Automatisch erzeugt: keine Abwesenheitsnotizen zurück (RFC 3834)
    message["Auto-Submitted"] = "auto-generated"
    if config.reply_to:
        message["Reply-To"] = config.reply_to
    message.set_content(email.text)
    message.add_alternative(email.html, subtype="html")
    for attachment in email.attachments:
        # Erlaubt: PDF (Rechnung 1.18, Protokoll 1.19 D3) und die Kalenderdatei einer Einladung (1.19 D3)
        if attachment.content_type not in ALLOWED_ATTACHMENT_TYPES:
            raise ValueError("Nur PDF- und Kalender-Anhänge sind erlaubt")
        if len(attachment.content) > MAX_ATTACHMENT_BYTES:
            raise ValueError("Anhang überschreitet 2 MB")
        maintype, subtype = attachment.content_type.split("/", 1)
        message.add_attachment(attachment.content, maintype=maintype, subtype=subtype, filename=attachment.filename)
    return message


# Dienstname im Compose-Netz: beginnt mit einem Buchstaben. Zahlenschreibweisen einer IPv4-Adresse
# («134744072», «0x08080808», «010.1.1.1») haben ebenfalls keinen Punkt, lösen aber extern auf
# (inet_aton) - sie beginnen immer mit einer Ziffer (Security-Review 1.6.2 N2).
_SERVICE_NAME = re.compile(r"[a-z][a-z0-9-]*")


def is_local_relay(host: str | None) -> bool:
    """Mailserver auf demselben Host bzw. im internen Docker-Netz, dem Namen nach: Loopback-Adresse,
    ``localhost`` oder ein Dienstname ohne Punkt (``[a-z][a-z0-9-]*``). Ob der Name wirklich lokal
    auflöst, prüft der Versand (``_local_relay_address``)."""
    name = (host or "").strip().lower().rstrip(".")
    if not name:
        return False
    if name == "localhost":
        return True
    try:
        return ipaddress.ip_address(name.strip("[]")).is_loopback
    except ValueError:
        return _SERVICE_NAME.fullmatch(name) is not None


_LOCAL_NETWORKS = tuple(
    ipaddress.ip_network(network)
    for network in ("127.0.0.0/8", "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "169.254.0.0/16", "::1/128", "fc00::/7", "fe80::/10")
)


def _is_local_address(value: str) -> bool:
    address = ipaddress.ip_address(value.split("%", 1)[0])  # ohne IPv6-Zone
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped is not None:
        address = address.ipv4_mapped
    # Ausdrückliche Liste statt ip.is_private: das zählt auch Dokumentations- und reservierte Netze.
    return any(address.version == network.version and address in network for network in _LOCAL_NETWORKS)


def _local_relay_address(host: str, port: int) -> str:
    """Adresse, zu der ohne TLS verbunden werden darf: der Name muss ausschliesslich auf Loopback-,
    private oder Link-lokale Adressen auflösen (ein Dienstname, den ein Such-Suffix oder ein
    manipuliertes DNS nach aussen auflöst, ist kein lokales Relay). Verbunden wird mit der
    geprüften Adresse, nicht erneut mit dem Namen."""
    try:
        infos = socket.getaddrinfo(host.strip().strip("[]"), port, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise EmailError(_safe_detail(exc), reason=classify(exc)) from exc
    addresses = [str(info[4][0]) for info in infos]
    if not addresses or not all(_is_local_address(address) for address in addresses):
        raise EmailError(UNENCRYPTED_BLOCKED_MESSAGE, reason="tls")
    return addresses[0]


def unencrypted_transport_blocked(host: str | None, security: str) -> bool:
    """Produktionssperre (Datenschutz-Audit 2026-11-28, INV-04/LEG-009): ohne TLS gingen Anmeldung
    am Mailserver, Reset-Links, Anmeldecodes und Bussenbeträge im Klartext über das Netz. In
    Produktion ist «Keine Verschlüsselung» deshalb nur für ein lokales Relay zulässig."""
    return settings.is_production and security == "none" and not is_local_relay(host)


UNENCRYPTED_BLOCKED_MESSAGE = (
    "Unverschlüsselter Versand ist in Produktion nur an einen lokalen Mailserver erlaubt "
    "(localhost oder Docker-Dienstname) - Verschlüsselung STARTTLS oder SSL/TLS wählen."
)


def _smtp_session(config: EmailConfig, action: Callable[[smtplib.SMTP], None], timeout: float = SMTP_TIMEOUT_SECONDS) -> None:
    if unencrypted_transport_blocked(config.host, config.security):
        # Auch für eine bereits gespeicherte Einstellung: nichts senden, keine Anmeldung im Klartext.
        # Fehlerklasse «tls»: der Dienst ist gestört (Systemstatus, Login-Hinweis), nicht die Nachricht.
        raise EmailError(UNENCRYPTED_BLOCKED_MESSAGE, reason="tls")
    connect_host = config.host
    if settings.is_production and config.security == "none":
        connect_host = _local_relay_address(config.host, config.port)
    context = ssl.create_default_context()
    sending = False
    try:
        if config.security == "ssl":
            client: smtplib.SMTP = smtplib.SMTP_SSL(config.host, config.port, timeout=timeout, context=context)
        else:
            client = smtplib.SMTP(connect_host, config.port, timeout=timeout)
        with client:
            if config.security == "starttls":
                client.starttls(context=context)
            if config.username:
                client.login(config.username, config.password or "")
            sending = True
            action(client)
    except (smtplib.SMTPException, OSError) as exc:
        # Nur Art und Text des Fehlers, nie Zugangsdaten oder Empfängeradressen
        raise EmailError(_safe_detail(exc), reason=classify(exc, sending=sending)) from exc


def _smtp_send(config: EmailConfig, email: OutgoingEmail) -> None:
    _smtp_session(config, lambda client: client.send_message(_message(config, email)))


def _smtp_probe(config: EmailConfig) -> None:
    def noop(client: smtplib.SMTP) -> None:
        code, _message = client.noop()
        if code != 250:
            raise smtplib.SMTPResponseException(code, b"NOOP")

    _smtp_session(config, noop, timeout=10)


def send(config: EmailConfig, email: OutgoingEmail) -> None:
    """Eine Mail versenden. Wirft EmailError. Den zentralen Versandstatus meldet der Aufrufer
    (delivery_status.record_success/record_failure), weil nur er Session und Anlass kennt."""
    (_override or _smtp_send)(config, email)


def probe(config: EmailConfig) -> None:
    """Verbindung, TLS und Anmeldung am SMTP-Server prüfen, ohne eine Mail zu senden (NOOP).
    Wirft EmailError. Für die Erholung nach Verbindungs-/Anmeldefehlern (delivery_status)."""
    (_override_probe or _smtp_probe)(config)
