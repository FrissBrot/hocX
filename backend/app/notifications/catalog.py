"""Katalog der Benachrichtigungen: einzige Stelle, an der Arten, Kategorien und Bündelung stehen.

- Kategorie: was eine Person in ihren Einstellungen ein- oder ausschaltet (Standard `default`).
- Art (kind): ein Ereignis; `group` bündelt Arten zu einer Mail je Empfänger, `delay` wartet vor
  dem Versand, damit gleichzeitig entstehende Ereignisse (z. B. zehn Aufgaben aus einem
  Aufgabenpaket) in einer Mail landen.

Vorgaben (2026-11-11): wenige Mails, nichts doppelt. Neue Aufgaben als Sammelnachricht,
Erinnerungen «fällig in 3 Tagen» und «seit gestern überfällig» je einmal pro Aufgabe.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta


@dataclass(frozen=True)
class Category:
    key: str
    default: bool = True
    # False: Pflichtmitteilung (Konto und Sicherheit), erscheint nicht in den Einstellungen und
    # lässt sich nicht abschalten.
    configurable: bool = True
    # Nur für Konten mit dieser Berechtigung in den Einstellungen sichtbar (Mails an die Verwaltung)
    permission: str | None = None


@dataclass(frozen=True)
class Kind:
    key: str
    category: str
    group: str
    delay: timedelta = timedelta(0)
    # Kanäle (1.11): E-Mail über die Warteschlange (dispatch.py), App-Eintrag (inbox.py). Eine Art
    # ohne Mail legt nur einen protokollierten, übersprungenen Warteschlangen-Eintrag an (dedupe).
    mail: bool = True
    inbox: bool = True


CATEGORIES: dict[str, Category] = {
    "todo_new": Category("todo_new"),
    "todo_reminders": Category("todo_reminders"),
    "todo_submissions": Category("todo_submissions"),
    "exports": Category("exports"),
    # Bussen (Design «hocX E-Mails», M11/M12): droht in 3 Tagen, neu verrechnet
    "fines": Category("fines"),
    # Verwaltung: Änderungen an Abgaben durch Verantwortliche (persönlicher Link, Teil 3)
    "submission_changes": Category("submission_changes", permission="submissions.manage"),
    "account": Category("account", configurable=False),
    # Anmeldung von einem neuen Gerät (Auth-Audit 2026-11-20). Abschaltbar: bei Personen, die oft
    # neue Browser nutzen, wäre es sonst Lärm. Verdächtige Anmeldungen, viele Fehlversuche und
    # Anmeldung nach einer Sperre gehen als Pflichtmitteilung (Kategorie account) immer raus.
    "security_logins": Category("security_logins"),
    # Datei-Import aus Cloud-Diensten: Anbieter verlangt neue Anmeldung (nur mit files.import)
    "imports": Category("imports", permission="files.import"),
    # Externe Quellen (1.7): Verbindung mit gespeichertem Passwort pausiert (nur integrations.manage)
    "integrations": Category("integrations", permission="integrations.manage"),
    # Mitteilungen des Betreibers an die Verwaltung (z. B. geänderte Liste der
    # Unterauftragsbearbeiter, LEG-004): Pflichtmitteilung, nur an Konten mit settings.manage
    "platform_notices": Category("platform_notices", configurable=False, permission="settings.manage"),
    # Mitteilungen des Betreibers an die Vereins-Admins aus dem Adminportal (1.10, Mandanten ›
    # Sammelaktion «E-Mail an Admins»): abschaltbar (Entscheid: keine Pflichtmitteilung, weil der
    # Text frei ist), nur an Konten mit settings.manage
    "platform_announcements": Category("platform_announcements", permission="settings.manage"),
    # Claude-Zugriff (1.10): Hinweis an die Verwaltung, wenn eine Verbindung ein Tageslimit erreicht
    "claude_access": Category("claude_access", permission="settings.manage"),
    # Einrichtung 1.11: Verwaltung erinnert an offene persönliche Schritte («Team erinnern»),
    # höchstens einmal pro Woche und Person (services/setup/service.remind)
    "setup_reminders": Category("setup_reminders"),
    # Speicher des Vereins fast voll (1.11, nur in der App; Messung: Speicherverbrauch 1.11 ruft
    # inbox.storage_threshold auf), nur an Konten mit settings.manage
    "storage_alerts": Category("storage_alerts", permission="settings.manage"),
    # Anlässe aus hitobito (1.12): neue Anlässe/Lager warten auf einen Entscheid (nur in der App,
    # an Konten mit integrations.manage; services/connections/hitobito/events.py)
    "integration_events": Category("integration_events", permission="integrations.manage"),
    # Anwesenheit pro Termin (1.16): Termin verschoben (an Eingeladene mit Rückmeldung), neue
    # Abmeldungen (gebündelt an die Leitung des Termins). Nie mit Abmeldegrund. App und E-Mail.
    "events": Category("events"),
    # Kreise aus Listen (1.16, L1): Mitglieder eines Lesekreises haben sich über eine Liste geändert
    # (nur in der App, an Konten mit reading_circles.manage; services/circle_source_service.py)
    "circle_changes": Category("circle_changes", permission="reading_circles.manage"),
    # Veröffentlichen (1.16, K9-Zusatz): Veröffentlichung eines Protokolls beim Statuswechsel wegen
    # seines Inhalts zurückgezogen (nur in der App, an die Person, die veröffentlicht hat)
    "publication": Category("publication", permission="sharing.public"),
    # Roadmap D (1.19): Erinnerung an Sitzungen/Termine (Loop event_reminders, ab 07:00 Ortszeit, an
    # alle Eingeladenen ausser Abgemeldeten). Eigene Profilzeile, damit man sie getrennt von
    # «Termine und Anwesenheit» abstellen kann. Organisation schaltet sie erst ein (R7).
    "event_reminders": Category("event_reminders"),
    # Roadmap D (1.19): Einladung und Protokoll, von Hand aus hocX versendet (Versand-Dialog). Mail
    # abgestellt -> nur der App-Eintrag (der Dialog warnt davor).
    "meeting_mail": Category("meeting_mail"),
    # Roadmap D (1.19): neue Abgaben eingegangen (an Prüfer bzw. «Abgaben verwalten»; je Abgabe sofort
    # oder gesammelt um 18:00). Nur für Konten, die Abgaben lesen dürfen.
    "submission_arrivals": Category("submission_arrivals", permission="submissions.read"),
    # Anfragen mit Entscheid (1.20 K12): «zu entscheiden» an die Entscheidenden, «entschieden» an die anfragende Person.
    # Ohne Recht der Kategorie: wer anfragt, braucht kein Finanzrecht; wer entscheidet, wird je Anfrage geprüft.
    "approvals": Category("approvals"),
}

KINDS: dict[str, Kind] = {
    # Aufgaben ohne Protokoll beim Erstellen/Zuweisen, Aufgaben aus Protokollen beim Abschluss
    "todo.assigned": Kind("todo.assigned", "todo_new", "todo.new", timedelta(minutes=10)),
    "todo.due_soon": Kind("todo.due_soon", "todo_reminders", "todo.reminder"),
    "todo.overdue": Kind("todo.overdue", "todo_reminders", "todo.reminder"),
    # Von Hand erinnert (1.16, services/todo_reminder_service.py): fester Text, je Pendenz und Person
    # höchstens einmal in 24 h; gleiche Kategorie und Mail wie die automatischen Erinnerungen
    "todo.reminder_manual": Kind("todo.reminder_manual", "todo_reminders", "todo.reminder"),
    # Abgabe eingegangen, die Abgabe-Aufgabe ist damit erledigt. Kurz warten: mehrere Dateien oder
    # Elemente nacheinander landen in einer Mail.
    "todo.submission_done": Kind("todo.submission_done", "todo_submissions", "todo.done", timedelta(minutes=2)),
    # Konto (Phase 3): Einmal-Links je Mail, immer nur der neueste (account.py)
    "account.password_reset": Kind("account.password_reset", "account", "account.password_reset", inbox=False),
    "account.invite": Kind("account.invite", "account", "account.invite", inbox=False),
    # Login-Adresse bestätigen (1.10): Link an die NEUE Adresse bzw. Login mit gesetztem Passwort
    "account.email_change": Kind("account.email_change", "account", "account.email_change", inbox=False),
    "account.login_confirm": Kind("account.login_confirm", "account", "account.login_confirm", inbox=False),
    # Notweg der Passkey-Pflicht (1.15): Einrichtungslink nach dem Zurücksetzen der Passkeys
    "account.passkey_reset": Kind("account.passkey_reset", "account", "account.passkey_reset", inbox=False),
    # Sicherheitshinweise an die Person selbst, gesammelt in einer Mail
    "security.password_changed": Kind("security.password_changed", "account", "account.security"),
    "security.mfa_added": Kind("security.mfa_added", "account", "account.security"),
    "security.mfa_removed": Kind("security.mfa_removed", "account", "account.security"),
    # Passkey-Pflicht (1.15): Hinweis an die anderen Admins der Organisation - Passkeys einer Person
    # zurückgesetzt bzw. Rücksetzung durch den hocX-Support geplant/abgebrochen (passkey_reset_service)
    "security.passkey_reset_notice": Kind("security.passkey_reset_notice", "account", "account.security"),
    # Neue Login-Adresse beantragt (1.10): Hinweis an die bisherige Adresse, die bis zur
    # Bestätigung weiter gilt
    "security.email_change_requested": Kind("security.email_change_requested", "account", "account.security"),
    # Anmeldeschutz (app/auth_security/notify.py): Hinweis «neues Gerät» (abschaltbar) und
    # Warnungen (Pflicht). Je Gruppe eine Mail; Dedupe-Schlüssel verhindern eine Mail je Fehlversuch.
    "security.login_new_device": Kind("security.login_new_device", "security_logins", "account.login_notice"),
    # Passwort richtig, zweiter Faktor mehrmals falsch von einem unbekannten Gerät (1.10,
    # app/auth_security/mfa_incomplete.py): ruhiger Hinweis, abschaltbar, höchstens einmal pro Woche
    "security.mfa_not_completed": Kind("security.mfa_not_completed", "security_logins", "account.mfa_notice"),
    "security.login_suspicious": Kind("security.login_suspicious", "account", "account.login_alert"),
    "security.failed_attempts": Kind("security.failed_attempts", "account", "account.login_alert"),
    "security.login_after_lockout": Kind("security.login_after_lockout", "account", "account.login_alert"),
    # Passwort bei einer Anmeldung als geleakt erkannt (1.5.2, app/auth_security/breach.py): genau
    # eine Mail je Markierung, nicht je Anmeldung
    "security.password_breached": Kind("security.password_breached", "account", "account.login_alert"),
    # Hinweis der Plattform an die Vereins-Admins zu einem Sicherheitsvorfall (1.7, Plattform-Admin ›
    # Sicherheit › Vorfälle › «Mandanten informieren»): nur Zahlen des eigenen Vereins, Pflicht
    "security.incident_notice": Kind("security.incident_notice", "account", "security.incident_notice"),
    # Login-E-Mail geändert: eigene Gruppe, geht an die ALTE Adresse (payload old_email, dispatch)
    "security.email_changed": Kind("security.email_changed", "account", "account.email_changed"),
    # Busse droht: 3 Tage vor der Fälligkeit einer offenen Aufgabe mit Pendenzen-Busse, ersetzt für
    # diese Aufgabe die Erinnerung «in 3 Tagen fällig» (todos.scan_reminders)
    "fine.upcoming": Kind("fine.upcoming", "fines", "fine.upcoming"),
    # Busse erhalten: Anwesenheitsbussen beim Abschluss des Protokolls, Pendenzen-Bussen beim
    # Einfrieren (todo_fine_service.sync_todo). Mehrere in einer Mail.
    "fine.issued": Kind("fine.issued", "fines", "fine.issued", timedelta(minutes=10)),
    # Verantwortliche Person hat ihre Abgabe über den persönlichen Link zurückgezogen (an alle mit
    # submissions.manage). Kurz warten: mehrere Elemente nacheinander in einer Mail.
    "submission.withdrawn": Kind("submission.withdrawn", "submission_changes", "submission.withdrawn", timedelta(minutes=5)),
    # Vereins-Datenexport fertig oder fehlgeschlagen (Besteller)
    "export.ready": Kind("export.ready", "exports", "export"),
    "export.failed": Kind("export.failed", "exports", "export"),
    # Datei-Import: Verbindung zum Cloud-Konto abgelaufen, Import wartet (Auftraggeber)
    "cloud_import.needs_reauth": Kind("cloud_import.needs_reauth", "imports", "cloud_import"),
    # Datei-Import (alle Quellen) beendet bzw. unterbrochen: Zahlen und Link zum Bericht, keine Dateinamen
    "cloud_import.done": Kind("cloud_import.done", "imports", "cloud_import"),
    "cloud_import.failed": Kind("cloud_import.failed", "imports", "cloud_import"),
    # Externe Quelle (eCamp) pausiert: Anmeldung abgelehnt oder wiederholt fehlgeschlagen (einrichtende Person)
    "integration.paused": Kind("integration.paused", "integrations", "integration"),
    # Liste der Unterauftragsbearbeiter: der Betreiber informiert die Vereins-Admins ausdrücklich
    # («Vereine informieren», notifications/platform.py) - sofort, keine Bündelung nötig
    "platform.subprocessors_changed": Kind("platform.subprocessors_changed", "platform_notices", "platform.subprocessors"),
    # Neue Version des Auftragsbearbeitungsvertrags veröffentlicht (1.10): automatisch beim
    # Veröffentlichen an die Vereins-Admins; entfällt beim Versand, wenn der Verein schon angenommen hat
    "platform.dpa_published": Kind("platform.dpa_published", "platform_notices", "platform.dpa"),
    # Meldung einer Verletzung der Datensicherheit aus dem Verzeichnis (1.10, Plattform-Admin ›
    # Datenschutzverletzungen › «Vereine benachrichtigen»): Text des Betreibers, je Verein eine Mail
    "platform.privacy_breach": Kind("platform.privacy_breach", "platform_notices", "platform.privacy_breach"),
    # Mitteilung des Betreibers (Sammelaktion im Adminportal): je Mitteilung eine Mail
    "platform.announcement": Kind("platform.announcement", "platform_announcements", "platform.announcement"),
    # Zahlungserinnerung/Mahnung zu einer offenen Forderung (Cashflow › Forderungen, von Hand):
    # Pflichtmitteilung an die Vereins-Admins
    "platform.charge_reminder": Kind("platform.charge_reminder", "platform_notices", "platform.charge_reminder"),
    # hocX Nonprofit (1.13, services/nonprofit_lifecycle_service.py): Pflichtmitteilungen an die
    # Organisations-Admins - Nonprofit-Abo nach Entzug und Periodenende «nur lesen» bzw. Zulassung
    # läuft in 30 Tagen ab (Bestätigen im Reiter «Nonprofit»)
    "platform.nonprofit_lapsed": Kind("platform.nonprofit_lapsed", "platform_notices", "platform.nonprofit"),
    "platform.nonprofit_expiring": Kind("platform.nonprofit_expiring", "platform_notices", "platform.nonprofit"),
    # Paket-Anfrage (1.17 B2, services/package_request_service.py): der Plattform-Admin hat die Anfrage
    # gebucht bzw. abgelehnt - an die Konten mit settings.manage, nur in der App
    "platform.package_booked": Kind("platform.package_booked", "platform_notices", "platform.package_request", mail=False),
    "platform.package_rejected": Kind("platform.package_rejected", "platform_notices", "platform.package_request", mail=False),
    # Claude-Zugriff (1.10, notifications/claude.py): an die Person wie Sicherheitsmails (Pflicht) -
    # neue/erweiterte Verbindung, Widerruf durch Admin bzw. wegen Token-Wiederverwendung, Ablauf in 7 Tagen
    "claude.connection_created": Kind("claude.connection_created", "account", "claude.connection"),
    "claude.connection_widened": Kind("claude.connection_widened", "account", "claude.connection"),
    "claude.connection_revoked": Kind("claude.connection_revoked", "account", "claude.connection"),
    "claude.connection_expiring": Kind("claude.connection_expiring", "account", "claude.connection"),
    # An die Vereins-Admins: eine Verbindung hat ein Tageslimit erreicht (einmal je Verbindung, Limit und Tag)
    "claude.daily_limit": Kind("claude.daily_limit", "claude_access", "claude.admin"),
    # Einrichtung abschliessen (Einrichtung 1.11): ausgelöst von der Verwaltung, sofort
    "setup.reminder": Kind("setup.reminder", "setup_reminders", "setup.reminder"),
    # «Link an meine E-Mail» (Einrichtung 1.11, mobil): nur an das eigene Konto, auf eigenen Wunsch
    "setup.desktop_link": Kind("setup.desktop_link", "account", "setup.desktop_link", inbox=False),
    # Speicher zu 80 % bzw. 95 % belegt (1.11): nur in der App, je Stufe und Monat einmal
    "storage.threshold": Kind("storage.threshold", "storage_alerts", "storage.threshold", mail=False),
    "hitobito.events_new": Kind("hitobito.events_new", "integration_events", "hitobito.events_new", mail=False),
    "event.rescheduled": Kind("event.rescheduled", "events", "event.rescheduled"),
    "event.declined": Kind("event.declined", "events", "event.declined", timedelta(minutes=30)),
    # Lesekreis aus einer Liste: Personen hinzugekommen/weggefallen - je Kreis ein Eintrag (gebündelt)
    "circle.members_changed": Kind("circle.members_changed", "circle_changes", "circle.members_changed", mail=False),
    # Lesekreis aus einer Matrix (1.17, L4): Abgleich beim Abschluss zurückgehalten, wartet auf Übernahme
    "circle.sync_held": Kind("circle.sync_held", "circle_changes", "circle.sync_held", mail=False),
    # Protokoll nicht mehr veröffentlicht (Inhalt über «öffentlich», services/publication.py)
    "protocol.unpublished": Kind("protocol.unpublished", "publication", "protocol.unpublished", mail=False),
    # Nächtliche Prüfung (1.17, K9-O1): Dateien/Alben zurückgezogen, deren Zusammenhang nicht mehr
    # «öffentlich» ist - nur die Zahl, gebündelt je Person
    "publication.withdrawn": Kind("publication.withdrawn", "publication", "publication.withdrawn", mail=False),
    # Roadmap D (1.19): Erinnerung «Termin in N Tagen» (je Termin, Abstand und Zeitpunkt einmal).
    # Mehrere Termine am selben Morgen landen in einer Mail.
    "event.reminder": Kind("event.reminder", "event_reminders", "event.reminder"),
    # Roadmap D (1.19): Versand-Dialog. Je Versand eine eigene Gruppe (publish(group_suffix=<Versand>)),
    # damit eine Einladung nie mit einer anderen Mail verschmilzt (eigene Anhänge je Versand).
    "event.invitation": Kind("event.invitation", "meeting_mail", "meeting.invitation"),
    "protocol.sent": Kind("protocol.sent", "meeting_mail", "meeting.protocol"),
    # Roadmap D (1.19): neue (saubere) Abgaben seit der letzten Meldung - nur die Zahl, nie Dateinamen
    # oder Einreichende. «sofort» 10 min gebündelt (Art-Wartezeit), «täglich» per deliver_after 18:00.
    "submission.received": Kind("submission.received", "submission_arrivals", "submission.received", timedelta(minutes=10)),
    # Anfragen mit Entscheid (1.20 K12, notifications/approvals.py): neue Anfrage, Erinnerung nach 7 Tagen und
    # Lieferantenrechnung zur Freigabe in einer Sammelmail an die Entscheidenden; Entscheid an die anfragende Person.
    "approval.requested": Kind("approval.requested", "approvals", "approval.requested", timedelta(minutes=2)),
    "approval.reminder": Kind("approval.reminder", "approvals", "approval.requested"),
    "approval.supplier_invoice": Kind("approval.supplier_invoice", "approvals", "approval.requested", timedelta(minutes=2)),
    "approval.decided": Kind("approval.decided", "approvals", "approval.decided", timedelta(minutes=1)),
    # Auslage ausbezahlt (1.20 K13): an die anfragende Person, in der Mail «entschieden»
    "expense.paid": Kind("expense.paid", "approvals", "approval.decided", timedelta(minutes=1)),
}

# Kanäle je Kategorie (Einstellungen «In hocX» / «E-Mail»): verfügbar, wenn mindestens eine Art der
# Kategorie den Kanal nutzt. Einmal-Links (Passwort, Einladung) erscheinen nie in der App.
MAIL_CATEGORIES = frozenset(kind.category for kind in KINDS.values() if kind.mail)
INBOX_CATEGORIES = frozenset(kind.category for kind in KINDS.values() if kind.inbox)

CONFIGURABLE_CATEGORIES = tuple(key for key, category in CATEGORIES.items() if category.configurable)
# Diese Gruppen erreichen auch Konten ohne Login (die Einladung schaltet den Login erst frei).
GROUPS_WITHOUT_LOGIN = frozenset({"account.invite", "account.login_confirm"})

GROUPS = frozenset(kind.group for kind in KINDS.values())
# Trenner für eine Gruppe je Vorgang (publish(group_suffix=...)): «meeting.invitation#<Versand>».
GROUP_SUFFIX_SEPARATOR = "#"


def base_group(group_key: str) -> str:
    """Gruppe aus dem Katalog zu einem gespeicherten ``group_key`` (ohne Vorgangs-Zusatz)."""
    return group_key.split(GROUP_SUFFIX_SEPARATOR, 1)[0]
# Erinnerung: so viele Tage vor der Fälligkeit
DUE_SOON_DAYS = 3
