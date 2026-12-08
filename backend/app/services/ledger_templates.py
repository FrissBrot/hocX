"""Kategorie-Vorlagen des Hauptbuchs (hocX 1.13).

Eine Vorlage ist eine Liste von Konten mit festem ``template_key``. Namen stehen nicht hier, sondern
als Übersetzung ``finances.categories.templates.<key>`` in der Oberfläche (ein eigener Name in
``ledger_account.name`` übersteuert). Nummern folgen dem Schema 3xx Aufwand, 4xx Ertrag, 5xx
Spezial; der volle Kontenrahmen mit Gruppen kommt mit der Buchhaltung (1.14).

«minimal» legt die Datenbank selbst an (``hocx_ledger_ensure_chart``, Migration 0860, feste Kopie)
- jede Organisation mit Finanzen hat sie. Weitere Vorlagen ergänzen nur fehlende Konten.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class TemplateAccount:
    key: str
    kind: str  # income | expense | clearing
    number: str
    sort_index: int
    is_system: bool = False


# Systemkonten: werden vom Hauptbuch selbst gebraucht (Rückfall ohne Kategorie, Bussen, Umbuchung)
# und lassen sich weder löschen noch archivieren.
SYSTEM_KEYS = frozenset({"other_income", "other_expense", "fines", "transfer"})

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
    "youth": (
        TemplateAccount("camp_income", "income", "450", 50),
        TemplateAccount("js_contributions", "income", "460", 60),
        TemplateAccount("sponsoring", "income", "470", 70),
        TemplateAccount("camp_expense", "expense", "350", 150),
        TemplateAccount("food", "expense", "360", 160),
        TemplateAccount("transport", "expense", "370", 170),
        TemplateAccount("rent", "expense", "380", 180),
    ),
}

TEMPLATE_KEYS = frozenset(key for accounts in TEMPLATES.values() for key in (a.key for a in accounts))
CATEGORY_KINDS = ("income", "expense", "clearing")
