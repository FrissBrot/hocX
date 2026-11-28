"""CSV-Exporte des Plattform-Admins: Mandantenliste und Jahresabschluss der Plattform-Kasse.

Beide Dateien enthalten bewusst KEINE Personendaten (keine Konten, E-Mail-Adressen oder freien
Notizen), nur Organisations- und Betriebszahlen, die dieselben Admins schon in den Listen sehen.
Darum dürfen sie unverschlüsselt als CSV den Server verlassen (SECURITY-RULES 4.4 gilt für Exporte
mit Personendaten). Wer hier eine Spalte mit Personenbezug ergänzt, muss den Export auf
export_crypto umstellen.

Format: UTF-8 mit BOM und Semikolon (öffnet in Excel mit Schweizer Einstellungen direkt), Beträge in
Franken mit Punkt, Datumswerte ISO. Zellen, die ein Tabellenprogramm als Formel lesen würde, bekommen
ein führendes «'» (CSV-Injection, OWASP) - Mandantennamen stammen von aussen.
"""

from __future__ import annotations

import csv
import io
import re
from typing import Any

from app.schemas.admin import AdminTenantRead
from app.schemas.cashflow import CashflowOverview

_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")
_PLAIN_NUMBER = re.compile(r"[+-]?\d+(?:\.\d+)?")

TENANT_HEADER = [
    "id", "name", "plan_code", "plan_name", "billing_cycle", "discount_percent", "participants", "users", "user_limit",
    "storage_used_bytes", "storage_quota_bytes", "created_at", "billing_start_date", "contract_ends_on", "identity_verified_at",
    "read_only_features",
]
CASHFLOW_HEADER = ["month", "income_chf", "fixed_expenses_chf", "percent_expenses_chf", "result_chf", "open_chf", "forecast"]


def csv_cell(value: Any) -> Any:
    """Formel-Injection entschärfen; echte Zahlen (auch negative) bleiben Zahlen."""
    if value is None:
        return ""
    if isinstance(value, str) and value.startswith(_FORMULA_PREFIXES) and not _PLAIN_NUMBER.fullmatch(value):
        return "'" + value
    return value


def render_csv(header: list[str], rows: list[list[Any]]) -> bytes:
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer, delimiter=";", quoting=csv.QUOTE_MINIMAL, lineterminator="\r\n")
    writer.writerow(header)
    for row in rows:
        writer.writerow([csv_cell(value) for value in row])
    return ("﻿" + buffer.getvalue()).encode("utf-8")


def francs(rappen: int) -> str:
    """Rappen -> Franken mit zwei Stellen, ohne Gleitkomma."""
    sign = "-" if rappen < 0 else ""
    whole, cents = divmod(abs(int(rappen)), 100)
    return f"{sign}{whole}.{cents:02d}"


def tenant_rows(items: list[AdminTenantRead]) -> list[list[Any]]:
    return [
        [
            str(item.id), item.name, item.plan_code, item.plan_name, item.billing_cycle, item.discount_percent,
            item.participant_count, item.user_count, item.effective_user_limit, item.storage_used_bytes, item.storage_quota_bytes,
            item.created_at.date().isoformat(),
            item.billing_start_date.isoformat() if item.billing_start_date else None,
            item.contract_ends_on.isoformat() if item.contract_ends_on else None,
            item.identity_verified_at.date().isoformat() if item.identity_verified_at else None,
            ",".join(item.read_only_features),
        ]
        for item in items
    ]


def cashflow_rows(overview: CashflowOverview) -> list[list[Any]]:
    """Eine Zeile je Monat des Jahres plus eine Summenzeile über die erreichten Monate. Geplante Kosten sind nicht
    eingerechnet (wie die Standardansicht); künftige Monate sind als Prognose markiert."""
    rows: list[list[Any]] = []
    for month in overview.months:
        result = month.income_rp - month.fixed_rp - month.percent_rp
        rows.append([
            month.month, francs(month.income_rp), francs(month.fixed_rp), francs(month.percent_rp), francs(result),
            francs(month.open_rp), "yes" if month.is_future else "no",
        ])
    # Summe nur über die bereits erreichten Monate: Prognosen sind keine Einnahmen.
    past = [month for month in overview.months if not month.is_future]
    income, fixed, percent = (sum(getattr(month, field) for month in past) for field in ("income_rp", "fixed_rp", "percent_rp"))
    rows.append([
        f"{overview.year} total", francs(income), francs(fixed), francs(percent), francs(income - fixed - percent),
        francs(sum(month.open_rp for month in past)), "no",
    ])
    return rows
