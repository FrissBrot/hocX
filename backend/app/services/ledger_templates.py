"""Kategorie-Vorlagen des Hauptbuchs (hocX 1.13).

Eine Vorlage ist eine Liste von Konten mit festem ``template_key``. Namen stehen nicht hier, sondern
als Übersetzung ``finances.categories.templates.<key>`` in der Oberfläche (ein eigener Name in
``ledger_account.name`` übersteuert). Nummern folgen dem Schema 3xx Aufwand, 4xx Ertrag, 5xx
Spezial. Der volle Kontenrahmen mit Gruppen (Buchhaltung, 1.18 F1): Vorlagen «jugendverein» (nach dem
Jungwacht-Kontenrahmen, sichtbar «Jugendorganisation») und «verein» («Organisation allgemein», verkürzt). Sie legen die
Hauptgruppen 100 Aktiven, 200 Passiven, 300 Aufwand, 400 Ertrag an, die Bilanzkonten (Debitoren,
Kreditoren, Eigenkapital …) und die Eröffnung; bestehende Konten ohne Gruppe ordnet der Dienst beim
Einschalten der passenden Hauptgruppe zu. Sichtbare Namen: «Jugendorganisation» bzw. «Organisation
allgemein» (Übersetzung ``finances.accounting.charts.<code>``). Umnummeriert werden nur
Vorlagen-Konten, die noch ihre Werksnummer tragen (``ledger_service.template_plan``); eigene Konten
und selbst vergebene Nummern nie.

«minimal» legt die Datenbank selbst an (``hocx_ledger_ensure_chart``, Migration 0860, feste Kopie)
- jede Organisation mit Finanzen hat sie. Weitere Vorlagen ergänzen nur fehlende Konten.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class TemplateAccount:
    key: str
    kind: str  # asset | liability | equity | income | expense | clearing
    number: str
    sort_index: int
    is_system: bool = False
    # Kontenrahmen (1.18): Gruppe (template_key der Gruppe) bzw. selbst eine Gruppe
    group: str | None = None
    is_group: bool = False


# Systemkonten: werden vom Hauptbuch selbst gebraucht (Rückfall ohne Kategorie, Bussen, Umbuchung)
# und lassen sich weder löschen noch archivieren.
SYSTEM_KEYS = frozenset({
    "other_income", "other_expense", "fines", "transfer",
    # Buchhaltung (1.18): Debitoren/Kreditoren brauchen Rechnungen (F4), Eigenkapital/Eröffnung die Berichte (F2/F3)
    "receivables", "payables", "equity", "opening",
})

# Hauptgruppe je Kontoart-Familie (Eigenkapital steht unter den Passiven, Umbuchungen ohne Gruppe)
GROUP_FOR_KIND: dict[str, str] = {
    "asset": "group_assets", "liability": "group_liabilities", "equity": "group_liabilities",
    "expense": "group_expense", "income": "group_income",
}

_GROUPS = (
    TemplateAccount("group_assets", "asset", "100", 1000, is_group=True),
    TemplateAccount("group_liabilities", "liability", "200", 2000, is_group=True),
    TemplateAccount("group_expense", "expense", "300", 3000, is_group=True),
    TemplateAccount("group_income", "income", "400", 4000, is_group=True),
)
_YOUTH = (
    TemplateAccount("camp_income", "income", "450", 50),
    TemplateAccount("js_contributions", "income", "460", 60),
    TemplateAccount("sponsoring", "income", "470", 70),
    TemplateAccount("camp_expense", "expense", "350", 150),
    TemplateAccount("food", "expense", "360", 160),
    TemplateAccount("transport", "expense", "370", 170),
    TemplateAccount("rent", "expense", "380", 180),
)


TEMPLATES: dict[str, tuple[TemplateAccount, ...]] = {
    "minimal": (
        TemplateAccount("member_fees", "income", "410", 10),
        TemplateAccount("donations", "income", "420", 20),
        TemplateAccount("events_income", "income", "430", 30),
        TemplateAccount("fines", "income", "440", 40, True),
        TemplateAccount("other_income", "income", "490", 90, True),
        TemplateAccount("material", "expense", "310", 110),
        TemplateAccount("events_expense", "expense", "320", 120),
        TemplateAccount("admin_expense", "expense", "330", 130),
        TemplateAccount("bank_fees", "expense", "340", 140),
        TemplateAccount("other_expense", "expense", "390", 190, True),
        TemplateAccount("transfer", "clearing", "590", 290, True),
    ),
    # Jugendorganisation (Lager, J+S): zusätzlich zur minimalen Vorlage
    "youth": _YOUTH,
    # «Jugendorganisation» (Code jugendverein): genau der Kontenrahmen der Jungwacht-Vorlage
    # (Anforderung 2.12.2026, Mockup «Kontenplan» 1.18). Geldkonten (111 Kasse, 112 Bank) sind die
    # Kassenbuch-Konten und bekommen ihre Nummer beim Einschalten.
    "jugendverein": (
        *_GROUPS,
        TemplateAccount("group_opening", "clearing", "500", 5000, is_group=True),
        TemplateAccount("exp_pentecost_camp", "expense", "330", 3300, group="group_expense", is_group=True),
        TemplateAccount("receivables", "asset", "114", 1140, True, "group_assets"),
        TemplateAccount("prepaid_expenses", "asset", "130", 1300, group="group_assets"),
        TemplateAccount("payables", "liability", "211", 2110, True, "group_liabilities"),
        TemplateAccount("equity", "equity", "221", 2210, True, "group_liabilities"),
        TemplateAccount("accrued_liabilities", "liability", "230", 2300, group="group_liabilities"),
        TemplateAccount("material", "expense", "310", 3100, group="group_expense"),
        TemplateAccount("camp_house", "expense", "320", 3200, group="group_expense"),
        TemplateAccount("pfila_lodging", "expense", "331", 3310, group="exp_pentecost_camp"),
        TemplateAccount("pfila_food", "expense", "332", 3320, group="exp_pentecost_camp"),
        TemplateAccount("pfila_transport", "expense", "333", 3330, group="exp_pentecost_camp"),
        TemplateAccount("pfila_program", "expense", "334", 3340, group="exp_pentecost_camp"),
        TemplateAccount("pfila_misc", "expense", "335", 3350, group="exp_pentecost_camp"),
        TemplateAccount("other_expense", "expense", "390", 3900, True, "group_expense"),
        TemplateAccount("member_fees", "income", "410", 4100, group="group_income"),
        TemplateAccount("camp_income", "income", "420", 4200, group="group_income"),
        TemplateAccount("donations", "income", "430", 4300, group="group_income"),
        TemplateAccount("fines", "income", "440", 4400, True, "group_income"),
        TemplateAccount("other_income", "income", "490", 4900, True, "group_income"),
        TemplateAccount("opening", "clearing", "501", 5010, True, "group_opening"),
        TemplateAccount("transfer", "clearing", "510", 5100, True, "group_opening"),
    ),
    # «Organisation allgemein» (Code verein): verkürzt, KMU-ähnlich
    "verein": (
        *_GROUPS,
        TemplateAccount("receivables", "asset", "114", 1140, True, "group_assets"),
        TemplateAccount("prepaid_expenses", "asset", "116", 1160, group="group_assets"),
        TemplateAccount("payables", "liability", "211", 2110, True, "group_liabilities"),
        TemplateAccount("accrued_liabilities", "liability", "213", 2130, group="group_liabilities"),
        TemplateAccount("equity", "equity", "221", 2210, True, "group_liabilities"),
        TemplateAccount("opening", "clearing", "500", 5000, True),
    ),
}

# Freie Plätze für Vorlagen-Konten, die nicht zum Kontenrahmen gehören, deren Werksnummer er aber belegt
# (z. B. «Anlässe (Ausgaben)» 320 → 340 ff., «Anlässe (Einnahmen)» 430 → 450 ff.)
DISPLACED_SLOTS: dict[str, tuple[int, ...]] = {
    "expense": (340, 350, 360, 370, 380, 391, 392, 393, 394, 395, 396, 397, 398, 399),
    "income": (450, 460, 470, 480, 491, 492, 493, 494, 495, 496, 497, 498, 499),
    "clearing": (520, 530, 540, 550, 560, 570, 580, 590),
}

# Werksnummern je Vorlagen-Konto (alle Vorlagen): nur Konten, die noch eine davon tragen, nummeriert ein
# Kontenrahmen um (ledger_service.template_plan) - auch beim Wechsel «Organisation allgemein» → «Jugendorganisation»
DEFAULT_NUMBERS: dict[str, frozenset[str]] = {
    key: frozenset(item.number for items in TEMPLATES.values() for item in items if item.key == key)
    for key in {item.key for items in TEMPLATES.values() for item in items}
}

# Vorlagen des Kontenrahmens (Buchhaltung einschalten); «minimal»/«youth» bleiben Kategorie-Vorlagen
ACCOUNTING_CHARTS = ("jugendverein", "verein")

TEMPLATE_KEYS = frozenset(key for accounts in TEMPLATES.values() for key in (a.key for a in accounts))
CATEGORY_KINDS = ("income", "expense", "clearing")
ACCOUNT_KINDS = ("asset", "liability", "equity", "income", "expense", "clearing")
# Erster Vorschlag für Geldkonten ohne Nummer (111 Kasse, 112 Bank …)
MONEY_NUMBER_START = 111
