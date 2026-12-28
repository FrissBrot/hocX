"""Mailtexte: Betreff, Text- und HTML-Teil in der Sprache der Person.

Design «hocX E-Mails» (claude.ai/design): ein Rahmen für alle Mails. Oben Logo und Name des
Vereins, eine weisse Karte mit Rubrik, Titel und höchstens einer Aktion, die Fusszeile ausserhalb.
Das HTML ist bewusst mit Tabellen und Inline-Styles gebaut (Outlook und Gmail kennen weder Flexbox
noch <style>-Blöcke zuverlässig), ohne Webfonts. Einziges Bild ist das Vereinslogo über eine feste,
für alle Empfänger gleiche HTTPS-URL von hocX (1.15, notifications/mail_logo.py; vorher eingebettet
per Content-ID, was Gmail als Anhang «noname» zeigte); alt-Text und Rückfall sind die Initialen.

Texte aus documentPdf.json (Schlüssel ``email.*``, ins Backend kopiert von
scripts/sync-document-i18n.py). Alle Werte aus Daten werden im HTML-Teil escaped; Links zeigen
nur auf feste Pfade der App unter der konfigurierten Basis-URL. Aktionen in die App (und der Link
zu den Einstellungen) gibt es nur für Personen mit Login - ohne Login führen sie ins Leere.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from html import escape
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

from app.core import geoip
from app.documents.strings import strings_for, text

TZ = ZoneInfo("Europe/Zurich")

# Farben aus dem Design (feste Werte: Mails kennen keine CSS-Variablen und kein Dark-Theme-Token)
NAVY = "#1f3a6b"
INK = "#1d2433"
MUTED = "#5d6675"
SUBTLE = "#8a92a0"
LINE = "#e3e6eb"
PAGE = "#f2f3f5"
GREEN = "#1a7f4b"
RED = "#b42318"
RED_DARK = "#7a1a12"
RED_SOFT = "#fdecea"
AMBER = "#8a4b06"
AMBER_SOFT = "#fef3e2"
AMBER_LINE = "#f0c98a"
SANS = "-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Helvetica,Arial,sans-serif"
SERIF = "Georgia,'Times New Roman',serif"

SECTION_ORDER = {
    "todo.new": ("todo.assigned",),
    # Überfällig zuerst: dringender
    "todo.reminder": ("todo.reminder_manual", "todo.overdue", "todo.due_soon"),
    "todo.done": ("todo.submission_done",),
}
SECTION_KEYS = {
    "todo.assigned": "email.todo.sectionNew",
    "todo.due_soon": "email.todo.sectionDueSoon",
    "todo.overdue": "email.todo.sectionOverdue",
    "todo.reminder_manual": "email.todo.sectionReminderManual",
    "todo.submission_done": "email.todo.sectionSubmissionDone",
}
SUBJECT_KEYS = {"todo.new": "email.todo.subjectNew", "todo.reminder": "email.todo.subjectReminder", "todo.done": "email.todo.subjectSubmissionDone"}
INTRO_KEYS = {"todo.new": "email.todo.introNew", "todo.reminder": "email.todo.introReminder", "todo.done": "email.todo.introSubmissionDone"}
KICKER_KEYS = {"todo.new": "email.kicker.todos", "todo.reminder": "email.kicker.reminder", "todo.done": "email.kicker.submission"}
TITLE_KEYS = {"todo.new": "email.title.todosNew", "todo.reminder": "email.title.reminder", "todo.done": "email.title.submissionDone"}


@dataclass(frozen=True)
class Rendered:
    subject: str
    text: str
    html: str
    # Anhänge (1.19, Roadmap D: Kalenderdatei, Protokoll-PDF) - der Versand-Loop gibt sie weiter;
    # erlaubte Typen und Grösse prüft email_transport.
    attachments: tuple = ()


@dataclass(frozen=True)
class Brand:
    """Kopf der Mail: Vereinsname, Logo (absolute HTTPS-URL, mail_logo.mail_logo_url) oder Initialen."""

    name: str
    logo_url: str | None = None

    @property
    def initials(self) -> str:
        words = [word for word in self.name.replace("-", " ").split() if word[:1].isalnum()]
        return ("".join(word[0] for word in words[:2]) or "hX").upper()


# ── Bausteine ─────────────────────────────────────────────────────────


def _one_line(value: str) -> str:
    """Kopfzeilen dürfen keine Zeilenumbrüche enthalten (Header-Injection, EmailMessage wirft sonst)."""
    return " ".join(str(value).split())[:200]


def _fmt(value: date | None) -> str:
    return value.strftime("%d.%m.%Y") if value else ""


def _local_time(value: datetime) -> str:
    return value.astimezone(TZ).strftime("%d.%m.%Y %H:%M")


def money(amount: Decimal | float | int, currency: str) -> str:
    number = f"{float(amount or 0):,.2f}".replace(",", "'")
    return f"{currency} {number}".strip()


def _p(html_text: str, *, size: int = 15, color: str = INK, weight: int = 400, margin: str = "0 0 16px") -> str:
    return f'<p style="margin:{margin};font-family:{SANS};font-size:{size}px;line-height:1.55;color:{color};font-weight:{weight}">{html_text}</p>'


def _kicker(label: str, color: str = NAVY) -> str:
    return (
        f'<div style="margin:0 0 10px;font-family:{SANS};font-size:12px;font-weight:700;letter-spacing:1px;'
        f'text-transform:uppercase;color:{color}">{escape(label)}</div>'
    )


def _title(value: str) -> str:
    return f'<h1 style="margin:0 0 16px;font-family:{SERIF};font-size:26px;line-height:1.2;font-weight:700;color:{INK}">{escape(value)}</h1>'


def _greeting(greeting: str, intro: str | None = None, *, intro_html: str | None = None) -> str:
    body = escape(greeting)
    if intro_html is not None:
        body += f"<br>{intro_html}"
    elif intro:
        body += f"<br>{escape(intro)}"
    return _p(body)


def _button(label: str, url: str) -> str:
    return (
        '<table role="presentation" cellpadding="0" cellspacing="0" border="0" style="margin:8px 0 0">'
        f'<tr><td style="background:{NAVY};border-radius:9px">'
        f'<a href="{escape(url, quote=True)}" style="display:inline-block;padding:12px 20px;font-family:{SANS};font-size:15px;'
        f'font-weight:600;color:#ffffff;text-decoration:none;border-radius:9px">{escape(label)}</a></td></tr></table>'
    )


def _box(html_text: str, *, background: str = "#f6f7f9", color: str = "#3b4250", weight: int = 400) -> str:
    return (
        f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="margin:0 0 16px">'
        f'<tr><td style="background:{background};border-radius:9px;padding:14px 16px;font-family:{SANS};font-size:14px;'
        f'line-height:1.5;color:{color};font-weight:{weight}">{html_text}</td></tr></table>'
    )


@dataclass(frozen=True)
class Row:
    title: str
    sub: str = ""
    right: str = ""
    right_muted: bool = False
    marker: str = "dot"  # dot · check · none
    color: str = NAVY
    done: bool = False
    right_strong: bool = False
    # Zusatzlink unter der Zeile (persönlicher Abgabe-Link: auch ohne Login)
    link: tuple[str, str] | None = None


def _rows(rows: list[Row], heading: str | None = None, heading_color: str = MUTED) -> str:
    parts = []
    if heading:
        parts.append(
            f'<tr><td colspan="3" style="padding:0 0 8px;font-family:{SANS};font-size:12px;font-weight:700;color:{heading_color}">{escape(heading)}</td></tr>'
        )
    for index, row in enumerate(rows):
        border = f"border-top:1px solid {LINE};" + (f"border-bottom:1px solid {LINE};" if index == len(rows) - 1 else "")
        if row.marker == "check":
            marker = (
                f'<td width="34" valign="middle" style="{border}padding:12px 0"><div style="width:22px;height:22px;line-height:22px;'
                f'border-radius:11px;background:#e7f5ee;color:{GREEN};font-family:{SANS};font-size:13px;font-weight:700;text-align:center">&#10003;</div></td>'
            )
        elif row.marker == "dot":
            marker = (
                f'<td width="20" valign="top" style="{border}padding:19px 0 12px"><div style="width:8px;height:8px;'
                f'border-radius:4px;background:{row.color};font-size:0;line-height:0">&nbsp;</div></td>'
            )
        else:
            marker = f'<td width="0" style="{border}padding:0"></td>'
        title_style = f"font-family:{SANS};font-size:15px;font-weight:600;color:{INK}" + (";text-decoration:line-through;text-decoration-color:#b5bcc6" if row.done else "")
        sub = f'<br><span style="font-family:{SANS};font-size:13px;color:{MUTED}">{escape(row.sub)}</span>' if row.sub else ""
        if row.link:
            sub += (
                f'<br><a href="{escape(row.link[1], quote=True)}" style="font-family:{SANS};font-size:13px;font-weight:600;'
                f'color:{NAVY}">{escape(row.link[0])} &rarr;</a>'
            )
        right_style = (
            f"font-family:{SANS};white-space:nowrap;"
            + (f"font-size:15px;font-weight:700;color:{INK}" if row.right_strong else f"font-size:12.5px;font-weight:{400 if row.right_muted else 600};color:{SUBTLE if row.right_muted else MUTED}")
        )
        parts.append(
            f"<tr>{marker}"
            f'<td valign="top" style="{border}padding:12px 8px 12px 0"><span style="{title_style}">{escape(row.title)}</span>{sub}</td>'
            f'<td valign="top" align="right" style="{border}padding:13px 0 12px;{right_style}">{escape(row.right)}</td></tr>'
        )
    return f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="margin:0 0 16px">{"".join(parts)}</table>'


def _card(inner: str, *, border: str = LINE, band: str = "") -> str:
    return (
        f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" '
        f'style="background:#ffffff;border:1px solid {border};border-radius:12px;border-collapse:separate">'
        f"{band}<tr><td style=\"padding:{'28px' if band else '32px'} 32px 24px\">{inner}</td></tr></table>"
    )


def _frame(*, brand: Brand | None, label: str, card: str, footer_html: str) -> str:
    if brand is None:
        head_left = f'<span style="font-family:{SERIF};font-size:17px;font-weight:700;color:{INK}">hocX</span>'
    else:
        mark = (
            f'<img src="{escape(brand.logo_url, quote=True)}" width="40" height="40" alt="{escape(brand.initials, quote=True)}" '
            f'style="display:block;width:40px;height:40px;border-radius:9px;border:1px solid #e3e6eb;'
            # Ohne geladenes Bild zeigen die Programme den alt-Text (Initialen) - lesbar gesetzt
            f'color:{INK};font-family:{SANS};font-size:14px;font-weight:700;line-height:40px;text-align:center">'
            if brand.logo_url
            else f'<div style="width:40px;height:40px;line-height:40px;border-radius:9px;background:{NAVY};color:#ffffff;'
            f'font-family:{SANS};font-size:14px;font-weight:700;text-align:center">{escape(brand.initials)}</div>'
        )
        head_left = (
            '<table role="presentation" cellpadding="0" cellspacing="0" border="0"><tr>'
            f'<td valign="middle" style="padding-right:10px">{mark}</td>'
            f'<td valign="middle" style="font-family:{SERIF};font-size:17px;font-weight:700;color:{INK}">{escape(brand.name)}</td></tr></table>'
        )
    return (
        '<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
        '<meta name="color-scheme" content="light"><meta name="supported-color-schemes" content="light">'
        # Apple Mail macht aus «In 3 Tagen», Daten und Adressen sonst blau unterstrichene Links
        # (Kalender/Karten), die wie Aktionen aussehen. Der <style>-Block wirkt nur dort, andere
        # Programme ignorieren ihn - die eigentliche Optik bleibt inline.
        '<meta name="format-detection" content="telephone=no,date=no,address=no,email=no">'
        '<style>a[x-apple-data-detectors]{color:inherit!important;text-decoration:none!important;font-size:inherit!important;'
        'font-family:inherit!important;font-weight:inherit!important;line-height:inherit!important}</style></head>'
        f'<body style="margin:0;padding:0;background:{PAGE}">'
        f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="background:{PAGE}">'
        '<tr><td align="center" style="padding:28px 12px 32px">'
        '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="max-width:560px">'
        f'<tr><td style="padding:0 4px 14px"><table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0"><tr>'
        f'<td valign="middle">{head_left}</td>'
        f'<td valign="middle" align="right" style="font-family:{SANS};font-size:11.5px;font-weight:600;letter-spacing:.6px;'
        f'text-transform:uppercase;color:{SUBTLE};white-space:nowrap">{escape(label)}</td></tr></table></td></tr>'
        f"<tr><td>{card}</td></tr>"
        f'<tr><td style="padding:14px 4px 0;font-family:{SANS};font-size:12px;line-height:1.55;color:{SUBTLE}">{footer_html}</td></tr>'
        "</table></td></tr></table></body></html>"
    )


# Ziele der Links «Einstellungen»/«Sicherheit prüfen» (Profilseite, seit 1.8 eigene Routen; alte
# Mails mit /?profile=… leitet die App-Shell weiter, frontend/lib/profile/sections.ts)
PROFILE_NOTIFICATIONS_PATH = "/profile/notifications"
PROFILE_SECURITY_PATH = "/profile/security"


def _footer(lang: str, tenant_name: str, *, base_url: str | None, can_login: bool, settings: bool = True, extra: tuple[str, ...] = ()) -> tuple[str, list[str]]:
    """Fusszeile (HTML, Text): Herkunft, Grund der Mail (1.15, Zustellbarkeit); mit Login der Weg zu
    den Einstellungen, ohne Login an wen man sich wendet. ``settings=False`` für Pflichtmitteilungen
    ohne Einstellung - deren Grund steht in ``extra`` (z. B. «Sicherheitshinweise bekommst du immer»),
    sonst der allgemeine Grund «betrifft dein Konto»."""
    lines_html = [escape(text(lang, "email.footer", tenant=tenant_name))]
    lines_text = [text(lang, "email.footer", tenant=tenant_name)]
    if settings:
        reason = text(lang, "email.reasonSettings" if can_login else "email.reasonNoLogin", tenant=tenant_name)
    else:
        reason = None if extra else text(lang, "email.reasonAccount", tenant=tenant_name)
    if reason:
        lines_html.append(escape(reason))
        lines_text.append(reason)
    if settings:
        if base_url and can_login:
            # Direkt in die persönlichen Benachrichtigungs-Einstellungen (Mein Profil ›
            # Benachrichtigungen, frontend/app/profile/notifications)
            url = f"{base_url}{PROFILE_NOTIFICATIONS_PATH}"
            link = f'<a href="{escape(url, quote=True)}" style="color:{MUTED}">{escape(text(lang, "email.settingsLink"))}</a>'
            lines_html.append(escape(text(lang, "email.settingsHintHtml", link="\x00")).replace("\x00", link))
            lines_text.append(text(lang, "email.settingsHint", url=url))
        else:
            lines_html.append(escape(text(lang, "email.noLoginHint", tenant=tenant_name)))
            lines_text.append(text(lang, "email.noLoginHint", tenant=tenant_name))
    for line in extra:
        lines_html.append(escape(line))
        lines_text.append(line)
    return "<br>".join(lines_html), lines_text


def _finish(*, subject: str, brand: Brand | None, label: str, card: str, footer: tuple[str, list[str]], plain: list[str]) -> Rendered:
    html = _frame(brand=brand, label=label, card=card, footer_html=footer[0])
    return Rendered(subject=_one_line(subject), text="\n".join([*plain, "--", *footer[1]]), html=html)


def _via(lang: str) -> str:
    return text(lang, "email.via")


# ── Aufgaben (M1–M3) ─────────────────────────────────────────────────


def _submission_link(lang: str, item: dict) -> tuple[str, str] | None:
    if not item.get("submission_link"):
        return None
    key = "email.todo.manageSubmission" if item.get("submission_level") == "manage" else "email.todo.viewSubmission"
    return text(lang, key), item["submission_link"]


def _todo_row(lang: str, item: dict) -> Row:
    source = str(item.get("source") or "")
    link = _submission_link(lang, item)
    if item["kind"] == "todo.submission_done":
        at = _local_time(item["submitted"]) if item.get("submitted") else ""
        return Row(title=item["task"], sub=text(lang, "email.todo.submitted", at=at) if at else source, marker="check", done=True, link=link)
    due = item.get("due")
    color = RED if item["kind"] == "todo.overdue" else NAVY
    return Row(
        title=item["task"], sub=source, color=color,
        right=text(lang, "email.todo.due", date=_fmt(due)) if due else text(lang, "email.todo.noDue"), right_muted=not due, link=link,
    )


def _todo_line(lang: str, item: dict) -> str:
    parts = [item["task"]]
    if item.get("due"):
        parts.append(text(lang, "email.todo.due", date=_fmt(item["due"])))
    if item.get("submitted"):
        parts.append(text(lang, "email.todo.submitted", at=_local_time(item["submitted"])))
    if item.get("source"):
        parts.append(str(item["source"]))
    return " · ".join(parts)


def _subject_link(base_url: str, path: str, param: str, items: list[dict]) -> str:
    """Link der Mail (1.11): betrifft sie genau ein Subjekt, führt er direkt darauf (z. B.
    /todos?todo=<id>) - beim Öffnen gilt die Benachrichtigung in der App dann als gelesen.
    Mehrere Subjekte: die Liste."""
    refs = {str(item["ref"]) for item in items if item.get("ref")}
    if len(refs) == 1 and len(items) >= 1 and all(item.get("ref") for item in items):
        return f"{base_url}{path}?{urlencode({param: refs.pop()})}"
    return f"{base_url}{path}"


def render_group(
    *, lang: str, group: str, items: list[dict], recipient_name: str, tenant_name: str, base_url: str | None, can_login: bool,
    brand: Brand | None = None,
) -> Rendered:
    brand = brand or Brand(tenant_name)
    greeting = text(lang, "email.greeting", name=recipient_name)
    intro = text(lang, INTRO_KEYS[group], tenant=tenant_name)
    link = _subject_link(base_url, "/todos", "todo", items) if base_url and can_login else None
    html_parts = [
        _kicker(text(lang, KICKER_KEYS[group]), GREEN if group == "todo.done" else NAVY),
        _title(text(lang, TITLE_KEYS[group])),
        _greeting(greeting, intro),
    ]
    plain = [greeting, "", intro, ""]
    for kind in SECTION_ORDER[group]:
        section = [item for item in items if item["kind"] == kind]
        if not section:
            continue
        heading = text(lang, SECTION_KEYS[kind])
        if group == "todo.new":
            heading = text(lang, "email.todo.sectionCount", title=heading, count=len(section))
        html_parts.append(_rows([_todo_row(lang, item) for item in section], heading, RED if kind == "todo.overdue" else MUTED))
        plain.append(heading)
        for item in section:
            plain.append(f"- {_todo_line(lang, item)}")
            personal = _submission_link(lang, item)
            if personal:
                plain.append(f"  {personal[0]}: {personal[1]}")
        plain.append("")
    if link:
        html_parts.append(_button(text(lang, "email.todo.openButton"), link))
        plain += [text(lang, "email.todo.openLink", url=link), ""]
    return _finish(
        subject=text(lang, SUBJECT_KEYS[group], tenant=tenant_name), brand=brand, label=_via(lang), card=_card("".join(html_parts)),
        footer=_footer(lang, tenant_name, base_url=base_url, can_login=can_login), plain=plain,
    )


# ── Bussen (M11 droht, M12 erhalten) ──────────────────────────────────


def _plural(lang: str, key: str, count: int, **params) -> str:
    return text(lang, f"{key}{'One' if count == 1 else 'Other'}", count=count, **params)


def render_fine_upcoming(
    *, lang: str, items: list[dict], recipient_name: str, tenant_name: str, base_url: str | None, can_login: bool, brand: Brand | None = None,
) -> Rendered:
    """Eine Mail je Aufgabe (die dringendste zuerst, weitere als Liste darunter)."""
    brand = brand or Brand(tenant_name)
    item = min(items, key=lambda entry: entry["due"])
    due: date = item["due"]
    weekday = text(lang, f"email.weekday.{due.weekday()}")
    greeting = text(lang, "email.greeting", name=recipient_name)
    intro_key = "email.fine.upcomingIntroRising" if len(item["steps"]) > 1 else "email.fine.upcomingIntro"
    intro_text = text(lang, intro_key, date=_fmt(due), tenant=tenant_name)
    intro_html = escape(intro_text).replace(escape(_fmt(due)), f"<strong>{escape(_fmt(due))}</strong>", 1)
    steps = item["steps"]
    step_rows = []
    for index, (start, amount) in enumerate(steps):
        first = index == 0
        background = "background:#fffaf2;" if first else ""
        border = "" if first else f"border-top:1px solid {LINE};"
        step_rows.append(
            f'<tr><td style="{background}{border}padding:11px 14px;font-family:{SANS};font-size:14px;'
            f'{"font-weight:600;color:" + INK if first else "color:#3b4250"}">{escape(text(lang, "email.fine.from", date=_fmt(start)))}</td>'
            f'<td align="right" style="{background}{border}padding:11px 14px;font-family:{SANS};font-size:15px;white-space:nowrap;'
            f'{"font-weight:700;color:" + AMBER if first else "font-weight:600;color:#3b4250"}">{escape(money(amount, item["currency"]))}</td></tr>'
        )
    note_parts = [text(lang, "email.fine.fixed") if item.get("fixed") else text(lang, "email.fine.rule", name=item.get("rule_name") or "")]
    if item.get("source"):
        note_parts.append(str(item["source"]))
    item = {**item, "note": " · ".join(part for part in note_parts if part)}
    if item.get("note"):
        step_rows.append(
            f'<tr><td colspan="2" style="border-top:1px solid {LINE};background:#f6f7f9;padding:9px 14px;font-family:{SANS};'
            f'font-size:12.5px;color:{MUTED}">{escape(item["note"])}</td></tr>'
        )
    days_left = item["days_left"]
    band = (
        f'<tr><td style="background:{AMBER_SOFT};border-bottom:1px solid {AMBER_LINE};border-radius:12px 12px 0 0;padding:14px 32px">'
        '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0"><tr>'
        f'<td style="font-family:{SANS};font-size:12px;font-weight:700;letter-spacing:1px;text-transform:uppercase;color:{AMBER}">{escape(text(lang, "email.kicker.fineUpcoming"))}</td>'
        f'<td align="right" style="font-family:{SANS};font-size:13px;font-weight:700;color:{AMBER};white-space:nowrap">{escape(_plural(lang, "email.fine.daysLeft", days_left))}</td>'
        "</tr></table></td></tr>"
    )
    html_parts = [
        _title(text(lang, "email.fine.upcomingTitle", task=item["task"], weekday=weekday)),
        _greeting(greeting, intro_html=intro_html),
        f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="margin:0 0 16px;border:1px solid {LINE};'
        f'border-radius:10px;border-collapse:separate">{"".join(step_rows)}</table>',
    ]
    plain = [greeting, "", intro_text, ""]
    plain += [f"- {text(lang, 'email.fine.from', date=_fmt(start))}: {money(amount, item['currency'])}" for start, amount in steps]
    if item.get("note"):
        plain.append(item["note"])
    plain.append("")
    others = [entry for entry in items if entry["due"] != due or entry["task"] != item["task"]]
    if others:
        html_parts.append(_rows(
            [Row(title=entry["task"], right=text(lang, "email.todo.due", date=_fmt(entry["due"])), color=AMBER) for entry in others],
            text(lang, "email.fine.moreUpcoming"),
        ))
        plain.append(text(lang, "email.fine.moreUpcoming"))
        plain += [f"- {entry['task']} · {text(lang, 'email.todo.due', date=_fmt(entry['due']))}" for entry in others]
        plain.append("")
    if base_url and can_login:
        link = _subject_link(base_url, "/todos", "todo", items)
        html_parts.append(_button(text(lang, "email.fine.openTodo"), link))
        plain += [f"{text(lang, 'email.fine.openTodo')}: {link}", ""]
    subject = text(lang, "email.fine.upcomingSubject", tenant=tenant_name, days=days_left) if days_left != 1 else text(lang, "email.fine.upcomingSubjectOne", tenant=tenant_name)
    return _finish(
        subject=subject, brand=brand, label=_via(lang), card=_card("".join(html_parts), border=AMBER_LINE, band=band),
        footer=_footer(lang, tenant_name, base_url=base_url, can_login=can_login), plain=plain,
    )


def _issued_labels(lang: str, item: dict) -> dict:
    """Titel und Zusatzzeile einer verrechneten Busse (Anwesenheit oder Pendenz)."""
    if item.get("type") == "attendance":
        meeting = " ".join(part for part in (item.get("protocol_title") or "", _fmt(item.get("protocol_date"))) if part)
        sub = " · ".join(part for part in (meeting, item.get("protocol_number") or "") if part)
        return {"title": text(lang, f"fineType.{item.get('fine_type')}"), "sub": sub}
    parts = []
    if item.get("due"):
        parts.append(text(lang, "email.todo.due", date=_fmt(item["due"])))
    if item.get("rule_name"):
        parts.append(text(lang, "email.fine.rule", name=item["rule_name"]))
    if item.get("tariff_name"):
        parts.append(text(lang, "email.fine.tariff", name=item["tariff_name"]))
    return {"title": text(lang, "email.fine.todoLate", task=item.get("task") or ""), "sub": " · ".join(parts)}


def render_fine_issued(
    *, lang: str, items: list[dict], recipient_name: str, tenant_name: str, base_url: str | None, can_login: bool, brand: Brand | None = None,
) -> Rendered:
    brand = brand or Brand(tenant_name)
    currency = items[0]["currency"]
    total_new = sum((Decimal(str(item["amount"])) for item in items), Decimal("0"))
    open_total = items[0].get("open_total")
    issued_on = max(item["issued_on"] for item in items)
    greeting = text(lang, "email.greeting", name=recipient_name)
    intro = text(lang, "email.fine.issuedIntro", tenant=tenant_name)
    items = [{**item, **_issued_labels(lang, item)} for item in items]
    rows = [Row(title=item["title"], sub=item.get("sub", ""), right=money(item["amount"], currency), marker="none", right_strong=True) for item in items]
    band = (
        f'<tr><td style="background:{RED};border-radius:12px 12px 0 0;padding:22px 32px">'
        '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0"><tr>'
        f'<td valign="bottom"><div style="font-family:{SANS};font-size:12px;font-weight:700;letter-spacing:1px;text-transform:uppercase;color:#ffffff">'
        f'{escape(text(lang, "email.kicker.fineIssued"))}</div>'
        f'<div style="font-family:{SERIF};font-size:36px;line-height:1.1;font-weight:700;color:#ffffff;padding-top:4px">{escape(money(total_new, currency))}</div></td>'
        f'<td valign="bottom" align="right" style="font-family:{SANS};font-size:13px;font-weight:600;color:#ffffff">'
        f'{escape(_plural(lang, "email.fine.count", len(items)))}<br>{escape(text(lang, "email.fine.issuedOn", date=_fmt(issued_on)))}</td>'
        "</tr></table></td></tr>"
    )
    html_parts = [_greeting(greeting, intro), _rows(rows)]
    plain = [greeting, "", intro, ""]
    plain += [f"- {item['title']}{' · ' + item['sub'] if item.get('sub') else ''}: {money(item['amount'], currency)}" for item in items]
    plain.append("")
    if open_total is not None:
        label = text(lang, "email.fine.openTotal", tenant=tenant_name)
        html_parts.append(
            f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="margin:0 0 16px"><tr>'
            f'<td style="background:{RED_SOFT};border-radius:9px 0 0 9px;padding:12px 16px;font-family:{SANS};font-size:14px;font-weight:600;color:{RED_DARK}">{escape(label)}</td>'
            f'<td align="right" style="background:{RED_SOFT};border-radius:0 9px 9px 0;padding:12px 16px;font-family:{SANS};font-size:16px;font-weight:700;'
            f'color:{RED_DARK};white-space:nowrap">{escape(money(open_total, currency))}</td></tr></table>'
        )
        plain += [f"{label}: {money(open_total, currency)}", ""]
    payment = text(lang, "email.fine.payment", tenant=tenant_name)
    html_parts.append(_p(escape(payment), size=14, color=MUTED))
    plain += [payment, ""]
    if base_url and can_login:
        link = _subject_link(base_url, "/fines", "fine", items)
        html_parts.append(_button(text(lang, "email.fine.openFines"), link))
        plain += [f"{text(lang, 'email.fine.openFines')}: {link}", ""]
    subject = _plural(lang, "email.fine.issuedSubject", len(items), tenant=tenant_name, amount=money(total_new, currency))
    return _finish(
        subject=subject, brand=brand, label=_via(lang), card=_card("".join(html_parts), border="#f1b8b2", band=band),
        footer=_footer(lang, tenant_name, base_url=base_url, can_login=can_login), plain=plain,
    )


# ── Konto, Sicherheit, Export (M4–M9) ────────────────────────────────

SECURITY_KEYS = {
    ("security.password_changed", False): "email.security.label.passwordChanged",
    ("security.password_changed", True): "email.security.label.passwordChangedByAdmin",
    ("security.mfa_added", False): "email.security.label.mfaAdded",
    ("security.mfa_added", True): "email.security.label.mfaAdded",
    ("security.mfa_removed", False): "email.security.label.mfaRemoved",
    ("security.mfa_removed", True): "email.security.label.mfaRemovedByAdmin",
    ("security.email_change_requested", False): "email.security.label.emailChangeRequested",
    ("security.email_change_requested", True): "email.security.label.emailChangeRequestedByAdmin",
    # Datenhoheit hitobito (1.12): neue Login-Adresse aus dem Mitglieder-Abgleich
    ("security.email_change_requested", "hitobito"): "email.security.label.emailChangeRequestedHitobito",
    # Passkey-Pflicht (1.15): Hinweis an die anderen Admins (Variante im payload, account.security_items_for)
    ("security.passkey_reset_notice", "reset"): "email.security.label.passkeyResetByAdmin",
    ("security.passkey_reset_notice", "support_scheduled"): "email.security.label.passkeySupportScheduled",
    ("security.passkey_reset_notice", "support_cancelled"): "email.security.label.passkeySupportCancelled",
    ("security.passkey_reset_notice", "support_done"): "email.security.label.passkeySupportDone",
}


LOGIN_REASONS = (
    "new_device", "new_network", "unusual_hour", "account_failures", "source_failures", "spraying",
    "distributed_attempts", "mfa_failures", "invalid_tokens", "reset_requests", "privileged_account", "attack_mode",
    "new_country",
)
LOGIN_KIND_KEYS = {
    "security.login_new_device": "email.login.label.newDevice",
    "security.login_suspicious": "email.login.label.suspicious",
    "security.failed_attempts": "email.login.label.failedAttempts",
    "security.login_after_lockout": "email.login.label.afterLockout",
    "security.password_breached": "email.login.label.passwordBreached",
}


def _security_url(base_url: str | None, can_login: bool) -> str | None:
    # Mein Profil › Sicherheit (frontend/app/profile/security)
    return f"{base_url}{PROFILE_SECURITY_PATH}" if base_url and can_login else None


def _render_login(
    *, lang: str, group: str, items: list[dict], greeting: str, tenant_name: str, base_url: str | None, can_login: bool, brand: Brand,
) -> Rendered:
    """Anmeldeschutz: neues Gerät (abschaltbar) bzw. verdächtige Anmeldung, viele Fehlversuche,
    Anmeldung nach Sperre (Pflicht). Keine IP und kein Ort, nur das grobe Gerät und - falls die
    GeoIP-Datenbank eingerichtet ist - das Land (übersetzter Name, mit Quellenangabe)."""
    alert = group == "account.login_alert"
    with_country = False
    rows = []
    plain_rows = []
    for item in items:
        title = text(lang, LOGIN_KIND_KEYS[item["kind"]], count=item.get("count") or 0)
        details = []
        if item.get("device"):
            details.append(text(lang, "email.login.device", device=item["device"]))
        country = geoip.country_name(item.get("country"), lang)
        if country:
            details.append(text(lang, "email.login.country", country=country))
            with_country = True
        reasons = [text(lang, f"email.login.reason.{reason}") for reason in item.get("reasons") or [] if reason in LOGIN_REASONS]
        if reasons:
            details.append(", ".join(reasons))
        if item["kind"] == "security.password_breached":
            details.append(text(lang, "email.login.breachedDetail"))
        sub = " · ".join(details)
        rows.append(Row(title=title, sub=sub, right=_local_time(item["at"]), marker="none", color=RED if alert else NAVY))
        plain_rows.append(f"- {title} ({_local_time(item['at'])})" + (f": {sub}" if sub else ""))
    intro = text(lang, "email.login.introAlert" if alert else "email.login.introNotice", tenant=tenant_name)
    hint = text(lang, "email.login.hint")
    html_parts = [
        _kicker(text(lang, "email.kicker.security"), RED if alert else NAVY),
        _title(text(lang, "email.title.loginAlert" if alert else "email.title.loginNotice")),
        _greeting(greeting, intro),
        _rows(rows),
        _box(escape(hint), background=RED_SOFT, color=RED_DARK, weight=600) if alert else _box(escape(hint)),
    ]
    plain = [greeting, "", intro, "", *plain_rows, "", hint, ""]
    url = _security_url(base_url, can_login)
    if url:
        action = text(lang, "email.login.action")
        html_parts.append(_button(action, url))
        plain += [f"{action}: {url}", ""]
    extra = (text(lang, "email.security.mandatory"),) if alert else ()
    if with_country:
        # Quellenangabe der Länderdaten (DB-IP «IP to Country Lite», CC BY 4.0) in der Fusszeile
        extra = (*extra, text(lang, "email.login.countrySource"))
    return _finish(
        subject=text(lang, "email.login.subjectAlert" if alert else "email.login.subjectNotice", tenant=tenant_name),
        brand=brand, label=_via(lang), card=_card("".join(html_parts)),
        footer=_footer(lang, tenant_name, base_url=base_url, can_login=can_login, extra=extra), plain=plain,
    )


def _render_mfa_notice(
    *, lang: str, items: list[dict], greeting: str, tenant_name: str, base_url: str | None, can_login: bool, brand: Brand,
) -> Rendered:
    """Ruhiger Hinweis (1.10, Kategorie security_logins, abschaltbar): nach richtigem Passwort
    mehrmals ein falscher zweiter Faktor auf einem unbekannten Gerät. Bewusst ohne Alarmfarbe und
    Alarmwörter - meist hat man sich nur vertippt. Link nur in die App (Profil › Sicherheit)."""
    item = items[-1]
    details = []
    if item.get("device"):
        details.append(text(lang, "email.login.device", device=item["device"]))
    country = geoip.country_name(item.get("country"), lang)
    if country:
        details.append(text(lang, "email.login.country", country=country))
    sub = " · ".join(details)
    title_row = text(lang, "email.mfaNotice.row", count=item.get("count") or 0)
    rows = [Row(title=title_row, sub=sub, right=_local_time(item["at"]), marker="none", color=NAVY)]
    intro = text(lang, "email.mfaNotice.intro", tenant=tenant_name)
    calm = text(lang, "email.mfaNotice.calm")
    hint = text(lang, "email.mfaNotice.hint")
    html_parts = [
        _kicker(text(lang, "email.kicker.security"), NAVY),
        _title(text(lang, "email.mfaNotice.title")),
        _greeting(greeting, intro),
        _rows(rows),
        _p(escape(calm)),
        _box(escape(hint)),
    ]
    plain = [greeting, "", intro, "", f"- {title_row} ({_local_time(item['at'])})" + (f": {sub}" if sub else ""), "", calm, "", hint, ""]
    url = _security_url(base_url, can_login)
    if url:
        action = text(lang, "email.mfaNotice.action")
        html_parts.append(_button(action, url))
        plain += [f"{action}: {url}", ""]
    extra = (text(lang, "email.login.countrySource"),) if country else ()
    return _finish(
        subject=text(lang, "email.mfaNotice.subject", tenant=tenant_name),
        brand=brand, label=_via(lang), card=_card("".join(html_parts)),
        footer=_footer(lang, tenant_name, base_url=base_url, can_login=can_login, extra=extra), plain=plain,
    )


def render_account(
    *, lang: str, group: str, items: list[dict], recipient_name: str, tenant_name: str, base_url: str | None, can_login: bool,
    brand: Brand | None = None,
) -> Rendered:
    brand = brand or Brand(tenant_name)
    greeting = text(lang, "email.greeting", name=recipient_name)
    via = _via(lang)
    if group in ("account.password_reset", "account.invite"):
        item = items[-1]
        reset = group == "account.password_reset"
        intro = text(lang, "email.account.resetIntro" if reset else "email.account.inviteIntro", tenant=tenant_name)
        validity = text(lang, "email.account.resetValidity", minutes=item["valid_minutes"]) if reset else text(lang, "email.account.inviteValidity", days=item["valid_hours"] // 24)
        action = text(lang, "email.account.resetAction" if reset else "email.account.inviteAction")
        fallback = text(lang, "email.account.linkFallback", url=item["link"])
        html_parts = [
            _kicker(text(lang, "email.kicker.account" if reset else "email.kicker.invite")),
            _title(action if reset else text(lang, "email.title.invite")),
            _greeting(greeting, intro),
            _button(action, item["link"]),
            _p(escape(validity), size=13, color=MUTED, margin="10px 0 16px"),
        ]
        plain = [greeting, "", intro, "", f"{action}: {item['link']}", "", validity, ""]
        if reset:
            ignore = text(lang, "email.account.resetIgnore")
            html_parts.append(_box(escape(ignore)))
            plain += [ignore, ""]
        html_parts.append(
            f'<p style="margin:0;font-family:{SANS};font-size:12px;line-height:1.5;color:{SUBTLE};word-break:break-all">{escape(fallback)}</p>'
        )
        return _finish(
            subject=text(lang, "email.account.resetSubject" if reset else "email.account.inviteSubject", tenant=tenant_name),
            brand=brand, label=via, card=_card("".join(html_parts)),
            footer=_footer(lang, tenant_name, base_url=base_url, can_login=can_login, settings=False), plain=plain,
        )
    if group == "account.passkey_reset":
        # Notweg der Passkey-Pflicht (1.15): Einrichtungslink nach dem Zurücksetzen der Passkeys
        item = items[-1]
        intro = text(lang, "email.account.passkeyResetIntro", tenant=tenant_name)
        validity = text(lang, "email.account.passkeyResetValidity", hours=item["valid_hours"])
        action = text(lang, "email.account.passkeyResetAction")
        ignore = text(lang, "email.account.passkeyResetIgnore", tenant=tenant_name)
        fallback = text(lang, "email.account.linkFallback", url=item["link"])
        html_parts = [
            _kicker(text(lang, "email.kicker.security"), RED),
            _title(action),
            _greeting(greeting, intro),
            _button(action, item["link"]),
            _p(escape(validity), size=13, color=MUTED, margin="10px 0 16px"),
            _box(escape(ignore), background=RED_SOFT, color=RED_DARK, weight=600),
            f'<p style="margin:0;font-family:{SANS};font-size:12px;line-height:1.5;color:{SUBTLE};word-break:break-all">{escape(fallback)}</p>',
        ]
        plain = [greeting, "", intro, "", f"{action}: {item['link']}", "", validity, "", ignore, ""]
        return _finish(
            subject=text(lang, "email.account.passkeyResetSubject", tenant=tenant_name),
            brand=brand, label=via, card=_card("".join(html_parts)),
            footer=_footer(lang, tenant_name, base_url=base_url, can_login=can_login, settings=False), plain=plain,
        )
    if group in ("account.email_change", "account.login_confirm"):
        # Bestätigung einer Login-Adresse (1.10): nur Link + Gültigkeit, kein Hinweis darauf, ob
        # die Adresse schon anderswo verwendet wird (das zeigt erst die Seite nach dem Klick).
        item = items[-1]
        change = group == "account.email_change"
        key = "emailChange" if change else "loginConfirm"
        if change:
            # Die neue Adresse ist noch unbestätigt: kein Name des Kontos in diese Mail (H1, datensparsam)
            greeting = text(lang, "email.greetingNeutral")
        intro = text(lang, f"email.account.{key}Intro{'ByAdmin' if item.get('by_admin') else ''}", tenant=tenant_name)
        validity = text(lang, "email.account.emailChangeValidity", hours=item["valid_hours"]) if change else text(lang, "email.account.inviteValidity", days=item["valid_hours"] // 24)
        action = text(lang, f"email.account.{key}Action")
        ignore = text(lang, f"email.account.{key}Ignore", tenant=tenant_name)
        fallback = text(lang, "email.account.linkFallback", url=item["link"])
        html_parts = [
            _kicker(text(lang, "email.kicker.account")),
            _title(action),
            _greeting(greeting, intro),
            _button(action, item["link"]),
            _p(escape(validity), size=13, color=MUTED, margin="10px 0 16px"),
            _box(escape(ignore)),
            f'<p style="margin:0;font-family:{SANS};font-size:12px;line-height:1.5;color:{SUBTLE};word-break:break-all">{escape(fallback)}</p>',
        ]
        plain = [greeting, "", intro, "", f"{action}: {item['link']}", "", validity, "", ignore, ""]
        return _finish(
            subject=text(lang, f"email.account.{key}Subject", tenant=tenant_name),
            brand=brand, label=via, card=_card("".join(html_parts)),
            footer=_footer(lang, tenant_name, base_url=base_url, can_login=can_login, settings=False), plain=plain,
        )
    if group in ("account.email_changed", "account.security"):
        # Nur Hinweis, keine Links: die Adresse gehört evtl. nicht mehr der Person.
        changed = group == "account.email_changed"
        if changed:
            rows = [Row(title=text(lang, "email.security.label.emailChangedByAdmin" if item["by_admin"] else "email.security.label.emailChanged"),
                        right=_local_time(item["at"]), marker="none") for item in items]
            intro = text(lang, "email.security.emailChangedIntro", tenant=tenant_name)
            subject = text(lang, "email.security.emailChangedSubject", tenant=tenant_name)
            title = text(lang, "email.title.emailChanged")
        else:
            # {source}: Name der Datenbank (MiData, jubla.db, cevi.db bzw. Verbindungsname), nie «hitobito»
            rows = [Row(title=text(lang, SECURITY_KEYS[(item["kind"], item.get("source") or item["by_admin"])],
                                   source=item.get("source_name") or text(lang, "email.security.sourceFallback"),
                                   person=item.get("person") or "", actor=item.get("actor") or ""),
                        right=_local_time(item["at"]), marker="none") for item in items]
            intro = text(lang, "email.security.intro", tenant=tenant_name)
            subject = text(lang, "email.security.subject", tenant=tenant_name)
            title = text(lang, "email.title.security")
        hint = text(lang, "email.security.hint", tenant=tenant_name)
        html_parts = [
            _kicker(text(lang, "email.kicker.security"), RED), _title(title), _greeting(greeting, intro), _rows(rows),
            _box(escape(hint), background=RED_SOFT, color=RED_DARK, weight=600),
        ]
        plain = [greeting, "", intro, "", *[f"- {row.title} ({row.right})" for row in rows], "", hint, ""]
        # «Das war ich nicht» (1.13): Einmal-Link in der Mail an die bisherige Adresse bricht eine
        # beantragte Adressänderung ab und beendet alle Sitzungen (Token nur im URL-Fragment)
        # Je Art höchstens ein Knopf: neue Login-Adresse bzw. neuer zweiter Faktor (TM-14)
        for item in items if not changed else []:
            if not item.get("veto_link"):
                continue
            factor = item["kind"] == "security.mfa_added"
            veto_action = text(lang, "email.security.vetoFactorAction" if factor else "email.security.vetoAction")
            veto_hint = text(lang, "email.security.vetoFactorHint" if factor else "email.security.vetoHint")
            html_parts += [_p(escape(veto_hint), size=14), _button(veto_action, item["veto_link"])]
            plain += [veto_hint, f"{veto_action}: {item['veto_link']}", ""]
        # «Warst du das nicht?» → Passwort ändern / Sitzungen beenden: Link nur in die App (Profil ›
        # Sicherheit), nie mit Token. Nicht an die alte Adresse nach einer E-Mail-Änderung.
        security_url = _security_url(base_url, can_login) if not changed else None
        if security_url:
            action = text(lang, "email.login.action")
            html_parts.append(_button(action, security_url))
            plain += [f"{action}: {security_url}", ""]
        return _finish(
            subject=subject, brand=brand, label=via, card=_card("".join(html_parts)),
            footer=_footer(lang, tenant_name, base_url=base_url, can_login=can_login, settings=False, extra=(text(lang, "email.security.mandatory"),)),
            plain=plain,
        )
    if group == "account.mfa_notice":
        return _render_mfa_notice(lang=lang, items=items, greeting=greeting, tenant_name=tenant_name, base_url=base_url, can_login=can_login, brand=brand)
    if group in ("account.login_notice", "account.login_alert"):
        return _render_login(lang=lang, group=group, items=items, greeting=greeting, tenant_name=tenant_name, base_url=base_url, can_login=can_login, brand=brand)
    # export
    item = items[-1]
    ready = item["kind"] == "export.ready"
    link = f"{base_url}/tenant-settings/privacy?tab=export" if base_url and can_login else None
    body = text(lang, "email.export.readyBody") if ready else text(lang, "email.export.failed")
    html_parts = [
        _kicker(text(lang, "email.kicker.export")),
        _title(text(lang, "email.title.exportReady" if ready else "email.title.exportFailed")),
    ]
    plain = [greeting, ""]
    if ready:
        html_parts.append(_p(escape(greeting)))
        html_parts.append(
            f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="margin:0 0 16px;border:1px solid {LINE};border-radius:10px;border-collapse:separate">'
            f'<tr><td width="36" style="padding:12px 0 12px 14px"><div style="width:36px;height:36px;line-height:36px;border-radius:8px;background:#e9eef7;'
            f'color:{NAVY};font-family:{SANS};font-size:11px;font-weight:700;text-align:center">ZIP</div></td>'  # i18n-ok: Dateityp
            f'<td style="padding:12px 14px;font-family:Menlo,Consolas,monospace;font-size:12.5px;color:{INK};word-break:break-all">{escape(item["filename"])}</td></tr></table>'
        )
        html_parts.append(_p(escape(body)))
        plain += [item["filename"], "", body, ""]
    else:
        html_parts.append(_greeting(greeting, body))
        plain += [body, ""]
    if link:
        html_parts.append(_button(text(lang, "email.export.openButton"), link))
        plain += [f"{text(lang, 'email.export.openButton')}: {link}", ""]
    return _finish(
        subject=text(lang, "email.export.subjectReady" if ready else "email.export.subjectFailed", tenant=tenant_name),
        brand=brand, label=via, card=_card("".join(html_parts)),
        footer=_footer(lang, tenant_name, base_url=base_url, can_login=can_login), plain=plain,
    )


# ── Abgabe zurückgezogen (an die Verwaltung) ─────────────────────────


def render_submission_withdrawn(
    *, lang: str, items: list[dict], recipient_name: str, tenant_name: str, base_url: str | None, can_login: bool,
    brand: Brand | None = None, **_,
) -> Rendered:
    brand = brand or Brand(tenant_name)
    greeting = text(lang, "email.greeting", name=recipient_name)
    intro = text(lang, "email.submission.withdrawnIntro", tenant=tenant_name)
    html_parts = [
        _kicker(text(lang, "email.kicker.submissionWithdrawn"), RED),
        _title(text(lang, "email.title.submissionWithdrawn")),
        _greeting(greeting, intro),
    ]
    plain = [greeting, "", intro, ""]
    rows = []
    for item in items:
        sub = text(lang, "email.submission.withdrawnBy", person=item["person"], at=_local_time(item["at"])) if item.get("at") else item["person"]
        rows.append(Row(title=f'{item["title"]}: {item["label"]}', sub=sub, color=RED, right=_plural(lang, "email.submission.files", item["files"]), right_muted=True))
        plain.append(f'- {item["title"]}: {item["label"]} · {sub}')
    html_parts.append(_rows(rows))
    hint = text(lang, "email.submission.withdrawnHint")
    html_parts.append(_p(escape(hint), size=13, color=MUTED))
    plain += ["", hint, ""]
    url = items[0].get("url") if can_login else None
    if url:
        html_parts.append(_button(text(lang, "email.submission.openButton"), url))
        plain += [text(lang, "email.submission.openLink", url=url), ""]
    return _finish(
        subject=_plural(lang, "email.submission.withdrawnSubject", len(items), tenant=tenant_name), brand=brand, label=_via(lang),
        card=_card("".join(html_parts)), footer=_footer(lang, tenant_name, base_url=base_url, can_login=can_login), plain=plain,
    )


# ── Datei-Import: neu anmelden (an die auftraggebende Person) ────────


def render_cloud_import(
    *, lang: str, items: list[dict], recipient_name: str, tenant_name: str, base_url: str | None, can_login: bool,
    brand: Brand | None = None, **_,
) -> Rendered:
    brand = brand or Brand(tenant_name)
    greeting = text(lang, "email.greeting", name=recipient_name)
    item = items[-1]  # neuester Stand des Auftrags
    kind = item.get("kind")
    if kind in ("cloud_import.done", "cloud_import.failed"):
        done = kind == "cloud_import.done"
        body = text(
            lang, "email.cloudImport.doneBody" if done else "email.cloudImport.failedBody", tenant=tenant_name,
            imported=item.get("imported", 0), duplicates=item.get("duplicates", 0), failed=item.get("failed", 0),
        )
        reason_key = f"email.cloudImport.reason.{item.get('error')}"
        if not done:
            reason = text(lang, reason_key) if item.get("error") and reason_key in strings_for(lang) else text(lang, "email.cloudImport.reason.generic")
            body = f"{body} {reason}"
        title_key = "email.title.cloudImportDone" if done else "email.title.cloudImportFailed"
        subject = text(lang, "email.cloudImport.doneSubject" if done else "email.cloudImport.failedSubject", tenant=tenant_name)
        button = text(lang, "email.cloudImport.reportButton")
    else:
        body = text(lang, "email.cloudImport.reauthBody", tenant=tenant_name)
        title_key = "email.title.cloudImportReauth"
        subject = text(lang, "email.cloudImport.reauthSubject", tenant=tenant_name)
        button = text(lang, "email.cloudImport.openButton")
    html_parts = [
        _kicker(text(lang, "email.kicker.cloudImport"), RED if kind == "cloud_import.failed" else NAVY),
        _title(text(lang, title_key)),
        _greeting(greeting, body),
    ]
    plain = [greeting, "", body, ""]
    # Link nur mit der (nicht geheimen) Auftrags-ID, der Bericht prüft Rechte und Mandant
    job_id = str(item.get("job_id") or "")
    link = f"{base_url}/files/import" + (f"?job={job_id}" if job_id else "") if base_url and can_login else None
    if link:
        html_parts.append(_button(button, link))
        plain += [f"{button}: {link}", ""]
    return _finish(
        subject=subject, brand=brand, label=_via(lang),
        card=_card("".join(html_parts)), footer=_footer(lang, tenant_name, base_url=base_url, can_login=can_login), plain=plain,
    )


# ── Sicherheitshinweis zu einem Vorfall (an die Vereins-Admins, 1.7) ──

_INCIDENT_INTRO = {"spraying": "net", "network": "net", "cross_tenant": "net", "account_attack": "account", "tenant": "tenant"}


def render_incident_notice(
    *, lang: str, items: list[dict], recipient_name: str, tenant_name: str, base_url: str | None, can_login: bool,
    brand: Brand | None = None, **_,
) -> Rendered:
    """Plattform informiert den Verein über einen Vorfall: Zeitraum und nur die eigenen Zahlen
    (Fehlversuche, betroffene Konten), keine Netze, Pseudonyme oder andere Vereine, kein Link."""
    brand = brand or Brand(tenant_name)
    item = items[-1]
    greeting = text(lang, "email.greeting", name=recipient_name)
    intro = text(lang, f"email.incidentNotice.intro.{_INCIDENT_INTRO.get(item['rule'], 'other')}", tenant=tenant_name)
    rows = [
        Row(title=text(lang, "email.incidentNotice.period", start=_local_time(item["start"]), end=_local_time(item["end"])), marker="none"),
        Row(title=_plural(lang, "email.incidentNotice.failures", item["failures"], tenant=tenant_name), marker="none", color=RED),
        Row(title=_plural(lang, "email.incidentNotice.accounts", item["accounts"]), marker="none"),
    ]
    hint = text(lang, "email.incidentNotice.hint", incident=item["incident"])
    html_parts = [
        _kicker(text(lang, "email.kicker.incident"), RED),
        _title(text(lang, "email.title.incidentNotice", tenant=tenant_name)),
        _greeting(greeting, intro),
        _rows(rows),
        _box(escape(hint), background=AMBER_SOFT, color=AMBER),
    ]
    plain = [greeting, "", intro, "", *[f"- {row.title}" for row in rows], "", hint, ""]
    return _finish(
        subject=text(lang, "email.incidentNotice.subject", tenant=tenant_name), brand=brand, label=_via(lang),
        card=_card("".join(html_parts)),
        footer=_footer(lang, tenant_name, base_url=base_url, can_login=can_login, settings=False, extra=(text(lang, "email.incidentNotice.mandatory"),)),
        plain=plain,
    )


# ── Externe Quellen: Verbindung pausiert (an die einrichtende Person) ────────


def render_integration(
    *, lang: str, items: list[dict], recipient_name: str, tenant_name: str, base_url: str | None, can_login: bool,
    brand: Brand | None = None, **_,
) -> Rendered:
    brand = brand or Brand(tenant_name)
    greeting = text(lang, "email.greeting", name=recipient_name)
    item = items[-1]
    reason_key = f"email.integration.reason.{item.get('reason')}"
    reason = text(lang, reason_key) if item.get("reason") and reason_key in strings_for(lang) else text(lang, "email.integration.reason.generic")
    body = text(lang, "email.integration.pausedBody", tenant=tenant_name, name=item.get("name") or "eCamp")
    html_parts = [
        _kicker(text(lang, "email.kicker.integration"), RED),
        _title(text(lang, "email.title.integrationPaused")),
        _greeting(greeting, f"{body} {reason}"),
    ]
    plain = [greeting, "", f"{body} {reason}", ""]
    link = f"{base_url}/tenant-settings/external-sources" if base_url and can_login else None
    button = text(lang, "email.integration.openButton")
    if link:
        html_parts.append(_button(button, link))
        plain += [f"{button}: {link}", ""]
    return _finish(
        subject=text(lang, "email.integration.pausedSubject", tenant=tenant_name), brand=brand, label=_via(lang),
        card=_card("".join(html_parts)), footer=_footer(lang, tenant_name, base_url=base_url, can_login=can_login), plain=plain,
    )


# ── Anwesenheit pro Termin (1.16): Termin verschoben, Abmeldungen an die Leitung ────────


def _event_when(item: dict) -> str:
    day = date.fromisoformat(item["date"]).strftime("%d.%m.%Y") if item.get("date") else ""
    return " · ".join(part for part in (day, item.get("start_time") or "", item.get("location") or "") if part)


def render_event(
    *, lang: str, group: str, items: list[dict], recipient_name: str, tenant_name: str, base_url: str | None, can_login: bool,
    brand: Brand | None = None, **_,
) -> Rendered:
    """Nie mit dem Abmeldegrund (Konzept 4.2)."""
    brand = brand or Brand(tenant_name)
    greeting = text(lang, "email.greeting", name=recipient_name)
    declined = group == "event.declined"
    intro = text(lang, "email.events.declinedIntro" if declined else "email.events.rescheduledIntro", tenant=tenant_name)
    rows = [
        # Vertraulicher Termin (K6): nur ein neutraler Hinweis, Details nur über den Link in hocX
        Row(title=text(lang, "email.events.confidentialRow"), sub="") if item.get("confidential") else
        Row(title=f"{item.get('name')} – {item.get('title')}" if declined else str(item.get("title") or ""),
            sub=(text(lang, "email.events.declinedLate") + " · " if declined and item.get("late") else "") + _event_when(item))
        for item in items
    ]
    html_parts = [
        _kicker(text(lang, "email.kicker.events")),
        _title(text(lang, "email.title.eventsDeclined" if declined else "email.title.eventsRescheduled")),
        _greeting(greeting, intro),
        _rows(rows),
    ]
    plain = [greeting, "", intro, "", *[f"- {row.title} ({row.sub})" if row.sub else f"- {row.title}" for row in rows], ""]
    path = "/events" if declined else "/"
    if base_url and can_login:
        button = text(lang, "email.events.openButton" if declined else "email.events.respondButton")
        html_parts.append(_button(button, f"{base_url}{path}"))
        plain += [f"{button}: {base_url}{path}", ""]
    subject_key = "email.events.declinedSubject" if declined else "email.events.rescheduledSubject"
    return _finish(
        subject=text(lang, subject_key, tenant=tenant_name, count=len(items)), brand=brand, label=_via(lang),
        card=_card("".join(html_parts)), footer=_footer(lang, tenant_name, base_url=base_url, can_login=can_login), plain=plain,
    )


# ── Mitteilung des Betreibers: Liste der Unterauftragsbearbeiter geändert ────────


_SUBPROCESSOR_STATUS = ("new", "changed", "removed")


def _subprocessor_changes_heading(lang: str, changes: list[dict]) -> str:
    """«Was sich ändert · 1 neu, 1 geändert, 1 entfällt» (nur vorhandene Arten)."""
    parts = []
    for status in _SUBPROCESSOR_STATUS:
        count = sum(1 for change in changes if change.get("status") == status)
        if count:
            parts.append(_plural(lang, f"email.platform.subprocessorsCount.{status}", count))
    return text(lang, "email.platform.subprocessorsChangesHeading", counts=", ".join(parts))


def _subprocessor_row(lang: str, change: dict) -> Row:
    status = change["status"]
    details = [str(change.get(field) or "").strip() for field in ("purpose", "country", "data_categories")]
    previous = str(change.get("previous_name") or "").strip()
    if previous:
        details.append(text(lang, "email.platform.subprocessorsPreviousName", name=previous))
    return Row(
        title=str(change.get("name") or ""), sub=" · ".join(part for part in details if part),
        right=text(lang, f"email.platform.subprocessorsStatus.{status}"), marker="dot",
        color=NAVY if status == "new" else SUBTLE, done=status == "removed",
    )


def render_subprocessors_changed(
    *, lang: str, items: list[dict], recipient_name: str, tenant_name: str, base_url: str | None, can_login: bool,
    brand: Brand | None = None, **_,
) -> Rendered:
    brand = brand or Brand(tenant_name)
    greeting = text(lang, "email.greeting", name=recipient_name)
    body = text(lang, "email.platform.subprocessorsBody", tenant=tenant_name)
    hint = text(lang, "email.platform.subprocessorsHint")
    item = items[-1]  # jüngste Information des Betreibers
    html_parts = [
        _kicker(text(lang, "email.kicker.platform")),
        _title(text(lang, "email.title.subprocessorsChanged")),
        _greeting(greeting, body),
    ]
    plain = [greeting, "", body, ""]
    # Datum des Wechsels (Ankündigung vorab) und kurzer Text des Betreibers - beide optional,
    # der Text ist Eingabe aus dem Adminportal und wird escaped
    try:
        effective = date.fromisoformat(str(item.get("effective_date"))).strftime("%d.%m.%Y") if item.get("effective_date") else None
    except ValueError:
        effective = None
    if effective:
        line = text(lang, "email.platform.subprocessorsEffective", date=effective)
        html_parts.append(_p(escape(line), weight=600))
        plain += [line, ""]
    # Änderungen seit der vorherigen Mitteilung (1.11): dieselbe Liste wie im Popup
    changes = [change for change in item.get("changes") or [] if change.get("status") in _SUBPROCESSOR_STATUS]
    if changes:
        heading = _subprocessor_changes_heading(lang, changes)
        rows = [_subprocessor_row(lang, change) for change in changes]
        html_parts.append(_rows(rows, heading=heading))
        plain += [heading, *[f"- {row.right}: {row.title}" + (f" ({row.sub})" if row.sub else "") for row in rows], ""]
    note = str(item.get("message") or "").strip()
    if note:
        label = text(lang, "email.platform.subprocessorsMessageLabel")
        html_parts.append(_p(f"{escape(label)}<br>{escape(note)}"))
        plain += [f"{label} {note}", ""]
    html_parts.append(_p(escape(hint), size=13, color=MUTED))
    plain += [hint, ""]
    # Öffentliche Seite (keine Anmeldung nötig); ohne konfigurierte Website-Domain ohne Link
    url = item.get("url")
    if url:
        button = text(lang, "email.platform.subprocessorsButton")
        html_parts.append(_button(button, url))
        plain += [f"{button}: {url}", ""]
    return _finish(
        subject=text(lang, "email.platform.subprocessorsSubject"), brand=brand, label=_via(lang),
        card=_card("".join(html_parts)), footer=_footer(lang, tenant_name, base_url=base_url, can_login=can_login), plain=plain,
    )


# ── Mitteilung des Betreibers: neue Version des Auftragsbearbeitungsvertrags ──


def render_dpa_published(
    *, lang: str, items: list[dict], recipient_name: str, tenant_name: str, base_url: str | None, can_login: bool,
    brand: Brand | None = None, **_,
) -> Rendered:
    """Neue AVV-Version veröffentlicht (1.10): Version, Gültig-ab, bisher angenommene Fassung gilt
    bis zur Annahme weiter; Link in die Einstellungen › Datenschutz (nur mit Login)."""
    brand = brand or Brand(tenant_name)
    item = items[-1]
    greeting = text(lang, "email.greeting", name=recipient_name)
    body = text(lang, "email.platform.dpaBody", tenant=tenant_name, version=str(item.get("version") or ""))
    try:
        valid_from = date.fromisoformat(str(item.get("valid_from"))).strftime("%d.%m.%Y") if item.get("valid_from") else None
    except ValueError:
        valid_from = None
    html_parts = [_kicker(text(lang, "email.kicker.platform")), _title(text(lang, "email.title.dpaPublished")), _greeting(greeting, body)]
    plain = [greeting, "", body, ""]
    if valid_from:
        line = text(lang, "email.platform.dpaValidFrom", date=valid_from)
        html_parts.append(_p(escape(line), weight=600))
        plain += [line, ""]
    previous = str(item.get("previous") or "").strip()
    keep = text(lang, "email.platform.dpaPrevious", version=previous) if previous else text(lang, "email.platform.dpaNoPrevious")
    html_parts.append(_p(escape(keep)))
    plain += [keep, ""]
    # «Was ist neu?» - Text des Betreibers (escaped, Zeilenumbrüche bleiben)
    summary = str(item.get("change_summary") or "").strip()
    if summary:
        label = text(lang, "email.platform.dpaChanges")
        html_parts.append(_box(f'<strong style="font-weight:600">{escape(label)}</strong><br>{escape(summary).replace(chr(10), "<br>")}'))
        plain += [label, summary, ""]
    hint = text(lang, "email.platform.dpaHint")
    html_parts.append(_p(escape(hint), size=13, color=MUTED))
    plain += [hint, ""]
    if base_url and can_login:
        url = f"{base_url}/tenant-settings/privacy?dpa=review"
        button = text(lang, "email.platform.dpaButton")
        html_parts.append(_button(button, url))
        plain += [f"{button}: {url}", ""]
    return _finish(
        subject=text(lang, "email.platform.dpaSubject", version=str(item.get("version") or "")), brand=brand, label=_via(lang),
        card=_card("".join(html_parts)),
        footer=_footer(lang, tenant_name, base_url=base_url, can_login=can_login, settings=False, extra=(text(lang, "email.platform.mandatory"),)),
        plain=plain,
    )


# ── Mitteilung des Betreibers: Verletzung der Datensicherheit (Verzeichnis, RUNBOOK 28.8.1) ──


def render_privacy_breach(
    *, lang: str, items: list[dict], recipient_name: str, tenant_name: str, base_url: str | None, can_login: bool,
    brand: Brand | None = None, **_,
) -> Rendered:
    """Meldung einer Verletzung der Datensicherheit an die Vereins-Admins. Der Text stammt vom
    Betreiber (Vorlage RUNBOOK 28.8.1, im Plattform-Admin bearbeitet) und wird escaped; je Verein
    eine eigene Mail, nie andere Vereine im Text oder als Empfänger. Landen mehrere Meldungen in
    einer Mail (Erst- und Nachmeldung oder zwei Einträge vor dem nächsten Versandlauf), stehen ALLE
    Texte darin, in der Reihenfolge ihres Entstehens - keine Pflichtmitteilung geht verloren."""
    del base_url
    brand = brand or Brand(tenant_name)
    references = list(dict.fromkeys(str(item.get("reference") or "") for item in items))
    joined = ", ".join(ref for ref in references if ref)
    greeting = text(lang, "email.greeting", name=recipient_name)
    intro = text(lang, "email.platform.breachIntro", tenant=tenant_name, reference=joined)
    html_parts = [
        _kicker(text(lang, "email.kicker.incident"), RED), _title(text(lang, "email.title.privacyBreach")), _greeting(greeting, intro),
    ]
    plain = [greeting, "", intro, ""]
    for item in items:
        message = str(item.get("message") or "").strip()
        if not message:
            continue
        if len(items) > 1:
            heading = str(item.get("reference") or "")
            html_parts.append(_p(escape(heading), weight=600, margin="0 0 8px"))
            plain += [heading]
        paragraphs = [part.strip() for part in message.replace("\r\n", "\n").split("\n\n") if part.strip()]
        for part in paragraphs:
            html_parts.append(_p(escape(part).replace("\n", "<br>")))
        plain += [message, ""]
    hint = text(lang, "email.platform.breachHint")
    html_parts.append(_box(escape(hint), background=AMBER_SOFT, color=AMBER))
    plain += [hint, ""]
    return _finish(
        subject=text(lang, "email.platform.breachSubject", tenant=tenant_name, reference=joined),
        brand=brand, label=_via(lang), card=_card("".join(html_parts)),
        footer=_footer(lang, tenant_name, base_url=None, can_login=can_login, settings=False, extra=(text(lang, "email.platform.mandatory"),)),
        plain=plain,
    )


# ── Mitteilung des Betreibers an die Vereins-Admins (Sammelaktion im Adminportal, 1.10) ──────


def render_announcement(
    *, lang: str, items: list[dict], recipient_name: str, tenant_name: str, base_url: str | None, can_login: bool,
    brand: Brand | None = None, **_,
) -> Rendered:
    """Betreff und Text kommen vom Betreiber (Eingabe im Adminportal) und werden escaped;
    Zeilenumbrüche bleiben erhalten. Jüngste Mitteilung zuerst, falls mehrere zusammenkommen."""
    brand = brand or Brand(tenant_name)
    greeting = text(lang, "email.greeting", name=recipient_name)
    # Kommen mehrere Mitteilungen im selben Versandlauf zusammen, stehen alle in der Mail.
    fallback = text(lang, "email.platform.announcementFallbackSubject")
    subject = str(items[-1].get("subject") or "").strip() or fallback
    hint = text(lang, "email.platform.announcementHint", tenant=tenant_name)
    html_parts = [_kicker(text(lang, "email.kicker.platform")), _title(subject), _greeting(greeting)]
    plain = [greeting, ""]
    for index, item in enumerate(items):
        own_subject = str(item.get("subject") or "").strip() or fallback
        message = str(item.get("message") or "").strip()
        if len(items) > 1:
            html_parts.append(_p(escape(own_subject), weight=600, margin="16px 0 4px" if index else "0 0 4px"))
            plain.append(own_subject)
        html_parts.append(_p("<br>".join(escape(line) for line in message.splitlines())))
        plain += [message, ""]
    html_parts.append(_p(escape(hint), size=13, color=MUTED))
    plain += [hint, ""]
    return _finish(
        subject=text(lang, "email.platform.announcementSubject", subject=subject), brand=brand, label=_via(lang),
        card=_card("".join(html_parts)), footer=_footer(lang, tenant_name, base_url=base_url, can_login=can_login), plain=plain,
    )


# ── Zahlungserinnerung / Mahnung (Cashflow, von Hand, 1.10) ────────────────────────────────


def render_charge_reminder(
    *, lang: str, items: list[dict], recipient_name: str, tenant_name: str, base_url: str | None, can_login: bool,
    brand: Brand | None = None, **_,
) -> Rendered:
    brand = brand or Brand(tenant_name)
    greeting = text(lang, "email.greeting", name=recipient_name)
    # Mehrere Forderungen im selben Versandlauf: eine Mail, höchste Stufe, jede Forderung als Kasten
    level = min(max(max(int(item.get("level") or 1) for item in items), 1), 3)
    total = money(Decimal(sum(int(item.get("amount_rp") or 0) for item in items)) / 100, "CHF")
    title = text(lang, f"email.chargeReminder.title{level}")
    body = text(lang, f"email.chargeReminder.body{level}", tenant=tenant_name, amount=total)
    hint = text(lang, "email.chargeReminder.hint")
    html_parts = [_kicker(text(lang, "email.kicker.platform"), AMBER if level < 3 else RED), _title(title), _greeting(greeting, body)]
    plain = [greeting, "", body, ""]
    for item in items:
        amount = money(Decimal(int(item.get("amount_rp") or 0)) / 100, "CHF")
        period = text(
            lang, "email.chargeReminder.period",
            start=_fmt(date.fromisoformat(item["period_start"])), end=_fmt(date.fromisoformat(item["period_end"])),
        )
        due = text(lang, "email.chargeReminder.due", date=_fmt(date.fromisoformat(item["due_on"])))
        html_parts.append(_box(f"<strong>{escape(amount)}</strong><br>{escape(period)}<br>{escape(due)}"))
        plain += [amount, period, due, ""]
    html_parts.append(_p(escape(hint), size=13, color=MUTED))
    plain += [hint, ""]
    url = items[-1].get("url")
    if url and can_login:
        button = text(lang, "email.chargeReminder.button")
        html_parts.append(_button(button, url))
        plain += [f"{button}: {url}", ""]
    return _finish(
        subject=text(lang, f"email.chargeReminder.subject{level}", tenant=tenant_name), brand=brand, label=_via(lang),
        card=_card("".join(html_parts)),
        footer=_footer(lang, tenant_name, base_url=base_url, can_login=can_login, settings=False, extra=(text(lang, "email.chargeReminder.mandatory"),)),
        plain=plain,
    )


# ── hocX Nonprofit (1.13): Nur lesen nach Entzug, Bestätigung vor Ablauf ───────────────────


def render_nonprofit(
    *, lang: str, items: list[dict], recipient_name: str, tenant_name: str, base_url: str | None, can_login: bool,
    brand: Brand | None = None, **_,
) -> Rendered:
    """Pflichtmitteilung an die Organisations-Admins (services/nonprofit_lifecycle_service.py).
    «Nur lesen» hat Vorrang, falls beide Ereignisse im selben Versandlauf zusammenkommen."""
    brand = brand or Brand(tenant_name)
    greeting = text(lang, "email.greeting", name=recipient_name)
    lapsed = any(item.get("kind") == "platform.nonprofit_lapsed" for item in items)
    key = "lapsed" if lapsed else "expiring"
    if lapsed:
        body = text(lang, "email.nonprofit.lapsedBody", tenant=tenant_name)
    else:
        expiring = next(item for item in items if item.get("kind") == "platform.nonprofit_expiring")
        expires = datetime.fromisoformat(str(expiring["expires_at"]))
        body = text(lang, "email.nonprofit.expiringBody", tenant=tenant_name, date=_fmt(expires.astimezone(TZ).date()))
    hint = text(lang, f"email.nonprofit.{key}Hint")
    html_parts = [_kicker(text(lang, "email.kicker.platform"), AMBER), _title(text(lang, f"email.nonprofit.{key}Title")), _greeting(greeting, body)]
    plain = [greeting, "", body, ""]
    html_parts.append(_box(escape(hint)))
    plain += [hint, ""]
    url = items[-1].get("url")
    if url and can_login:
        button = text(lang, f"email.nonprofit.{key}Button")
        html_parts.append(_button(button, url))
        plain += [f"{button}: {url}", ""]
    return _finish(
        subject=text(lang, f"email.nonprofit.{key}Subject", tenant=tenant_name), brand=brand, label=_via(lang),
        card=_card("".join(html_parts)),
        footer=_footer(lang, tenant_name, base_url=base_url, can_login=can_login, settings=False, extra=(text(lang, "email.nonprofit.mandatory"),)),
        plain=plain,
    )


def render_nonprofit_owner(*, lang: str, lapsed: list[str], expired: list[str], url: str | None, recipient_name: str) -> Rendered:
    """Meldung an die Plattform-Owner (Job nonprofit_lifecycle): Mandanten, deren Nonprofit-Abo nach
    Entzug nur noch lesbar ist, und Zulassungen, die ohne Bestätigung abgelaufen sind (keine Sperre,
    der Plattform-Admin entscheidet). Nur Organisationsnamen, keine Personendaten."""
    greeting = text(lang, "email.greeting", name=recipient_name)
    intro = text(lang, "email.nonprofitOwner.intro")
    action = text(lang, "email.nonprofitOwner.action")
    rows = [Row(title=name, sub=text(lang, "email.nonprofitOwner.lapsed"), right="", marker="dot", color=AMBER) for name in lapsed]
    rows += [Row(title=name, sub=text(lang, "email.nonprofitOwner.expired"), right="", marker="dot", color=NAVY) for name in expired]
    hint = text(lang, "email.nonprofitOwner.hint")
    html_parts = [
        _kicker(text(lang, "email.kicker.nonprofit"), AMBER), _title(text(lang, "email.nonprofitOwner.title")), _greeting(greeting, intro),
        _rows(rows), _box(escape(hint)),
    ]
    if url:
        html_parts.append(_button(action, url))
    plain = [greeting, "", intro, ""]
    plain += [f"- {name}: {text(lang, 'email.nonprofitOwner.lapsed')}" for name in lapsed]
    plain += [f"- {name}: {text(lang, 'email.nonprofitOwner.expired')}" for name in expired]
    plain += ["", hint, ""]
    plain += [f"{action}: {url}", ""] if url else []
    html = _frame(brand=None, label=text(lang, "email.system"), card=_card("".join(html_parts)), footer_html="")
    subject = text(lang, "email.nonprofitOwner.subject", count=len(lapsed) + len(expired))
    return Rendered(subject=_one_line(subject), text="\n".join(plain), html=html)


# ── Claude-Zugriff (1.10): Hinweise an die Person und an die Verwaltung ──────


CLAUDE_KIND_KEYS = {
    "claude.connection_created": "created",
    "claude.connection_widened": "widened",
    "claude.connection_revoked": "revoked",
    "claude.connection_expiring": "expiring",
}


def _claude_areas(lang: str, areas: list[str]) -> str:
    return ", ".join(text(lang, f"email.claude.area.{area}") for area in areas) or "-"


def render_claude_connection(
    *, lang: str, items: list[dict], recipient_name: str, tenant_name: str, base_url: str | None, can_login: bool,
    brand: Brand | None = None, **_,
) -> Rendered:
    """Eine Mail je Ereignis-Bündel; der Titel folgt dem jüngsten Ereignis, die Zeilen nennen alle."""
    brand = brand or Brand(tenant_name)
    greeting = text(lang, "email.greeting", name=recipient_name)
    latest = CLAUDE_KIND_KEYS.get(items[-1].get("kind", ""), "created")
    revoked = latest == "revoked"
    rows: list[Row] = []
    lines: list[str] = []
    for item in items:
        key = CLAUDE_KIND_KEYS.get(item.get("kind", ""), "created")
        reason = item.get("reason") if key == "revoked" else None
        title = text(lang, "email.claude.row.revokedReuse" if reason == "reuse_detected" else f"email.claude.row.{key}", name=item.get("name") or "")
        meta = text(lang, "email.claude.rowMeta", areas=_claude_areas(lang, item.get("areas") or []),
                    date=_fmt(item["expires_at"].astimezone(TZ).date()) if item.get("expires_at") else "-")
        rows.append(Row(title=title, sub=meta))
        lines.append(f"- {title} ({meta})")
    intro = text(lang, f"email.claude.intro.{latest}", tenant=tenant_name)
    hint = text(lang, "email.claude.hintRevoked" if revoked else "email.claude.hint")
    html_parts = [
        _kicker(text(lang, "email.kicker.claude"), RED if latest in ("created", "widened", "revoked") else NAVY),
        _title(text(lang, f"email.claude.title.{latest}")),
        _greeting(greeting, intro),
        _rows(rows),
        _box(escape(hint), background=AMBER_SOFT, color=AMBER),
    ]
    plain = [greeting, "", intro, "", *lines, "", hint, ""]
    link = f"{base_url}/profile/connections" if base_url and can_login else None
    button = text(lang, "email.claude.openButton")
    if link:
        html_parts.append(_button(button, link))
        plain += [f"{button}: {link}", ""]
    return _finish(
        subject=text(lang, f"email.claude.subject.{latest}", tenant=tenant_name), brand=brand, label=_via(lang),
        card=_card("".join(html_parts)),
        footer=_footer(lang, tenant_name, base_url=base_url, can_login=can_login, settings=False, extra=(text(lang, "email.claude.mandatory"),)),
        plain=plain,
    )


def render_claude_admin(
    *, lang: str, items: list[dict], recipient_name: str, tenant_name: str, base_url: str | None, can_login: bool,
    brand: Brand | None = None, **_,
) -> Rendered:
    brand = brand or Brand(tenant_name)
    greeting = text(lang, "email.greeting", name=recipient_name)
    rows: list[Row] = []
    lines: list[str] = []
    for item in items:
        limit = text(lang, f"email.claude.limit.{item.get('limit')}") if item.get("limit") else ""
        title = text(lang, "email.claude.limitRow", name=item.get("name") or "", person=item.get("person") or "")
        rows.append(Row(title=title, sub=limit, color=AMBER))
        lines.append(f"- {title} ({limit})")
    intro = text(lang, "email.claude.limitIntro", tenant=tenant_name)
    hint = text(lang, "email.claude.limitHint")
    html_parts = [
        _kicker(text(lang, "email.kicker.claude"), AMBER),
        _title(text(lang, "email.claude.title.dailyLimit")),
        _greeting(greeting, intro),
        _rows(rows),
        _box(escape(hint), background=AMBER_SOFT, color=AMBER),
    ]
    plain = [greeting, "", intro, "", *lines, "", hint, ""]
    link = f"{base_url}/tenant-settings/claude" if base_url and can_login else None
    button = text(lang, "email.claude.limitButton")
    if link:
        html_parts.append(_button(button, link))
        plain += [f"{button}: {link}", ""]
    return _finish(
        subject=text(lang, "email.claude.subject.dailyLimit", tenant=tenant_name), brand=brand, label=_via(lang),
        card=_card("".join(html_parts)), footer=_footer(lang, tenant_name, base_url=base_url, can_login=can_login), plain=plain,
    )


# ── Einrichtung abschliessen (Einrichtung 1.11) ─────────────────────────────────────────


def render_setup_reminder(
    *, lang: str, items: list[dict], recipient_name: str, tenant_name: str, base_url: str | None, can_login: bool,
    brand: Brand | None = None, **_,
) -> Rendered:
    brand = brand or Brand(tenant_name)
    greeting = text(lang, "email.greeting", name=recipient_name)
    count = max(int(items[-1].get("open") or 0), 1)
    body = _plural(lang, "email.setup.reminderBody", count, tenant=tenant_name)
    html_parts = [
        _kicker(text(lang, "email.kicker.setup")),
        _title(text(lang, "email.title.setupReminder")),
        _greeting(greeting, body),
    ]
    plain = [greeting, "", body, ""]
    link = f"{base_url}/setup" if base_url and can_login else None
    if link:
        button = text(lang, "email.setup.reminderButton")
        html_parts.append(_button(button, link))
        plain += [f"{button}: {link}", ""]
    return _finish(
        subject=text(lang, "email.setup.reminderSubject", tenant=tenant_name), brand=brand, label=_via(lang),
        card=_card("".join(html_parts)), footer=_footer(lang, tenant_name, base_url=base_url, can_login=can_login), plain=plain,
    )


def render_setup_desktop_link(
    *, lang: str, items: list[dict], recipient_name: str, tenant_name: str, base_url: str | None, can_login: bool,
    brand: Brand | None = None, **_,
) -> Rendered:
    """Selbst angeforderter Link «Am Computer weitermachen»: ohne Token, Anmeldung wie immer."""
    brand = brand or Brand(tenant_name)
    greeting = text(lang, "email.greeting", name=recipient_name)
    body = text(lang, "email.setup.desktopBody", tenant=tenant_name)
    html_parts = [_kicker(text(lang, "email.kicker.setup")), _title(text(lang, "email.title.setupDesktopLink")), _greeting(greeting, body)]
    plain = [greeting, "", body, ""]
    step = str(items[-1].get("step") or "")
    if base_url and can_login:
        link = f"{base_url}/setup" + (f"?step={step}" if step else "")
        button = text(lang, "email.setup.desktopButton")
        html_parts.append(_button(button, link))
        plain += [f"{button}: {link}", ""]
    hint = text(lang, "email.setup.desktopHint")
    html_parts.append(_p(escape(hint), size=13, color=MUTED))
    plain += [hint, ""]
    return _finish(
        subject=text(lang, "email.setup.desktopSubject", tenant=tenant_name), brand=brand, label=_via(lang),
        card=_card("".join(html_parts)),
        footer=_footer(lang, tenant_name, base_url=base_url, can_login=can_login, settings=False), plain=plain,
    )


# ── Roadmap D (1.19): Erinnerung, Einladung/Protokoll, neue Abgaben ──────────
# Gerüst aus D0; die Lader (events.reminder_items_for, meetings.items_for,
# submissions.received_items_for) liefern die Einträge. Inhalte höchstens «intern» (Kanal mail):
# ein vertraulicher Eintrag macht die ganze Mail neutral (render_confidential, dispatch).


def _rsvp_buttons(lang: str, item: dict) -> tuple[str, list[str]]:
    """Knöpfe «Ich komme» / «Ich komme nicht» (persönlicher Link aus D1, auch ohne Login). Öffnen
    ändert nichts - die Seite verlangt eine Bestätigung (Mail-Scanner)."""
    links = item.get("rsvp_links") or {}
    yes, no = links.get("yes"), links.get("no")
    if not yes or not no:
        return "", []
    labels = text(lang, "email.eventReminder.comeButton"), text(lang, "email.eventReminder.notComeButton")
    html = _button(labels[0], yes) + _button(labels[1], no)
    return html, [f"{labels[0]}: {yes}", f"{labels[1]}: {no}"]


def _reminder_row(lang: str, item: dict) -> Row:
    if item.get("confidential"):
        return Row(title=text(lang, "email.eventReminder.confidentialRow"))
    days = int(item.get("days") or 0)
    right = text(lang, "email.eventReminder.tomorrow") if days == 1 else text(lang, "email.eventReminder.inDays", count=days)
    return Row(title=str(item.get("title") or ""), sub=_event_when(item), right=right, right_muted=True)


def render_event_reminder(
    *, lang: str, items: list[dict], recipient_name: str, tenant_name: str, base_url: str | None, can_login: bool,
    brand: Brand | None = None, **_,
) -> Rendered:
    """Erinnerung an Termine (Art event.reminder): mehrere Termine am selben Morgen in einer Mail,
    nie mit Namen anderer Personen."""
    brand = brand or Brand(tenant_name)
    greeting = text(lang, "email.greeting", name=recipient_name)
    intro = text(lang, "email.eventReminder.intro", tenant=tenant_name)
    rows = [_reminder_row(lang, item) for item in items]
    html_parts = [_kicker(text(lang, "email.eventReminder.kicker")), _title(text(lang, "email.eventReminder.title")), _greeting(greeting, intro), _rows(rows)]
    plain = [greeting, "", intro, "", *[f"- {row.title} ({row.sub})" if row.sub else f"- {row.title}" for row in rows], ""]
    if len(items) == 1:
        buttons, lines = _rsvp_buttons(lang, items[0])
        if buttons:
            html_parts.append(buttons)
            plain += [*lines, ""]
    if base_url and can_login:
        button = text(lang, "email.eventReminder.openButton")
        html_parts.append(_button(button, f"{base_url}/"))
        plain += [f"{button}: {base_url}/", ""]
    return _finish(
        subject=_plural(lang, "email.eventReminder.subject", len(items), tenant=tenant_name), brand=brand, label=_via(lang),
        card=_card("".join(html_parts)), footer=_footer(lang, tenant_name, base_url=base_url, can_login=can_login), plain=plain,
    )


def render_meeting_mail(
    *, lang: str, group: str, items: list[dict], recipient_name: str, tenant_name: str, base_url: str | None, can_login: bool,
    brand: Brand | None = None, **_,
) -> Rendered:
    """Einladung (meeting.invitation) bzw. Protokoll (meeting.protocol) aus dem Versand-Dialog: je
    Versand eine Mail (Gruppe je Versand), der Freitext des Absenders nur als Text (escaped)."""
    brand = brand or Brand(tenant_name)
    item = items[-1]
    protocol = group == "meeting.protocol"
    part = "Protocol" if protocol else "Invitation"
    greeting = text(lang, "email.greeting", name=recipient_name)
    intro = text(lang, f"email.meeting.intro{part}", tenant=tenant_name)
    title = str(item.get("title") or "")
    html_parts = [_kicker(text(lang, f"email.meeting.kicker{part}")), _title(title or text(lang, f"email.meeting.title{part}")), _greeting(greeting, intro)]
    plain = [greeting, "", intro, ""]
    when = _event_when(item)
    if when:
        html_parts.append(_p(escape(when), size=14, color=MUTED))
        plain += [when, ""]
    if item.get("draft"):
        note = text(lang, "email.meeting.draftNote")
        html_parts.append(_box(escape(note), background=AMBER_SOFT, color=AMBER))
        plain += [note, ""]
    message = str(item.get("message") or "").strip()
    if message:
        html_parts.append(_box(escape(message).replace("\n", "<br>")))
        plain += [message, ""]
    agenda = [str(entry) for entry in item.get("agenda") or [] if str(entry).strip()]
    if agenda:
        html_parts.append(_rows([Row(title=entry) for entry in agenda], heading=text(lang, "email.meeting.agendaHeading")))
        plain += [text(lang, "email.meeting.agendaHeading"), *[f"- {entry}" for entry in agenda], ""]
    if not protocol:
        buttons, lines = _rsvp_buttons(lang, item)
        if buttons:
            html_parts.append(buttons)
            plain += [*lines, ""]
    for flag, key in (("pdf_attached", "email.meeting.pdfAttached"), ("ics_attached", "email.meeting.icsAttached")):
        if item.get(flag):
            note = text(lang, key)
            html_parts.append(_p(escape(note), size=13, color=MUTED))
            plain += [note, ""]
    url = item.get("url")
    if url and base_url and can_login:
        button = text(lang, f"email.meeting.openButton{part}")
        html_parts.append(_button(button, url))
        plain += [f"{button}: {url}", ""]
    # Betreff aus dem Versand-Dialog (Schnappschuss), sonst der Vorschlag
    subject = str(item.get("subject") or "").strip() or text(lang, f"email.meeting.subject{part}", tenant=tenant_name, title=title)
    rendered = _finish(
        subject=subject, brand=brand, label=_via(lang),
        card=_card("".join(html_parts)), footer=_footer(lang, tenant_name, base_url=base_url, can_login=can_login), plain=plain,
    )
    attachments = tuple(item.get("attachments") or ())
    return Rendered(subject=rendered.subject, text=rendered.text, html=rendered.html, attachments=attachments) if attachments else rendered


def render_submission_received(
    *, lang: str, items: list[dict], recipient_name: str, tenant_name: str, base_url: str | None, can_login: bool,
    brand: Brand | None = None, **_,
) -> Rendered:
    """Neue Abgaben (submission.received): nur Titel der Abgabe und Anzahl - nie Dateinamen, Inhalte
    oder Namen der Einreichenden."""
    brand = brand or Brand(tenant_name)
    greeting = text(lang, "email.greeting", name=recipient_name)
    intro = text(lang, "email.arrivals.intro", tenant=tenant_name)
    # Mehrere Meldungen zur selben Abgabe (Läufe bis 18:00) als eine Zeile mit der Summe
    totals: dict[str, list] = {}
    for index, item in enumerate(items):
        key = str(item.get("ref") or f"#{index}")
        entry = totals.setdefault(key, [str(item.get("title") or ""), 0])
        entry[1] += int(item.get("count") or 0)
    rows = [
        Row(title=title or text(lang, "email.arrivals.neutralTitle"), right=_plural(lang, "email.arrivals.count", count), right_muted=True)
        for title, count in totals.values()
    ]
    total = sum(count for _, count in totals.values())
    html_parts = [_kicker(text(lang, "email.arrivals.kicker")), _title(text(lang, "email.arrivals.title")), _greeting(greeting, intro), _rows(rows)]
    plain = [greeting, "", intro, "", *[f"- {row.title}: {row.right}" for row in rows], ""]
    if base_url and can_login:
        button = text(lang, "email.arrivals.openButton")
        html_parts.append(_button(button, f"{base_url}/submission-assignments"))
        plain += [f"{button}: {base_url}/submission-assignments", ""]
    return _finish(
        subject=_plural(lang, "email.arrivals.subject", total, tenant=tenant_name), brand=brand, label=_via(lang),
        card=_card("".join(html_parts)), footer=_footer(lang, tenant_name, base_url=base_url, can_login=can_login), plain=plain,
    )


# ── Anfragen mit Entscheid (1.20 K12) ───────────────────


def _approval_amount(item: dict) -> str:
    amount = item.get("amount_rappen")
    return money(Decimal(int(amount)) / 100, str(item.get("currency") or "CHF")) if amount is not None else ""


def _approval_label(lang: str, item: dict) -> str:
    kind = str(item.get("type") or "")
    if kind == "supplier_invoice":
        return text(lang, "email.approvals.typeSupplierInvoice", number=str(item.get("number") or ""))
    return text(lang, f"email.approvals.type.{kind}") if kind in ("expense_claim",) else text(lang, "email.approvals.typeOther")


def render_approvals_requested(
    *, lang: str, items: list[dict], recipient_name: str, tenant_name: str, base_url: str | None, can_login: bool,
    brand: Brand | None = None, **_,
) -> Rendered:
    """Zu entscheiden (approval.requested/reminder/supplier_invoice): nur Art, Betrag, Datum - kein Freitext."""
    brand = brand or Brand(tenant_name)
    greeting = text(lang, "email.greeting", name=recipient_name)
    intro = text(lang, "email.approvals.requestedIntro", tenant=tenant_name)
    rows = []
    for item in items:
        sub = text(lang, "email.approvals.reminderSub") if item.get("reminder") else ""
        submitted = item.get("submitted_at")
        if isinstance(submitted, datetime):
            sub = (sub + " · " if sub else "") + text(lang, "email.approvals.submittedOn", date=_fmt(submitted.astimezone(TZ).date()))
        rows.append(Row(title=_approval_label(lang, item), sub=sub, right=_approval_amount(item), right_strong=True))
    html_parts = [_kicker(text(lang, "email.approvals.kicker")), _title(text(lang, "email.approvals.requestedTitle")),
                  _greeting(greeting, intro), _rows(rows)]
    plain = [greeting, "", intro, "", *[f"- {row.title}{' · ' + row.sub if row.sub else ''}: {row.right}" for row in rows], ""]
    if base_url and can_login:
        button = text(lang, "email.approvals.openButton")
        html_parts.append(_button(button, f"{base_url}/my-tasks"))
        plain += [f"{button}: {base_url}/my-tasks", ""]
    return _finish(
        subject=_plural(lang, "email.approvals.requestedSubject", len(items), tenant=tenant_name), brand=brand, label=_via(lang),
        card=_card("".join(html_parts)), footer=_footer(lang, tenant_name, base_url=base_url, can_login=can_login), plain=plain,
    )


def render_approvals_decided(
    *, lang: str, items: list[dict], recipient_name: str, tenant_name: str, base_url: str | None, can_login: bool,
    brand: Brand | None = None, **_,
) -> Rendered:
    """Entschieden (approval.decided) an die anfragende Person: Art, Betrag, Ergebnis - die Begründung steht nur in hocX."""
    brand = brand or Brand(tenant_name)
    greeting = text(lang, "email.greeting", name=recipient_name)
    intro = text(lang, "email.approvals.decidedIntro", tenant=tenant_name)
    rows = [
        Row(title=_approval_label(lang, item), sub=text(lang, f"email.approvals.status.{item.get('status')}"), right=_approval_amount(item))
        for item in items
    ]
    html_parts = [_kicker(text(lang, "email.approvals.kicker")), _title(text(lang, "email.approvals.decidedTitle")),
                  _greeting(greeting, intro), _rows(rows)]
    plain = [greeting, "", intro, "", *[f"- {row.title} · {row.sub}: {row.right}" for row in rows], ""]
    if base_url and can_login:
        button = text(lang, "email.approvals.mineButton")
        html_parts.append(_button(button, f"{base_url}/my-tasks?view=mine"))
        plain += [f"{button}: {base_url}/my-tasks?view=mine", ""]
    return _finish(
        subject=_plural(lang, "email.approvals.decidedSubject", len(items), tenant=tenant_name), brand=brand, label=_via(lang),
        card=_card("".join(html_parts)), footer=_footer(lang, tenant_name, base_url=base_url, can_login=can_login), plain=plain,
    )


# ── Vertraulich (1.16, K7): neutraler Hinweis statt Inhalt ───────────────────


def render_confidential(
    *, lang: str, group: str, items: list[dict], recipient_name: str, tenant_name: str, base_url: str | None, can_login: bool,
    brand: Brand | None = None, **_,
) -> Rendered:
    """Mail zu einem Objekt ab «vertraulich» (services/notification_classification.py): nur ein neutraler
    Text und der Link in hocX - kein Titel, Inhalt, Name, Betrag oder Datum, auch nicht im Betreff.
    Für alle Arten gleich; der Link führt auf die Liste bzw. (genau ein Objekt) direkt darauf."""
    from app.services.notification_classification import MAIL_LINKS

    brand = brand or Brand(tenant_name)
    greeting = text(lang, "email.greeting", name=recipient_name)
    intro = text(lang, "email.confidential.intro", tenant=tenant_name)
    html_parts = [_kicker(text(lang, "email.kicker.confidential")), _title(text(lang, "email.title.confidential")), _greeting(greeting, intro)]
    plain = [greeting, "", intro, ""]
    path, param = MAIL_LINKS.get(group, ("", None))
    if base_url and can_login:
        link = _subject_link(base_url, path, param, items) if param else f"{base_url}{path}"
        button = text(lang, "email.confidential.button")
        html_parts.append(_button(button, link))
        plain += [f"{button}: {link}", ""]
    return _finish(
        subject=text(lang, "email.confidential.subject", tenant=tenant_name), brand=brand, label=_via(lang),
        card=_card("".join(html_parts)), footer=_footer(lang, tenant_name, base_url=base_url, can_login=can_login), plain=plain,
    )


FINE_RENDERERS = {
    "fine.upcoming": render_fine_upcoming, "fine.issued": render_fine_issued, "submission.withdrawn": render_submission_withdrawn,
    "cloud_import": render_cloud_import, "security.incident_notice": render_incident_notice,
    "integration": render_integration,
    "event.rescheduled": lambda **kwargs: render_event(group="event.rescheduled", **kwargs),
    "event.declined": lambda **kwargs: render_event(group="event.declined", **kwargs),
    "platform.subprocessors": render_subprocessors_changed,
    "platform.dpa": render_dpa_published, "platform.privacy_breach": render_privacy_breach,
    "platform.announcement": render_announcement,
    "platform.charge_reminder": render_charge_reminder,
    "platform.nonprofit": render_nonprofit,
    "claude.connection": render_claude_connection,
    "claude.admin": render_claude_admin,
    "setup.reminder": render_setup_reminder,
    "setup.desktop_link": render_setup_desktop_link,
    "event.reminder": render_event_reminder,
    "meeting.invitation": lambda **kwargs: render_meeting_mail(group="meeting.invitation", **kwargs),
    "meeting.protocol": lambda **kwargs: render_meeting_mail(group="meeting.protocol", **kwargs),
    "submission.received": render_submission_received,
    "approval.requested": render_approvals_requested,
    "approval.decided": render_approvals_decided,
}


def render(*, group: str, **kwargs) -> Rendered:
    if group in SUBJECT_KEYS:
        return render_group(group=group, **kwargs)
    if group in FINE_RENDERERS:
        return FINE_RENDERERS[group](**kwargs)
    return render_account(group=group, **kwargs)


def _code_digits(code: str) -> str:
    """Code als einzelne Kästchen (Design «Bestätigungscode»), nach drei Ziffern eine Lücke."""
    cells = []
    for index, digit in enumerate(code):
        gap = 18 if index and index % 3 == 0 else 4
        cells.append(
            f'<td style="padding:0 4px 0 {gap}px"><div style="width:40px;height:50px;line-height:50px;border:1px solid #d5dbe5;'
            f'border-radius:8px;background:#ffffff;font-family:{SANS};font-size:26px;font-weight:600;color:{NAVY};'
            f'text-align:center">{escape(digit)}</div></td>'
        )
    return f'<table role="presentation" cellpadding="0" cellspacing="0" border="0" style="margin:0 0 12px -4px"><tr>{"".join(cells)}</tr></table>'


def render_login_code(
    *, lang: str, code: str, minutes: int, recipient_name: str, tenant_name: str, base_url: str | None = None,
    now: datetime | None = None,
) -> Rendered:
    """Bestätigungscode für eine Anmeldung mit erhöhtem Risiko (Konto ohne zweiten Faktor,
    app/auth_security/email_challenge.py). Der Code steht im Betreff (damit er in der Mitteilung
    sichtbar ist) und im Mailtext, nie in einem Link. «Ändere es sofort» führt ins Profil ›
    Sicherheit, sofern eine Link-Basis eingerichtet ist."""
    from datetime import UTC, timedelta

    greeting = text(lang, "email.greeting", name=recipient_name)
    intro = text(lang, "email.loginCode.intro", tenant=tenant_name)
    until = ((now or datetime.now(UTC)) + timedelta(minutes=minutes)).astimezone(TZ).strftime("%H:%M")
    valid_until = text(lang, "email.loginCode.validUntil", time=until)
    validity = text(lang, "email.loginCode.validityShort", minutes=minutes)
    lead = text(lang, "email.loginCode.ignoreLead")
    change = text(lang, "email.loginCode.changeLink")
    url = _security_url(base_url, True)
    change_html = (
        f'<a href="{escape(url, quote=True)}" style="color:{RED_DARK};font-weight:700;text-decoration:underline">{escape(change)}</a>'
        if url else f'<strong style="font-weight:700">{escape(change)}</strong>'
    )
    body_html = escape(text(lang, "email.loginCode.ignoreBody", link="\x00")).replace("\x00", change_html)
    code_panel = (
        '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="margin:4px 0 16px">'
        f'<tr><td style="background:#e9eef6;border-radius:10px;padding:18px 20px 14px">{_code_digits(code)}'
        f'<div style="font-family:{SANS};font-size:13px;line-height:1.5;color:{MUTED}">'
        f'<strong style="color:{INK};font-weight:600">{escape(valid_until)}</strong> · {escape(validity)}</div></td></tr></table>'
    )
    warning = _box(f'<strong style="font-weight:700">{escape(lead)}</strong> {body_html}', background=RED_SOFT, color=RED_DARK)
    html_parts = [
        _kicker(text(lang, "email.kicker.security"), RED), _title(text(lang, "email.title.loginCode")), _greeting(greeting, intro),
        code_panel, warning,
    ]
    body_text = text(lang, "email.loginCode.ignoreBody", link=change)
    plain = [greeting, "", intro, "", code, "", f"{valid_until} · {validity}", "", f"{lead} {body_text}"]
    plain += [url, ""] if url else [""]
    return _finish(
        subject=text(lang, "email.loginCode.subject", code=code, tenant=tenant_name), brand=Brand(tenant_name), label=_via(lang),
        card=_card("".join(html_parts)),
        footer=_footer(lang, tenant_name, base_url=None, can_login=True, settings=False, extra=(text(lang, "email.security.mandatory"),)),
        plain=plain,
    )


def render_incident_closed(
    *, lang: str, incident_label: str, status: str, actor_name: str, at: datetime, url: str | None, recipient_name: str,
) -> Rendered:
    """Sicherheitsmeldung an die anderen Plattform-Owner (1.12, app/auth_security/incident_notice.py):
    ein Vorfall wurde ohne erneuten Passkey als «Erledigt» oder «Fehlalarm» abgeschlossen. Enthält nur
    Nummer, neuen Status, Akteur (Admin-Name) und Zeit - keine Daten der Betroffenen. Nicht abschaltbar."""
    status_label = text(lang, f"email.incidentClosed.status.{status}")
    when = _local_time(at)
    greeting = text(lang, "email.greeting", name=recipient_name)
    intro = text(lang, "email.incidentClosed.intro", incident=incident_label, status=status_label, actor=actor_name, at=when)
    hint = text(lang, "email.incidentClosed.hint")
    action = text(lang, "email.incidentClosed.action")
    rows = [Row(title=incident_label, sub=text(lang, "email.incidentClosed.by", actor=actor_name), right=status_label, marker="dot", color=RED)]
    html_parts = [
        _kicker(text(lang, "email.kicker.security"), RED), _title(text(lang, "email.title.incidentClosed")), _greeting(greeting, intro),
        _rows(rows), _box(escape(hint)),
    ]
    if url:
        html_parts.append(_button(action, url))
    plain = [greeting, "", intro, "", f"{incident_label}: {status_label} ({when})", "", hint, ""]
    plain += [f"{action}: {url}", ""] if url else []
    plain.append(text(lang, "email.incidentClosed.mandatory"))
    html = _frame(
        brand=None, label=text(lang, "email.system"), card=_card("".join(html_parts)),
        footer_html=f'<p style="margin:0;font-family:{SANS};font-size:12px;color:{MUTED}">{escape(text(lang, "email.incidentClosed.mandatory"))}</p>',
    )
    subject = text(lang, "email.incidentClosed.subject", incident=incident_label, status=status_label, actor=actor_name)
    return Rendered(subject=_one_line(subject), text="\n".join(plain), html=html)


def render_admin_action_alert(
    *, lang: str, action_label: str, actor_name: str, at: datetime, facts: list[str], url: str | None, recipient_name: str,
) -> Rendered:
    """Admin-Alarm an die anderen Plattform-Owner (1.12.1, app/auth_security/admin_action_alert.py):
    eine sensible Plattform-Aktion (Organisation löschen/exportieren, Restore, Admin-Konten,
    Zugangs-Resets, Sicherheitseinstellungen). Enthält Aktion, Akteur, Zeit und vorbereitete Angaben
    (Organisation, Admin-Name, Bereich) - keine Adressen betroffener Konten. Nicht abschaltbar."""
    when = _local_time(at)
    greeting = text(lang, "email.greeting", name=recipient_name)
    intro = text(lang, "email.adminActionAlert.intro", actor=actor_name, at=when, action=action_label)
    hint = text(lang, "email.adminActionAlert.hint")
    action = text(lang, "email.adminActionAlert.action")
    mandatory = text(lang, "email.adminActionAlert.mandatory")
    rows = [Row(title=action_label, sub=when, marker="dot", color=RED)]
    rows += [Row(title=fact, marker="none") for fact in facts]
    html_parts = [
        _kicker(text(lang, "email.kicker.security"), RED), _title(text(lang, "email.title.adminActionAlert")), _greeting(greeting, intro),
        _rows(rows), _box(escape(hint), background=RED_SOFT, color=RED_DARK),
    ]
    if url:
        html_parts.append(_button(action, url))
    plain = [greeting, "", intro, "", f"{action_label} ({when})", *facts, "", hint, ""]
    plain += [f"{action}: {url}", ""] if url else []
    plain.append(mandatory)
    html = _frame(
        brand=None, label=text(lang, "email.system"), card=_card("".join(html_parts)),
        footer_html=f'<p style="margin:0;font-family:{SANS};font-size:12px;color:{MUTED}">{escape(mandatory)}</p>',
    )
    subject = text(lang, "email.adminActionAlert.subject", action=action_label, actor=actor_name)
    return Rendered(subject=_one_line(subject), text="\n".join(plain), html=html)


def render_log_chain(
    *, lang: str, kind: str, at: datetime, facts: list[str], url: str | None, recipient_name: str,
) -> Rendered:
    """Hash-Kette der Sicherheitsprotokolle (1.14, TM-06, services/log_chain_notify.py) an alle
    Plattform-Owner: ``anchor`` täglich mit dem Kopf-Hash jeder Kette (Anker ausserhalb des Servers,
    zum späteren Abgleich aufbewahren), ``broken`` sofort bei einer Abweichung. Nur Tabellennamen,
    Siegelnummern und Hashes - keine Inhalte der Protokolle. Nicht abschaltbar."""
    base = f"email.logChain.{kind}"
    when = _local_time(at)
    greeting = text(lang, "email.greeting", name=recipient_name)
    intro = text(lang, f"{base}.intro", at=when)
    hint = text(lang, f"{base}.hint")
    action = text(lang, "email.logChain.action")
    mandatory = text(lang, "email.logChain.mandatory")
    color = RED if kind == "broken" else NAVY
    rows = [Row(title=fact, marker="none") for fact in facts]
    html_parts = [
        _kicker(text(lang, "email.kicker.security"), color), _title(text(lang, f"{base}.title")), _greeting(greeting, intro),
        _rows(rows),
        _box(escape(hint), background=RED_SOFT, color=RED_DARK) if kind == "broken" else _box(escape(hint)),
    ]
    if url:
        html_parts.append(_button(action, url))
    plain = [greeting, "", intro, "", *facts, "", hint, ""]
    plain += [f"{action}: {url}", ""] if url else []
    plain.append(mandatory)
    html = _frame(
        brand=None, label=text(lang, "email.system"), card=_card("".join(html_parts)),
        footer_html=f'<p style="margin:0;font-family:{SANS};font-size:12px;color:{MUTED}">{escape(mandatory)}</p>',
    )
    return Rendered(subject=_one_line(text(lang, f"{base}.subject", at=when)), text="\n".join(plain), html=html)


def render_test(*, lang: str, base_url: str | None) -> Rendered:
    """Test-Mail aus dem Adminportal, im selben Rahmen (ohne Mandant: Kopf zeigt nur hocX)."""
    body = text(lang, "email.test.body")
    html_parts = [_kicker(text(lang, "email.kicker.test"), GREEN), _title(text(lang, "email.title.test")), _p(escape(body))]
    if base_url:
        html_parts.append(f'<a href="{escape(base_url, quote=True)}" style="font-family:Menlo,Consolas,monospace;font-size:12.5px;color:{NAVY}">{escape(base_url)}</a>')
    html = _frame(brand=None, label=text(lang, "email.system"), card=_card("".join(html_parts)), footer_html="")
    return Rendered(subject=_one_line(text(lang, "email.test.subject")), text=f"{body}\n\n{base_url or ''}".strip(), html=html)
