"""Kategorie-Vorlagen des Hauptbuchs (hocX 1.13).

Eine Vorlage ist eine Liste von Konten mit festem ``template_key``. Namen stehen nicht hier, sondern
als Übersetzung ``finances.categories.templates.<key>`` in der Oberfläche (ein eigener Name in
``ledger_account.name`` übersteuert). Nummern folgen dem Schema 3xx Aufwand, 4xx Ertrag, 5xx
Spezial. Der volle Kontenrahmen mit Gruppen (Buchhaltung, 1.18 F1): Vorlagen «jugendverein» (nach dem
Kontenrahmen 100–500 einer Jugendorganisation) und «verein» (verkürzt, KMU-ähnlich). Sie legen die
Hauptgruppen 100 Aktiven, 200 Passiven, 300 Aufwand, 400 Ertrag an, die Bilanzkonten (Debitoren,
Kreditoren, Eigenkapital …) und 500 Eröffnung; bestehende Konten ohne Gruppe ordnet der Dienst beim
Einschalten der passenden Hauptgruppe zu (``accounting_service.enable``). Nummern werden nie
umnummeriert: ist eine Nummer schon vergeben, bekommt das neue Konto keine.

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
    # Kontenrahmen Jugendorganisation 100–500 (Buchhaltung, 1.18). Geldkonten (111 Kasse, 112/113 Bank)
    # sind die bestehenden Kassenbuch-Konten und bekommen ihre Nummer beim Einschalten.
    "jugendverein": (
        *_GROUPS,
        TemplateAccount("receivables", "asset", "114", 1140, True, "group_assets"),
        TemplateAccount("stock", "asset", "115", 1150, group="group_assets"),
        TemplateAccount("prepaid_expenses", "asset", "116", 1160, group="group_assets"),
        TemplateAccount("investments", "asset", "121", 1210, group="group_assets"),
        TemplateAccount("payables", "liability", "211", 2110, True, "group_liabilities"),
        TemplateAccount("provisions", "liability", "212", 2120, group="group_liabilities"),
        TemplateAccount("accrued_liabilities", "liability", "213", 2130, group="group_liabilities"),
        TemplateAccount("equity", "equity", "221", 2210, True, "group_liabilities"),
        *(TemplateAccount(a.key, a.kind, a.number, a.sort_index, group=GROUP_FOR_KIND[a.kind]) for a in _YOUTH),
        TemplateAccount("opening", "clearing", "500", 5000, True),
    ),
    # Verein allgemein (verkürzt, KMU-ähnlich)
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

# Vorlagen des Kontenrahmens (Buchhaltung einschalten); «minimal»/«youth» bleiben Kategorie-Vorlagen
ACCOUNTING_CHARTS = ("jugendverein", "verein")

TEMPLATE_KEYS = frozenset(key for accounts in TEMPLATES.values() for key in (a.key for a in accounts))
CATEGORY_KINDS = ("income", "expense", "clearing")
ACCOUNT_KINDS = ("asset", "liability", "equity", "income", "expense", "clearing")
# Erster Vorschlag für Geldkonten ohne Nummer (111 Kasse, 112 Bank …)
MONEY_NUMBER_START = 111
