"""Alarmregeln aus ``auth_event`` (SEC-AUTH-012, Audit Abschnitt 10.3).

Wird vom Systemmonitor (``system_alert_service.derive_problems``) bei jedem Durchlauf ausgewertet.
Jede Regel liefert Probleme mit stabilem Schlüssel ``auth:<regel>[:<pseudonym>]``; Entprellung,
Karenzzeit, Erinnerung und «behoben» übernimmt der bestehende Alarmdienst (ntfy). So meldet z. B.
dasselbe Netz beim Spraying nur einmal, solange es auffällig bleibt (Dedupe je Netz-Hash).

| Regel | Bedingung (Settings) | Severity |
|---|---|---|
| stuffing | Fehlversuche 15 min ≥ max(auth_alert_stuffing_min, Faktor × gewohnte Rate) aus ≥ auth_alert_stuffing_networks Netzen | critical |
| spraying | ≥ auth_alert_spraying_accounts verschiedene Konten aus einem Netz in 15 min | warning |
| account_attack | ≥ auth_alert_account_failures Fehlversuche auf ein Konto aus ≥ auth_alert_account_networks Netzen in 15 min | warning (Konto mit Adminrechten: critical) |
| admin_mfa | ≥ auth_alert_admin_mfa_failures MFA-Fehler eines Plattform-Admins in 15 min | critical |
| admin_new_device | Plattform-Admin-Anmeldung von einem unbekannten Gerät (1 h) | warning |
| blocks | > auth_alert_blocks_per_hour automatische IP-Sperren in 1 h | warning |
| network | ≥ auth_wide_failures_alert_hour Fehlversuche aus einem Netz (/24 bzw. IPv6 /48) in 1 h (L3) | warning |
| cross_tenant | Fehlversuche aus einem Netz gegen ≥ auth_alert_cross_tenant Mandanten in 1 h | warning |
| tenant | ≥ auth_tenant_accounts_alert verschiedene Konten eines Mandanten mit Fehlversuchen in 15 min (L8) | warning |
| limiter | ≥ 1 ``ratelimit.backend_error`` in 5 min | critical |
| stepup_failures | ≥ auth_alert_stepup_failures fehlgeschlagene Step-up-Bestätigungen eines Kontos in 15 min (1.9.1, D-05) | warning |
| authz_probe | Konto erreicht auth_alert_authz_denials abgelehnte Zugriffe (403/404) in 10 min - ``access.denied_burst`` (1.9.1, D-01) | warning |
| enumeration | Konto fragt auth_alert_enum_distinct *verschiedene* Objekte erfolglos an (403/404) in 10 min - ``access.enumeration`` (1.17, D-01): systematisches Durchprobieren von IDs | warning |
| rls_violation | ≥ 1 Datenbankfehler 42501 (RLS-/Rechteverletzung) in 15 min - ``access.rls_violation`` (1.9.1, D-01) | critical |
| privileged_new_country | Anmeldung eines Kontos mit Verwaltungsrechten von neuem Gerät **und** aus neuem Land (1 h, 1.9.1) | warning |
| session_location | Bestehende Sitzung plötzlich aus anderem Land/Netz genutzt - ``session.location_changed`` (1 h, 1.12.1) | warning |

Nachrichten enthalten nur Zahlen und gekürzte Pseudonyme, keine Adressen.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.config import settings

_FAILURE = "outcome = 'failure' AND event_type IN ('login.password', 'login.mfa.totp', 'login.mfa.passkey')"
# Gründe der Risk Engine am Ereignis login.success (risk.assess): Konto mit Verwaltungsrechten,
# Gerät unbekannt und Land in 90 Tagen nie bei einer erfolgreichen Anmeldung gesehen
_PRIVILEGED_NEW_COUNTRY = (
    "event_type = 'login.success' AND outcome = 'success' AND subject_hash IS NOT NULL "
    "AND risk_reasons @> ARRAY['privileged_account', 'new_device', 'new_country']::text[]"
)


# Zeitfenster je Regel in Minuten - einzige Quelle für die Abfragen unten und für den Hinweis
# «erledigt sich von selbst» in der Warnungsansicht (1.5.1): eine Warnung verschwindet, wenn im
# Fenster kein auslösendes Ereignis mehr liegt, also spätestens last_at + Fenster.
RULE_WINDOW_MINUTES: dict[str, int] = {
    "stuffing": 15,
    "spraying": 15,
    "account_attack": 15,
    "admin_mfa": 15,
    "admin_new_device": 60,
    "blocks": 60,
    "network": 60,
    "cross_tenant": 60,
    "tenant": 15,
    "limiter": 5,
    "stepup_failures": 15,
    "authz_probe": 15,
    "enumeration": 15,
    "rls_violation": 15,
    "privileged_new_country": 60,
    "session_location": 60,
}


def _window(rule: str) -> str:
    """Feste SQL-Bedingung für das Fenster einer Regel (nur Zahlen aus RULE_WINDOW_MINUTES)."""
    return f"ts > now() - interval '{int(RULE_WINDOW_MINUTES[rule])} minutes'"


@dataclass(frozen=True)
class Threat:
    rule: str
    subject: str | None
    severity: str
    title: str
    message: str
    # Letztes auslösendes Ereignis (für «erledigt sich um …» und das Wiederöffnen quittierter Warnungen)
    last_at: datetime | None = None

    @property
    def key(self) -> str:
        return f"auth:{self.rule}" + (f":{self.subject}" if self.subject else "")

    @property
    def window_minutes(self) -> int:
        return RULE_WINDOW_MINUTES[self.rule]


def _baseline(db: Session) -> float:
    from app.auth_security.guard import update_baseline

    return update_baseline(db) or 0.0


# ── Messwerte (1.6, Seite «Alarmregeln») ────────────────────────────────────────────────────
# Je Regel: Bedingung, Gruppierung (None = ein Wert) und Messgrösse - dieselben wie in detect().
# Der Messwert ist das Maximum über alle Gruppen im Fenster, auch unter der Schwelle.
_RULE_SQL: dict[str, tuple[str, str | None, str]] = {
    "stuffing": (_FAILURE, None, "count(*)"),
    "spraying": ("event_type = 'login.password' AND outcome = 'failure' AND src_net_hash IS NOT NULL", "src_net_hash", "count(DISTINCT subject_hash)"),
    "account_attack": (f"{_FAILURE} AND subject_hash IS NOT NULL", "subject_hash", "count(*)"),
    "admin_mfa": ("event_type IN ('admin.login.mfa', 'admin.stepup') AND outcome = 'failure' AND platform_admin_id IS NOT NULL", "platform_admin_id", "count(*)"),
    "admin_new_device": ("event_type = 'admin.login.success' AND (details->>'new_device')::boolean AND platform_admin_id IS NOT NULL", None, "count(*)"),
    "blocks": ("event_type = 'block.set'", None, "count(*)"),
    "network": (f"{_FAILURE} AND src_net_hash IS NOT NULL", "src_net_hash", "count(*)"),
    "cross_tenant": (f"{_FAILURE} AND src_net_hash IS NOT NULL AND tenant_id IS NOT NULL", "src_net_hash", "count(DISTINCT tenant_id)"),
    "tenant": ("event_type = 'login.password' AND outcome = 'failure' AND tenant_id IS NOT NULL", "tenant_id", "count(DISTINCT subject_hash)"),
    "limiter": ("event_type = 'ratelimit.backend_error'", None, "count(*)"),
    "stepup_failures": ("event_type = 'stepup.failure' AND outcome = 'failure' AND subject_hash IS NOT NULL", "subject_hash", "count(*)"),
    "authz_probe": ("event_type = 'access.denied_burst' AND subject_hash IS NOT NULL", "subject_hash", "count(*)"),
    "enumeration": ("event_type = 'access.enumeration' AND subject_hash IS NOT NULL", "subject_hash", "count(*)"),
    "rls_violation": ("event_type = 'access.rls_violation'", None, "count(*)"),
    "privileged_new_country": (_PRIVILEGED_NEW_COUNTRY, "subject_hash", "count(*)"),
    "session_location": ("event_type = 'session.location_changed' AND subject_hash IS NOT NULL", "subject_hash", "count(*)"),
}
# Einstellungen je Regel (nur Anzeige, Seite «Alarmregeln»; geändert in der Server-Konfiguration)
RULE_SETTINGS: dict[str, tuple[str, ...]] = {
    "stuffing": ("auth_alert_stuffing_min", "auth_global_attack_factor", "auth_alert_stuffing_networks"),
    "spraying": ("auth_alert_spraying_accounts",),
    "account_attack": ("auth_alert_account_failures", "auth_alert_account_networks"),
    "admin_mfa": ("auth_alert_admin_mfa_failures",),
    "admin_new_device": (),
    "blocks": ("auth_alert_blocks_per_hour",),
    "network": ("auth_wide_failures_alert_hour",),
    "cross_tenant": ("auth_alert_cross_tenant",),
    "tenant": ("auth_tenant_accounts_alert",),
    "limiter": (),
    "stepup_failures": ("auth_alert_stepup_failures",),
    "authz_probe": ("auth_alert_authz_denials",),
    "enumeration": ("auth_alert_enum_distinct",),
    "rls_violation": (),
    "privileged_new_country": (),
    "session_location": ("auth_session_location_check", "auth_session_location_compare"),
}
RULE_SEVERITY = {"stuffing": "critical", "admin_mfa": "critical", "limiter": "critical", "rls_violation": "critical"}
# Kurve: Abschnittsbreite = Fenster der Regel, mindestens 15 min (Limiter: 5 min wären 288 Balken)
SERIES_MIN_BUCKET_MINUTES = 15


@dataclass(frozen=True)
class Measurement:
    rule: str
    value: float
    threshold: float
    # ">=" (ab Schwelle) bzw. ">" (über der Schwelle, nur «blocks»)
    comparator: str = ">="


def threshold_for(db: Session, rule: str) -> tuple[float, str]:
    if rule == "stuffing":
        return max(settings.auth_alert_stuffing_min, settings.auth_global_attack_factor * _baseline(db)), ">="
    return {
        "spraying": (settings.auth_alert_spraying_accounts, ">="),
        "account_attack": (settings.auth_alert_account_failures, ">="),
        "admin_mfa": (settings.auth_alert_admin_mfa_failures, ">="),
        "admin_new_device": (1, ">="),
        "blocks": (settings.auth_alert_blocks_per_hour, ">"),
        "network": (settings.auth_wide_failures_alert_hour, ">="),
        "cross_tenant": (settings.auth_alert_cross_tenant, ">="),
        "tenant": (settings.auth_tenant_accounts_alert, ">="),
        "limiter": (1, ">="),
        "stepup_failures": (settings.auth_alert_stepup_failures, ">="),
        # Ein Ereignis access.denied_burst = Schwelle im Zählfenster erreicht
        "authz_probe": (1, ">="),
        # Ein Ereignis access.enumeration = Schwelle verschiedener Ziele im Zählfenster erreicht
        "enumeration": (1, ">="),
        "rls_violation": (1, ">="),
        "privileged_new_country": (1, ">="),
        "session_location": (1, ">="),
    }[rule]


def _measure(db: Session, rule: str) -> float:
    condition, group, value = _RULE_SQL[rule]
    if group is None:
        sql = f"SELECT {value} FROM auth_event WHERE {condition} AND {_window(rule)}"  # sql-ok: feste Fragmente aus _RULE_SQL
    else:
        sql = f"SELECT coalesce(max(v), 0) FROM (SELECT {value} AS v FROM auth_event WHERE {condition} AND {_window(rule)} GROUP BY {group}) s"  # sql-ok: feste Fragmente
    return float(db.execute(text(sql)).scalar() or 0)


def measurements(db: Session) -> dict[str, Measurement]:
    """Aktueller Messwert jeder Regel (Maximum im Fenster) mit Schwelle - auch unter der Schwelle."""
    result = {}
    for rule in RULE_WINDOW_MINUTES:
        threshold, comparator = threshold_for(db, rule)
        result[rule] = Measurement(rule=rule, value=_measure(db, rule), threshold=float(threshold), comparator=comparator)
    return result


def series(db: Session, rule: str, *, hours: int = 24) -> dict:
    """Messwert je Abschnitt über ``hours`` (Abschnitt = Fenster der Regel, mind. 15 min). Feste
    Abschnitte statt gleitendem Fenster: eine Näherung der Regel, für den Verlauf ausreichend."""
    condition, group, value = _RULE_SQL[rule]
    bucket = max(SERIES_MIN_BUCKET_MINUTES, RULE_WINDOW_MINUTES[rule])
    params = {"hours": hours, "bucket": bucket * 60}
    bucket_sql = "to_timestamp(floor(extract(epoch FROM ts) / :bucket) * :bucket)"
    if group is None:
        sql = (
            f"SELECT {bucket_sql} AS b, {value} AS v FROM auth_event WHERE {condition} "  # sql-ok: feste Fragmente aus _RULE_SQL
            "AND ts > now() - make_interval(hours => :hours) GROUP BY 1"
        )
    else:
        sql = (
            f"SELECT b, max(v) AS v FROM (SELECT {bucket_sql} AS b, {value} AS v FROM auth_event WHERE {condition} "  # sql-ok: feste Fragmente
            f"AND ts > now() - make_interval(hours => :hours) GROUP BY 1, {group}) s GROUP BY b"  # sql-ok: feste Gruppierung
        )
    values = {row.b: float(row.v or 0) for row in db.execute(text(sql), params)}
    threshold, comparator = threshold_for(db, rule)
    return {"rule": rule, "bucket_minutes": bucket, "hours": hours, "threshold": float(threshold), "comparator": comparator, "values": values}


def detect(db: Session, measured: dict[str, Measurement] | None = None) -> list[Threat]:
    """Ausgelöste Regeln. Mit ``measured`` (1.6) zusätzlich die Messwerte aller Regeln, auch unter
    der Schwelle (``measurements``), in dasselbe Wörterbuch."""
    if measured is not None:
        measured.update(measurements(db))
    threats: list[Threat] = []

    total, networks, last = db.execute(text(f"SELECT count(*), count(DISTINCT src_net_hash), max(ts) FROM auth_event WHERE {_FAILURE} AND {_window('stuffing')}")).one()  # sql-ok: feste Bedingungen
    threshold = max(settings.auth_alert_stuffing_min, settings.auth_global_attack_factor * _baseline(db))
    if total >= threshold and networks >= settings.auth_alert_stuffing_networks:
        threats.append(Threat("stuffing", None, "critical", "Credential Stuffing: viele Fehlversuche aus vielen Netzen",
                              f"{total} fehlgeschlagene Anmeldungen aus {networks} Netzen in 15 Minuten (Schwelle {int(threshold)}). Angriffsmodus aktiv: unbekannte Geräte werden zusätzlich geprüft.", last))

    for net, accounts, last in db.execute(text(  # sql-ok: nur feste Bedingungen aus Modulkonstanten, Werte gebunden
        f"SELECT src_net_hash, count(DISTINCT subject_hash), max(ts) FROM auth_event WHERE event_type = 'login.password' AND outcome = 'failure' AND {_window('spraying')} "  # sql-ok: feste Bedingungen
        "AND src_net_hash IS NOT NULL GROUP BY src_net_hash HAVING count(DISTINCT subject_hash) >= :n ORDER BY 2 DESC LIMIT 5"
    ), {"n": settings.auth_alert_spraying_accounts}):
        threats.append(Threat("spraying", net[:12], "warning", "Password Spraying aus einem Netz",
                              f"{accounts} verschiedene Konten aus Netz {net[:12]} in 15 Minuten.", last))

    for subject, failures, nets, admin, last in db.execute(text(  # sql-ok: nur feste Bedingungen aus Modulkonstanten, Werte gebunden
        f"SELECT subject_hash, count(*), count(DISTINCT src_net_hash), bool_or(actor_kind = 'admin'), max(ts) FROM auth_event WHERE {_FAILURE} AND {_window('account_attack')} "  # sql-ok: feste Bedingungen
        "AND subject_hash IS NOT NULL GROUP BY subject_hash HAVING count(*) >= :n AND count(DISTINCT src_net_hash) >= :nets ORDER BY 2 DESC LIMIT 5"
    ), {"n": settings.auth_alert_account_failures, "nets": settings.auth_alert_account_networks}):
        threats.append(Threat("account_attack", subject[:12], "critical" if admin else "warning", "Konto unter Beschuss",
                              f"{failures} Fehlversuche aus {nets} Netzen auf Konto {subject[:12]} in 15 Minuten.", last))

    for admin_id, failures, last in db.execute(text(  # sql-ok: nur feste Bedingungen aus Modulkonstanten, Werte gebunden
        "SELECT platform_admin_id, count(*), max(ts) FROM auth_event WHERE event_type IN ('admin.login.mfa', 'admin.stepup') AND outcome = 'failure' "
        f"AND {_window('admin_mfa')} AND platform_admin_id IS NOT NULL GROUP BY platform_admin_id HAVING count(*) >= :n"  # sql-ok: feste Bedingungen
    ), {"n": settings.auth_alert_admin_mfa_failures}):
        threats.append(Threat("admin_mfa", str(admin_id), "critical", "Fehlgeschlagene Admin-MFA",
                              f"{failures} falsche Codes für Plattform-Admin #{admin_id} in 15 Minuten.", last))

    for admin_id, last in db.execute(text(  # sql-ok: nur feste Bedingungen aus Modulkonstanten, Werte gebunden
        "SELECT platform_admin_id, max(ts) FROM auth_event WHERE event_type = 'admin.login.success' AND (details->>'new_device')::boolean "
        f"AND {_window('admin_new_device')} AND platform_admin_id IS NOT NULL GROUP BY platform_admin_id"  # sql-ok: feste Bedingungen
    )):
        threats.append(Threat("admin_new_device", str(admin_id), "warning", "Plattform-Anmeldung von neuem Gerät",
                              f"Plattform-Admin #{admin_id} hat sich in der letzten Stunde von einem unbekannten Gerät angemeldet.", last))

    blocks, last = db.execute(text(f"SELECT count(*), max(ts) FROM auth_event WHERE event_type = 'block.set' AND {_window('blocks')}")).one()  # sql-ok: feste Bedingungen
    if (blocks or 0) > settings.auth_alert_blocks_per_hour:
        threats.append(Threat("blocks", None, "warning", "Viele IP-Sperren", f"{blocks} Quellen in der letzten Stunde gesperrt.", last))

    for net, failures, last in db.execute(text(  # sql-ok: nur feste Bedingungen aus Modulkonstanten, Werte gebunden
        f"SELECT src_net_hash, count(*), max(ts) FROM auth_event WHERE {_FAILURE} AND {_window('network')} AND src_net_hash IS NOT NULL "  # sql-ok: feste Bedingungen
        "GROUP BY src_net_hash HAVING count(*) >= :n ORDER BY 2 DESC LIMIT 5"
    ), {"n": settings.auth_wide_failures_alert_hour}):
        threats.append(Threat("network", net[:12], "warning", "Viele Fehlversuche aus einem Netz", f"{failures} Fehlversuche aus Netz {net[:12]} in der letzten Stunde.", last))

    for net, tenants, last in db.execute(text(  # sql-ok: nur feste Bedingungen aus Modulkonstanten, Werte gebunden
        f"SELECT src_net_hash, count(DISTINCT tenant_id), max(ts) FROM auth_event WHERE {_FAILURE} AND {_window('cross_tenant')} AND src_net_hash IS NOT NULL AND tenant_id IS NOT NULL "  # sql-ok: feste Bedingungen
        "GROUP BY src_net_hash HAVING count(DISTINCT tenant_id) >= :n ORDER BY 2 DESC LIMIT 5"
    ), {"n": settings.auth_alert_cross_tenant}):
        threats.append(Threat("cross_tenant", net[:12], "warning", "Angriffsmuster über mehrere Mandanten",
                              f"Fehlversuche aus Netz {net[:12]} gegen {tenants} Mandanten in der letzten Stunde.", last))

    for tenant_id, accounts, last in db.execute(text(  # sql-ok: nur feste Bedingungen aus Modulkonstanten, Werte gebunden
        f"SELECT tenant_id, count(DISTINCT subject_hash), max(ts) FROM auth_event WHERE event_type = 'login.password' AND outcome = 'failure' AND {_window('tenant')} "  # sql-ok: feste Bedingungen
        "AND tenant_id IS NOT NULL GROUP BY tenant_id HAVING count(DISTINCT subject_hash) >= :n ORDER BY 2 DESC LIMIT 5"
    ), {"n": settings.auth_tenant_accounts_alert}):
        threats.append(Threat("tenant", str(tenant_id), "warning", "Viele Konten eines Mandanten mit Fehlversuchen",
                              f"{accounts} Konten von Mandant #{tenant_id} mit Fehlversuchen in 15 Minuten.", last))

    limiter_errors, last = db.execute(text(f"SELECT count(*), max(ts) FROM auth_event WHERE event_type = 'ratelimit.backend_error' AND {_window('limiter')}")).one()  # sql-ok: feste Bedingungen
    if limiter_errors:
        threats.append(Threat("limiter", None, "critical", "Anmeldeschutz (Redis) gestört",
                              f"{limiter_errors} Ausfälle des Rate-Limiters in 5 Minuten - Anmeldungen unbekannter Geräte werden abgewiesen. Redis prüfen.", last))
    threats += _after_login(db)
    return threats


def _after_login(db: Session) -> list[Threat]:
    """Regeln nach der Anmeldung (1.9.1, Security-Audit D-01/D-05). Konten nur als gekürztes
    Subjekt-Pseudonym (wie account_attack, Vorfälle bündeln je Konto)."""
    threats: list[Threat] = []
    for subject, failures, last in db.execute(text(  # sql-ok: nur feste Bedingungen aus Modulkonstanten, Werte gebunden
        f"SELECT subject_hash, count(*), max(ts) FROM auth_event WHERE {_RULE_SQL['stepup_failures'][0]} AND {_window('stepup_failures')} "  # sql-ok: feste Bedingungen
        "GROUP BY subject_hash HAVING count(*) >= :n ORDER BY 2 DESC LIMIT 5"
    ), {"n": settings.auth_alert_stepup_failures}):
        threats.append(Threat("stepup_failures", subject[:12], "warning", "Wiederholt falsche Bestätigung (Step-up)",
                              f"{failures} fehlgeschlagene Bestätigungen für kritische Aktionen auf Konto {subject[:12]} in 15 Minuten - möglicherweise übernommene Sitzung.", last))

    for subject, bursts, last in db.execute(text(  # sql-ok: nur feste Bedingungen aus Modulkonstanten
        f"SELECT subject_hash, count(*), max(ts) FROM auth_event WHERE {_RULE_SQL['authz_probe'][0]} AND {_window('authz_probe')} "  # sql-ok: feste Bedingungen
        "GROUP BY subject_hash ORDER BY 3 DESC LIMIT 5"
    )):
        threats.append(Threat("authz_probe", subject[:12], "warning", "Konto probiert fremde Daten oder Funktionen",
                              f"Konto {subject[:12]}: mindestens {settings.auth_alert_authz_denials} abgelehnte Zugriffe (403/404) in 10 Minuten"
                              + (f", {bursts}-mal" if bursts > 1 else "") + " - Sondierung nach IDs oder Rechten?", last))

    for subject, bursts, last in db.execute(text(  # sql-ok: nur feste Bedingungen aus Modulkonstanten
        f"SELECT subject_hash, count(*), max(ts) FROM auth_event WHERE {_RULE_SQL['enumeration'][0]} AND {_window('enumeration')} "  # sql-ok: feste Bedingungen
        "GROUP BY subject_hash ORDER BY 3 DESC LIMIT 5"
    )):
        threats.append(Threat("enumeration", subject[:12], "warning", "Konto probiert systematisch IDs durch",
                              f"Konto {subject[:12]}: mindestens {settings.auth_alert_enum_distinct} verschiedene Objekte erfolglos angefragt (403/404) in 10 Minuten"
                              + (f", {bursts}-mal" if bursts > 1 else "") + " - systematisches Durchprobieren von IDs (Enumeration)?", last))

    violations, last = db.execute(text(f"SELECT count(*), max(ts) FROM auth_event WHERE {_RULE_SQL['rls_violation'][0]} AND {_window('rls_violation')}")).one()  # sql-ok: feste Bedingungen
    if violations:
        threats.append(Threat("rls_violation", None, "critical", "Datenbank verweigert Zugriff (RLS/Rechte)",
                              f"{violations} Datenbankfehler 42501 in 15 Minuten - ein Codepfad kam an der Mandantenprüfung vorbei bis zur Datenbank. Fehlerprotokoll prüfen.", last))

    for subject, logins, last in db.execute(text(  # sql-ok: nur feste Bedingungen aus Modulkonstanten
        f"SELECT subject_hash, count(*), max(ts) FROM auth_event WHERE {_PRIVILEGED_NEW_COUNTRY} AND {_window('privileged_new_country')} "  # sql-ok: feste Bedingungen
        "GROUP BY subject_hash ORDER BY 3 DESC LIMIT 5"
    )):
        threats.append(Threat("privileged_new_country", subject[:12], "warning", "Verwaltungskonto aus neuem Land auf neuem Gerät",
                              f"Konto {subject[:12]} mit Verwaltungsrechten hat sich in der letzten Stunde von einem unbekannten Gerät aus einem neuen Land angemeldet.", last))

    for subject, changes, last in db.execute(text(  # sql-ok: nur feste Bedingungen aus Modulkonstanten
        f"SELECT subject_hash, count(*), max(ts) FROM auth_event WHERE {_RULE_SQL['session_location'][0]} AND {_window('session_location')} "  # sql-ok: feste Bedingungen
        "GROUP BY subject_hash ORDER BY 3 DESC LIMIT 5"
    )):
        threats.append(Threat("session_location", subject[:12], "warning", "Sitzung plötzlich aus anderem Land oder Netz genutzt",
                              f"Eine bestehende Sitzung von Konto {subject[:12]} wurde in der letzten Stunde "
                              + (f"{changes}-mal " if changes > 1 else "") + "aus einem anderen Land bzw. Netz genutzt als bei der Anmeldung - "
                              "möglicherweise gestohlenes Sitzungs-Cookie. Erneute Bestätigung verlangt.", last))
    return threats
