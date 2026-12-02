"""Ableitungsregeln der Einrichtung (Plan 2026-11-30 §2): wann ein Schritt aus den Daten erledigt ist.

Eine Abfrage mit skalaren Unterabfragen holt alle Vereinsfakten, eine zweite die Fakten der Konten
(gesammelt per ``GROUP BY user_id`` für die Team-Ansicht). Nur Zahlen und Ja/Nein, keine
Personendaten. Jede Unterabfrage filtert selbst auf den Mandanten (zusätzlich zu RLS).

Fakten, deren Tabelle (noch) nicht existiert, fehlen im Ergebnis und gelten als «offen». Stellen,
die beim Integrieren späterer Pakete angepasst werden (Bericht E0):

- ``INVITE_PURPOSES``: 1.10-account-confirm ergänzt ``login_confirm``.
- ``EVENT_PROVIDERS``: hitobito-Connector (1.11, A1-A9) ergänzt ``hitobito``; zählt dann auch für
  ``members`` (``MEMBER_PROVIDERS``).
- ``_TENANT_FACTS``/``_PERSON_FACTS``: neue Tabellen nur hier eintragen, mit ``tables=`` für die
  Existenzprüfung.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from sqlalchemy import bindparam, text
from sqlalchemy.orm import Session

from app.models import Tenant
from app.services import dpa_service

# Integrationsstellen (siehe Modul-Docstring)
INVITE_PURPOSES: tuple[str, ...] = ("invite", "login_confirm")
EVENT_PROVIDERS: tuple[str, ...] = ("openholidays", "ecamp3", "hitobito")
MEMBER_PROVIDERS: tuple[str, ...] = ("hitobito",)  # Verbindung zählt, sobald der Connector (feat/1.11-hitobito) da ist


@dataclass(frozen=True)
class Fact:
    key: str
    sql: str
    tables: tuple[str, ...]


# Platzhalter :tenant_id und :viewer_id; jede Unterabfrage liefert eine Zahl
_TENANT_FACTS: tuple[Fact, ...] = (
    Fact("brand_customized",
         "SELECT count(*) FROM document_brand b WHERE b.tenant_id = :tenant_id AND b.archived_at IS NULL AND b.current_revision > 1",
         ("document_brand",)),
    Fact("brand_logo_assets",
         "SELECT count(*) FROM document_asset a WHERE a.tenant_id = :tenant_id AND a.category = 'logo'",
         ("document_asset",)),
    # Aktive, nicht ausgetretene Personen ohne das handelnde Konto
    Fact("members",
         "SELECT count(*) FROM app_user u WHERE u.tenant_id = :tenant_id AND u.is_active AND u.id <> :viewer_id "
         "AND (u.left_at IS NULL OR u.left_at >= (now() AT TIME ZONE 'Europe/Zurich')::date)",
         ("app_user",)),
    Fact("member_connections",
         "SELECT count(*) FROM integration_connection c WHERE c.tenant_id = :tenant_id AND c.provider IN :member_providers",
         ("integration_connection",)),
    Fact("custom_roles",
         "SELECT count(*) FROM tenant_role r WHERE r.tenant_id = :tenant_id AND r.system_key IS NULL",
         ("tenant_role",)),
    Fact("other_logins",
         "SELECT count(*) FROM app_user u WHERE u.tenant_id = :tenant_id AND u.login_enabled AND u.is_active AND u.id <> :viewer_id",
         ("app_user",)),
    Fact("invites",
         "SELECT count(*) FROM account_token t WHERE t.tenant_id = :tenant_id AND t.purpose IN :invite_purposes",
         ("account_token",)),
    Fact("cycle_configs", "SELECT count(*) FROM cycle_config c WHERE c.tenant_id = :tenant_id", ("cycle_config",)),
    Fact("templates", "SELECT count(*) FROM template t WHERE t.tenant_id = :tenant_id", ("template",)),
    Fact("events", "SELECT count(*) FROM event e WHERE e.tenant_id = :tenant_id", ("event",)),
    Fact("event_connections",
         "SELECT count(*) FROM integration_connection c WHERE c.tenant_id = :tenant_id AND c.provider IN :event_providers",
         ("integration_connection",)),
    Fact("task_packages", "SELECT count(*) FROM task_package p WHERE p.tenant_id = :tenant_id", ("task_package",)),
    Fact("ablage_files",
         "SELECT count(*) FROM stored_file f WHERE f.tenant_id = :tenant_id AND f.context_type = 'ablage' AND f.deleted_at IS NULL",
         ("stored_file",)),
    Fact("file_tags",
         "SELECT count(*) FROM tenant t, jsonb_object_keys(t.tag_config_json) k WHERE t.id = :tenant_id",
         ("tenant",)),
    Fact("import_jobs", "SELECT count(*) FROM import_job j WHERE j.tenant_id = :tenant_id", ("import_job",)),
    Fact("gallery_images", "SELECT count(*) FROM gallery_image g WHERE g.tenant_id = :tenant_id", ("gallery_image",)),
    Fact("finance_accounts", "SELECT count(*) FROM finance_account a WHERE a.tenant_id = :tenant_id", ("finance_account",)),
    Fact("submission_assignments", "SELECT count(*) FROM submission_assignment s WHERE s.tenant_id = :tenant_id", ("submission_assignment",)),
    Fact("tenant_domains", "SELECT count(*) FROM tenant_domain d WHERE d.tenant_id = :tenant_id", ("tenant_domain",)),
    Fact("claude_settings", "SELECT count(*) FROM claude_access_tenant c WHERE c.tenant_id = :tenant_id", ("claude_access_tenant",)),
)

# Je Konto (GROUP BY user_id); :tenant_id und :user_ids
_PERSON_FACTS: tuple[Fact, ...] = (
    Fact("mfa_factors",
         "SELECT user_id, count(*) FROM user_mfa_factor WHERE user_id IN :user_ids AND locked_at IS NULL GROUP BY user_id",
         ("user_mfa_factor",)),
    Fact("caldav_connections",
         "SELECT user_id, count(*) FROM caldav_connection WHERE tenant_id = :tenant_id AND user_id IN :user_ids GROUP BY user_id",
         ("caldav_connection",)),
    Fact("calendar_feeds",
         "SELECT user_id, count(*) FROM calendar_feed WHERE tenant_id = :tenant_id AND user_id IN :user_ids GROUP BY user_id",
         ("calendar_feed",)),
    Fact("notification_preferences",
         "SELECT user_id, count(*) FROM notification_preference WHERE tenant_id = :tenant_id AND user_id IN :user_ids GROUP BY user_id",
         ("notification_preference",)),
)


def _existing_tables(db: Session, names: set[str]) -> set[str]:
    rows = db.execute(
        text("SELECT name FROM unnest(CAST(:names AS text[])) AS name WHERE to_regclass('public.' || name) IS NOT NULL"),
        {"names": sorted(names)},
    ).scalars()
    return set(rows)


def _expanding(sql: str, params: dict[str, Any]):
    statement = text(sql)
    for name, value in params.items():
        if isinstance(value, tuple):
            statement = statement.bindparams(bindparam(name, expanding=True))
    return statement


def tenant_facts(db: Session, tenant: Tenant, viewer_id: int) -> dict[str, Any]:
    """Alle Vereinsfakten in einer Abfrage. Fehlende Tabellen -> Fakt fehlt (gilt als offen)."""
    existing = _existing_tables(db, {table for fact in _TENANT_FACTS for table in fact.tables})
    available = [fact for fact in _TENANT_FACTS if set(fact.tables) <= existing]
    params: dict[str, Any] = {
        "tenant_id": tenant.id, "viewer_id": viewer_id,
        # Leere Liste wäre in «IN ()» ungültig: ein Wert, der nie vorkommt
        "member_providers": MEMBER_PROVIDERS or ("-",),
        "event_providers": EVENT_PROVIDERS or ("-",),
        "invite_purposes": INVITE_PURPOSES or ("-",),
    }
    facts: dict[str, Any] = {}
    if available:
        # Spaltennamen und Unterabfragen stammen nur aus den festen Konstanten oben
        select_list = ", ".join(f"({fact.sql}) AS {fact.key}" for fact in available)  # sql-ok: feste Teilabfragen aus dem Code
        used = {name: value for name, value in params.items() if f":{name}" in select_list}
        row = db.execute(_expanding(f"SELECT {select_list}", used), used).mappings().one()  # sql-ok: feste Teilabfragen, Werte gebunden
        facts.update({key: int(value or 0) for key, value in row.items()})
    facts["has_logo"] = bool(tenant.profile_image_path)
    facts["default_language"] = tenant.default_language
    facts["region_code"] = tenant.region_code
    current = dpa_service.current_version(db)
    facts["dpa_available"] = current is not None
    facts["dpa_accepted"] = current is not None and dpa_service.has_accepted(db, tenant.id, current.id)
    return facts


def person_facts(db: Session, tenant_id: int, user_ids: list[int]) -> dict[int, dict[str, int]]:
    """Fakten je Konto: zweiter Faktor, Kalender (CalDAV oder Abo), Benachrichtigungen."""
    result: dict[int, dict[str, int]] = {user_id: {} for user_id in user_ids}
    if not user_ids:
        return result
    existing = _existing_tables(db, {table for fact in _PERSON_FACTS for table in fact.tables})
    params = {"tenant_id": tenant_id, "user_ids": tuple(user_ids)}
    for fact in _PERSON_FACTS:
        if not set(fact.tables) <= existing:
            continue
        used = {name: value for name, value in params.items() if f":{name}" in fact.sql}
        for user_id, count in db.execute(_expanding(fact.sql, used), used).all():
            if user_id in result:
                result[user_id][fact.key] = int(count)
    return result


# ── Regeln: Fakten -> (erledigt, Detail) ─────────────────────────────────────────────────────

def _n(facts: dict[str, Any], key: str) -> int:
    return int(facts.get(key) or 0)


def tenant_step_done(key: str, facts: dict[str, Any]) -> tuple[bool, dict[str, Any] | None]:
    """Ist der Vereinsschritt aus den Daten erledigt? Detail: Zahlen für die Anzeige."""
    if key == "profil":
        # Logo und Sprache/Kanton gesetzt
        return bool(facts.get("has_logo") and (facts.get("default_language") or facts.get("region_code"))), None
    if key == "brand":
        return _n(facts, "brand_customized") > 0 or _n(facts, "brand_logo_assets") > 0, None
    if key == "avv":
        return bool(facts.get("dpa_accepted")), None
    if key == "members":
        count = _n(facts, "members")
        return count >= 2 or _n(facts, "member_connections") > 0, {"count": count}
    if key == "roles":
        return _n(facts, "custom_roles") > 0 or _n(facts, "other_logins") > 0, {"count": _n(facts, "custom_roles")}
    if key == "invite":
        return _n(facts, "invites") > 0 or _n(facts, "other_logins") > 0, {"count": _n(facts, "other_logins")}
    if key == "cycle":
        return _n(facts, "cycle_configs") > 0, None
    if key == "template":
        return _n(facts, "templates") > 0, {"count": _n(facts, "templates")}
    if key == "events":
        return _n(facts, "events") > 0 or _n(facts, "event_connections") > 0, {"count": _n(facts, "events")}
    if key == "packages":
        return _n(facts, "task_packages") > 0, {"count": _n(facts, "task_packages")}
    if key == "files":
        return _n(facts, "ablage_files") > 0 or _n(facts, "file_tags") > 0 or _n(facts, "import_jobs") > 0, {"count": _n(facts, "ablage_files")}
    if key == "photos":
        return _n(facts, "gallery_images") > 0, {"count": _n(facts, "gallery_images")}
    if key == "finance":
        return _n(facts, "finance_accounts") > 0, None
    if key == "abgabebox":
        return _n(facts, "submission_assignments") > 0, None
    if key == "domain":
        return _n(facts, "tenant_domains") > 0, None
    if key == "claude":
        return _n(facts, "claude_settings") > 0, None
    return False, None


def person_step_done(key: str, facts: dict[str, int]) -> bool:
    if key == "security":
        return facts.get("mfa_factors", 0) > 0
    if key == "mobile":
        return facts.get("caldav_connections", 0) > 0 or facts.get("calendar_feeds", 0) > 0
    if key == "notify":
        return facts.get("notification_preferences", 0) > 0
    return False  # nur von Hand (mprofile, work, kasse)
