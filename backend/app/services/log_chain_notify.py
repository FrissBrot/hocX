"""Meldungen der Hash-Kette an alle Plattform-Owner (1.14, TM-06, services/log_chain_service.py).

- ``anchor`` (täglich): Kopf-Hash jeder Kette als Anker ausserhalb des Servers. Wer die Datenbank
  übernimmt und die Kette neu berechnet, ändert diese Hashes - der Abgleich mit einer älteren Mail
  (RUNBOOK «Hash-Kette», ``admin_cli log-chain``) zeigt das.
- ``broken`` (sofort): Prüfung oder Abgleich mit einem Backup-Anker hat eine Abweichung gefunden.

Kanäle wie der Admin-Alarm (``auth_security/admin_action_alert.py``): Mail an jede aktive
Owner-Adresse und ntfy, unabhängig voneinander; Versand synchron im Job, Fehler ins Fehlerprotokoll.
Inhalt nur Tabellennamen, Siegelnummern und Hashes.
"""
from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.orm import Session

from app.core.error_log import record_system_error

_logger = logging.getLogger(__name__)

LANGUAGE = "de"
PATH = "/admin/system"
KINDS = ("anchor", "broken")
_PRIORITY = {"anchor": 2, "broken": 5}
_TAGS = {"anchor": ["link"], "broken": ["rotating_light", "shield"]}


def _facts(heads: dict[str, dict[str, Any]], problems: list[dict[str, Any]] | None) -> list[str]:
    from app.documents.strings import text

    facts: list[str] = []
    for table, head in heads.items():
        if head.get("hash"):
            facts.append(text(LANGUAGE, "email.logChain.fact.head", table=table, seq=int(head.get("seq") or 0), hash=head["hash"]))
        else:
            facts.append(text(LANGUAGE, "email.logChain.fact.empty", table=table))
    for problem in (problems or [])[:10]:
        code = str(problem.get("problem") or "")
        reason = text(LANGUAGE, f"email.logChain.problem.{code}") if code in PROBLEM_CODES else code[:40]
        facts.append(text(LANGUAGE, "email.logChain.fact.problem", table=str(problem.get("table") or "-"),
                          seq=str(problem.get("seq") if problem.get("seq") is not None else "-"), reason=reason))
    return facts


PROBLEM_CODES = frozenset({
    "missing_seal", "chain_link", "seal_hash", "row_count", "digest", "person_fields", "restore_rows", "orphan_rows",
    "orphan_tombstones", "anchor_mismatch", "anchor_missing",
})


def notify(db: Session, kind: str, *, heads: dict[str, dict[str, Any]], problems: list[dict[str, Any]] | None = None,
           source: str | None = None, at: datetime | None = None) -> bool:
    """Meldung vorbereiten und sofort senden. True, wenn mindestens ein Kanal eingerichtet war."""
    if kind not in KINDS:
        raise ValueError(f"Unbekannte Meldung der Hash-Kette: {kind}")
    from app.auth_security import admin_action_alert
    from app.documents.strings import text
    from app.notifications import email_transport
    from app.notifications.render import render_log_chain
    from app.services import ntfy_client
    from app.services.system_alert_service import _instance_label, format_local

    at = at or datetime.now(UTC)
    try:
        channels = admin_action_alert.snapshot(db)
        url = f"{channels.admin_url}{PATH}" if channels.admin_url else None
        facts = _facts(heads, problems)
        notice = admin_action_alert.Notice(action=f"log_chain_{kind}", channels=channels)
        if channels.email is not None:
            for owner in admin_action_alert.recipients(db, actor_admin_id=None):
                address = (owner.email or "").strip()
                if not address:
                    continue
                rendered = render_log_chain(lang=LANGUAGE, kind=kind, at=at, facts=facts, url=url,
                                            recipient_name=admin_action_alert._plain(owner.display_name or address))
                notice.emails.append(email_transport.OutgoingEmail(to=address, subject=rendered.subject, text=rendered.text, html=rendered.html))
            notice.email_config = channels.email
        if channels.ntfy:
            notice.ntfy = ntfy_client.NtfyMessage(
                title=f"[{_instance_label()}] {text(LANGUAGE, f'email.logChain.{kind}.title')}",
                message="\n".join([text(LANGUAGE, f"email.logChain.{kind}.intro", at=format_local(at)), *facts]),
                priority=_PRIORITY[kind],
                tags=list(_TAGS[kind]),
                click=url,
            )
    except Exception as exc:  # noqa: BLE001 - Zustand steht in log_chain_state; Meldung bestmöglich
        db.rollback()
        _logger.exception("Meldung der Hash-Kette (%s) konnte nicht vorbereitet werden", kind)
        record_system_error(db, exc=exc)
        return False
    if not notice.emails and notice.ntfy is None:
        if kind == "broken":
            record_system_error(db, exc=admin_action_alert.AdminAlarmDeliveryError(
                f"Hash-Kette: Abweichung ({source or 'verify'}), aber weder Mail noch ntfy eingerichtet"))
        return False
    admin_action_alert.deliver(notice)
    return True
