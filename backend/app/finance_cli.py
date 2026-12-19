"""Einmal-Job Hauptbuch (hocX 1.13) - keine Oberfläche, nur für Betreiber (RUNBOOK «Finanzen: Hauptbuch»).

    docker compose run --rm --no-deps backend python -m app.finance_cli ledger-backfill [--dry-run]

Bucht alle noch nicht gespiegelten einfachen Buchungen ins Hauptbuch (wie die Übernahme in Migration
0860, idempotent) und prüft je Organisation die Invarianten: jede Buchung gespiegelt, Soll = Haben je
Buchung, Saldo je Geldkonto vorher = nachher. Schreibt je Organisation mit Änderungen einen
Zähler-Eintrag ins Audit-Log (``finance.ledger_backfill``). ``--dry-run`` prüft nur.

Exit-Codes: 0 alles stimmt, 1 Fehler oder Abweichung.
"""

from __future__ import annotations

import argparse
import sys


def run(*, dry_run: bool) -> tuple[int, list[str]]:
    from sqlalchemy import select

    from app.core.db import system_session
    from app.core.tenant_scope import tenant_scope
    from app.models.entities import FinanceAccount
    from app.services import ledger_service
    from app.services.audit_service import AuditService

    lines: list[str] = []
    failures = 0
    with system_session("cli:finance-ledger") as db:
        tenant_ids = sorted(set(db.scalars(select(FinanceAccount.tenant_id))))
        for tenant_id in tenant_ids:
            with tenant_scope(db, tenant_id):
                posted = 0 if dry_run else ledger_service.backfill(db, tenant_id)
                result = ledger_service.verify(db, tenant_id)
                if not dry_run and posted:
                    AuditService().log(
                        db, action="finance.ledger_backfill", actor=None, tenant_id=tenant_id, entity_type="tenant", entity_id=tenant_id,
                        details={"source": "finance_cli", "posted": posted, "transactions": result.transactions, "entries": result.entries},
                    )
                if dry_run:
                    db.rollback()
                else:
                    db.commit()
            state = "ok" if result.ok else "ABWEICHUNG"
            if not result.ok:
                failures += 1
            lines.append(
                f"Mandant {tenant_id}: {state} - Buchungen {result.transactions}, Hauptbuch {result.entries}, neu {posted}, "
                f"fehlend {result.missing_entries}, unausgeglichen {result.unbalanced_entries}, Saldo abweichend {result.mismatched_accounts}, "
                f"Journal-Geld abweichend {result.journal_money_mismatches}, Innentransfer abweichend {result.transfer_mismatches}"
            )
    return failures, lines


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.finance_cli", description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    backfill = sub.add_parser("ledger-backfill", help="einfache Buchungen ins Hauptbuch übernehmen und prüfen (idempotent)")
    backfill.add_argument("--dry-run", action="store_true", help="nur prüfen, nichts schreiben")
    args = parser.parse_args(argv)
    try:
        failures, lines = run(dry_run=args.dry_run)
    except Exception as exc:  # noqa: BLE001 - CLI: Fehler als Meldung und Exit-Code
        print(f"finance_cli {args.command}: FEHLER {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    for line in lines:
        print(line)
    print(f"finance_cli {args.command}: {len(lines)} Organisation(en), {failures} mit Abweichung")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
