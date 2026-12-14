"""Tägliche Speichermessung je Mandant und Kategorie, Verlauf und Prognose (hocX 1.11, Migration 0530).

Der Job ``storage_usage_sample`` (job-worker, stündlicher Tick, rechnet höchstens einmal je Tag)
schreibt

- ``tenant_storage_sample``: Bytes je Mandant, Tag und Kategorie (dieselbe Einteilung wie
  ``StorageService``: Fotos, Videos, Video-Kopien, Dateien, Protokoll-PDFs, Papierkorb, übrige),
- ``platform_storage_sample``: Plattform-Summen ohne Mandantenbezug (Verbrauch aller Mandanten,
  verkauftes Kontingent aktiver Mandanten, Kapazität, Datenbank, Objektspeicher je Namensraum).

Daraus lesen die Vereinsseite «Abo & Nutzung › Speicher» (nur der eigene Mandant, RLS) und die
Plattform-Übersicht «Speicher-Übersicht» (Admin) Verlauf und Prognose. Vor Einführung der Tabelle
gibt es nur die Gesamtsumme je Tag aus ``tenant_metric_daily``/``platform_metric_daily``
(``metrics_rollup``); der Verlauf nimmt sie für Monate ohne eigene Messung - echte Messwerte,
keine erfundenen Zahlen.

Kapazität: Das lokale S3 (Garage) gibt seine Plattenbelegung nur über die Admin-API/Metriken
preis, die bewusst nur im Garage-Container lauscht (infra/garage/garage.toml); Docker-Socket und
weitere Proxy-Rechte sind tabu. Darum kommt die Kapazität aus ``STORAGE_CAPACITY_BYTES``; ohne
Wert zeigt die Übersicht einen Hinweis statt einer geschätzten Zahl. Bei externem S3 (Hetzner
Object Storage o. ä.) ist die Kapazität nutzungsbasiert; die Übersicht rechnet dann Kosten aus
dem im Adminportal eingetragenen Preis je TB und Monat.
"""
from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from datetime import date, timedelta

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.config import settings
from app.services.metrics_rollup_service import today_local

logger = logging.getLogger(__name__)

CATEGORIES: tuple[str, ...] = ("photos", "videos", "video_copies", "files", "protocols", "trash", "other")
RETENTION_DAYS = 400  # 12 Monate Verlauf plus Reserve
HISTORY_MONTHS = 12
# Zeitraum für die Wachstumsrate der Prognose: genug, um einzelne Ausreisser (Sommerlager) zu
# glätten, aber kurz genug, dass ein geändertes Verhalten bald sichtbar wird.
TREND_DAYS = 180
MIN_TREND_DAYS = 14  # weniger Messtage: keine Prognose
GB = 1024**3
# Anbieter rechnen dezimal ab (Hetzner Object Storage: Preis je TB = 10^12 Bytes und Monat).
TB_BILLING = 1000**4


@dataclass(frozen=True)
class Forecast:
    rate_bytes_per_month: int | None
    months_left: float | None


def forecast(points: list[tuple[date, int]], quota_bytes: int | None, *, used_bytes: int | None = None) -> Forecast:
    """Lineare Prognose aus Tagesmessungen (älteste zuerst): Wachstum je Monat (30 Tage) aus erster
    und letzter Messung im Trendfenster, Reichweite bis zum Kontingent. Ohne genügend Messtage,
    ohne Wachstum oder ohne Kontingent bleibt die Reichweite leer (keine Prognose)."""
    if len(points) < 2:
        return Forecast(None, None)
    end_day, end_value = points[-1]
    window = [p for p in points if p[0] >= end_day - timedelta(days=TREND_DAYS)]
    start_day, start_value = window[0]
    span = (end_day - start_day).days
    if span < MIN_TREND_DAYS:
        return Forecast(None, None)
    rate = round((end_value - start_value) / span * 30)
    used = end_value if used_bytes is None else used_bytes
    if quota_bytes is None or rate <= 0:
        return Forecast(rate, None)
    return Forecast(rate, max(0.0, (quota_bytes - used) / rate))


def monthly_last(points: list[tuple[date, int]], *, today: date, months: int = HISTORY_MONTHS) -> list[dict]:
    """Letzter Messwert je Kalendermonat der letzten ``months`` Monate (inkl. laufendem Monat);
    Monate ohne Messung fehlen (keine Interpolation)."""
    first_month = _shift_month(today.replace(day=1), -(months - 1))
    by_month: dict[str, int] = {}
    for day, value in sorted(points):
        if day >= first_month:
            by_month[day.strftime("%Y-%m")] = value
    return [{"month": month, "bytes": value} for month, value in sorted(by_month.items())]


def _shift_month(first: date, delta: int) -> date:
    index = first.year * 12 + first.month - 1 + delta
    return date(index // 12, index % 12 + 1, 1)


# --- Messung (Job) ----------------------------------------------------------------------------


def active_profile_provider(db: Session) -> str | None:
    return db.execute(
        text("SELECT p.provider FROM storage_state s JOIN storage_profile p ON p.id = s.active_profile_id WHERE s.id = 1")
    ).scalar()


def sold_bytes(db: Session, today: date) -> int:
    """Verkauft = Summe ``storage_quota_bytes`` aktiver Mandanten (Vertrag nicht beendet)."""
    return int(
        db.execute(
            text(
                "SELECT COALESCE(sum(storage_quota_bytes), 0) FROM tenant "
                "WHERE storage_quota_bytes IS NOT NULL AND (contract_ends_on IS NULL OR contract_ends_on >= :today)"
            ),
            {"today": today},
        ).scalar()
        or 0
    )


def _namespace_bytes(db: Session) -> dict[str, int]:
    """Objektspeicher je Namensraum aus dem Objektverzeichnis der aktiven Generation."""
    rows = db.execute(
        text(
            "SELECT o.namespace, COALESCE(sum(o.size_bytes), 0) FROM storage_object o "
            "JOIN storage_state s ON s.id = 1 AND o.generation = s.active_generation "
            "WHERE o.status = 'active' AND NOT o.purge_pending GROUP BY o.namespace"
        )
    ).all()
    return {str(namespace): int(total or 0) for namespace, total in rows}


def run_job(db: Session, *, today: date | None = None) -> dict:
    """Task des Loops ``storage_usage_sample``: einmal je Tag messen (weitere Ticks am selben Tag
    kosten nur eine Abfrage), alte Messungen nach ``RETENTION_DAYS`` löschen."""
    from app.services.storage_service import StorageService

    today = today or today_local()
    done = db.execute(text("SELECT 1 FROM platform_storage_sample WHERE day = :day AND metric = 'used_total'"), {"day": today}).scalar()
    if done:
        return {"sampled": 0}
    sums = StorageService()._category_sums(db, None)  # alle Mandanten in einer Abfrage
    db.execute(text("DELETE FROM tenant_storage_sample WHERE day = :day"), {"day": today})
    used_total = 0
    for tenant_id, bucket in sums.items():
        total = bucket.get("total", 0)
        known = sum(bucket.get(key, 0) for key in CATEGORIES if key != "other")
        values = {key: bucket.get(key, 0) for key in CATEGORIES if key != "other"}
        values["other"] = max(total - known, 0)
        used_total += total
        for category, value in values.items():
            if value:
                db.execute(
                    text(
                        "INSERT INTO tenant_storage_sample (tenant_id, day, category, bytes) VALUES (:t, :day, :c, :b) "
                        "ON CONFLICT (tenant_id, day, category) DO UPDATE SET bytes = EXCLUDED.bytes, computed_at = now()"
                    ),
                    {"t": tenant_id, "day": today, "c": category, "b": value},
                )
    platform = {
        "used_total": used_total,
        "sold": sold_bytes(db, today),
        "database": int(db.execute(text("SELECT pg_database_size(current_database())")).scalar() or 0),
    }
    if settings.storage_capacity_bytes:
        platform["capacity"] = int(settings.storage_capacity_bytes)
    for namespace, value in _namespace_bytes(db).items():
        platform[f"namespace:{namespace}"[:64]] = value
    for metric, value in platform.items():
        db.execute(
            text(
                "INSERT INTO platform_storage_sample (day, metric, bytes) VALUES (:day, :m, :b) "
                "ON CONFLICT (day, metric) DO UPDATE SET bytes = EXCLUDED.bytes, computed_at = now()"
            ),
            {"day": today, "m": metric, "b": max(int(value), 0)},
        )
    compute_month_sources(db, since=_shift_month(today.replace(day=1), -(HISTORY_MONTHS - 1)))
    cutoff = today - timedelta(days=RETENTION_DAYS)
    db.execute(text("DELETE FROM tenant_storage_sample WHERE day < :cutoff"), {"cutoff": cutoff})
    db.execute(text("DELETE FROM platform_storage_sample WHERE day < :cutoff"), {"cutoff": cutoff})
    db.commit()
    # Nach dem Commit: ein Fehler bei den Benachrichtigungen verwirft nie die Messung
    try:
        notified = notify_thresholds(db, {tenant_id: bucket.get("total", 0) for tenant_id, bucket in sums.items()}, today=today)
        db.commit()
    except Exception:  # noqa: BLE001 - Messung ist gespeichert; Fehler ins Log
        db.rollback()
        logger.exception("storage_usage_sample: Benachrichtigung «Speicher fast voll» fehlgeschlagen")
        notified = 0
    return {"sampled": len(sums), "day": today.isoformat(), "notified": notified}


def notify_thresholds(db: Session, used_by_tenant: dict[int, int], *, today: date) -> int:
    """Benachrichtigung «Speicher fast voll» (1.11, ``inbox.storage_threshold``): Mandanten mit
    Kontingent, deren Verbrauch aus der heutigen Messung 80 % bzw. 95 % erreicht, an die Konten mit
    ``settings.manage``. Je Stufe und Monat einmal (dedupe in ``inbox``). Ohne Commit; ``run_job``
    ruft es erst nach dem Speichern der Messung auf."""
    from app.notifications import inbox
    from app.notifications.platform import settings_managers_by_tenant

    lowest = min(inbox.STORAGE_LEVELS)
    over: dict[int, int] = {}
    for tenant_id, quota in db.execute(
        text(
            "SELECT id, storage_quota_bytes FROM tenant WHERE storage_quota_bytes > 0 "
            "AND (contract_ends_on IS NULL OR contract_ends_on >= :today)"
        ),
        {"today": today},
    ).all():
        percent = int(used_by_tenant.get(int(tenant_id), 0) * 100 // int(quota))
        if percent >= lowest:
            over[int(tenant_id)] = percent
    if not over:
        return 0
    managers = settings_managers_by_tenant(db)
    month = today.strftime("%Y-%m")
    created = 0
    for tenant_id, percent in sorted(over.items()):
        created += inbox.storage_threshold(db, tenant_id=tenant_id, percent=percent, recipient_ids=managers.get(tenant_id, []), month=month)
    return created


# --- Lesen: Mandant ---------------------------------------------------------------------------


def _tenant_daily_totals(db: Session, tenant_id: int, since: date) -> list[tuple[date, int]]:
    """Tagessummen eines Mandanten: eigene Messung, sonst der Gesamtwert aus ``metrics_rollup``."""
    rows = db.execute(
        text(
            "SELECT day, sum(bytes) FROM tenant_storage_sample WHERE tenant_id = :t AND day >= :since GROUP BY day"
        ),
        {"t": tenant_id, "since": since},
    ).all()
    values = {day: int(total) for day, total in rows}
    for day, value in db.execute(
        text(
            "SELECT day, value FROM tenant_metric_daily WHERE tenant_id = :t AND metric = 'storage.bytes' AND day >= :since"
        ),
        {"t": tenant_id, "since": since},
    ).all():
        values.setdefault(day, int(value))
    return sorted(values.items())


def tenant_history(db: Session, tenant_id: int, *, quota_bytes: int | None, used_bytes: int, user=None, today: date | None = None) -> dict:
    today = today or today_local()
    since = _shift_month(today.replace(day=1), -(HISTORY_MONTHS - 1))
    points = _tenant_daily_totals(db, tenant_id, min(since, today - timedelta(days=TREND_DAYS)))
    result = forecast(points, quota_bytes, used_bytes=used_bytes)
    history = [p for p in points if p[0] >= since]
    monthly = monthly_last(history, today=today)
    return {
        "points": monthly,
        "jump": jump_explanation(db, user, tenant_id, monthly, quota_bytes) if user is not None else None,
        "collecting_since": history[0][0] if history else None,
        "rate_bytes_per_month": result.rate_bytes_per_month,
        "months_left": None if result.months_left is None else round(result.months_left, 1),
        "quota_bytes": quota_bytes,
    }


# --- Monatsquellen und Sprung-Erkennung ---------------------------------------------------------

# Heute vorhandene Dateien (ohne Papierkorb) nach Erstellmonat (Europe/Zurich). Gelöschte Dateien
# fehlen - der Satz nennt darum nur, was heute noch Platz belegt.
_MONTH_FILES = (
    "WITH f AS (SELECT sf.id, sf.public_id, sf.tenant_id, sf.mime_type, sf.context_type, sf.context_id, "
    "sf.file_size_bytes AS b, date_trunc('month', sf.created_at AT TIME ZONE 'Europe/Zurich')::date AS month "
    "FROM stored_file sf WHERE sf.deleted_at IS NULL AND sf.file_size_bytes > 0 AND sf.created_at >= :since) "
)
# Summen je Art (ein Wert je Mandant und Monat)
_MONTH_TOTALS = {
    "total": "SELECT tenant_id, month, '' AS ref, sum(b) FROM f GROUP BY tenant_id, month",
    "photos": "SELECT tenant_id, month, '', sum(b) FROM f WHERE mime_type LIKE 'image/%' GROUP BY tenant_id, month",
    "cloud_import": (
        "SELECT tenant_id, month, '', sum(b) FROM f WHERE EXISTS "
        "(SELECT 1 FROM import_item i WHERE i.stored_file_id = f.id) GROUP BY tenant_id, month"
    ),
}
# Grösster Einzelbeitrag je Art (Termin, Album, Abgabe-Auftrag, Protokoll); jede Datei zählt je Art
# höchstens einmal.
_MONTH_TOP = {
    "event": (
        "SELECT DISTINCT ON (f.id) f.tenant_id, f.month, g.event_id::text AS ref, f.b FROM f "
        "JOIN gallery_image g ON (g.stored_file_id = f.id OR g.live_video_stored_file_id = f.id) AND g.event_id IS NOT NULL "
        "ORDER BY f.id, g.event_id"
    ),
    "album": (
        "SELECT DISTINCT ON (f.id) f.tenant_id, f.month, ai.album_id::text AS ref, f.b FROM f "
        "JOIN photo_album_item ai ON ai.file_id = f.public_id JOIN photo_album a ON a.id = ai.album_id AND a.tenant_id = f.tenant_id "
        "ORDER BY f.id, ai.album_id"
    ),
    "assignment": "SELECT f.tenant_id, f.month, f.context_id::text AS ref, f.b FROM f WHERE f.context_type = 'abgabe' AND f.context_id IS NOT NULL",
    "protocol": "SELECT f.tenant_id, f.month, f.context_id::text AS ref, f.b FROM f WHERE f.context_type = 'protokoll' AND f.context_id IS NOT NULL",
}


def compute_month_sources(db: Session, *, since: date) -> None:
    """Monatsquellen ab ``since`` neu schreiben (Teil des täglichen Jobs)."""
    # Ganz neu rechnen: ältere Monate als ``since`` braucht niemand mehr.
    db.execute(text("DELETE FROM tenant_storage_month_source"))
    for kind, query in _MONTH_TOTALS.items():
        db.execute(
            text(  # sql-ok: feste Abfragen aus dem Code, Werte gebunden
                "INSERT INTO tenant_storage_month_source (tenant_id, month, kind, ref, bytes) "
                f"SELECT t.tenant_id, t.month, :kind, t.ref, t.s FROM ({_MONTH_FILES}{query}) AS t(tenant_id, month, ref, s)"
            ),
            {"since": since, "kind": kind},
        )
    for kind, query in _MONTH_TOP.items():
        db.execute(
            text(  # sql-ok: feste Abfragen aus dem Code, Werte gebunden
                "INSERT INTO tenant_storage_month_source (tenant_id, month, kind, ref, bytes) "
                "SELECT DISTINCT ON (x.tenant_id, x.month) x.tenant_id, x.month, :kind, x.ref, x.s FROM ("
                f"SELECT tenant_id, month, ref, sum(b) AS s FROM ({_MONTH_FILES}{query}) AS y(tenant_id, month, ref, b) "
                "GROUP BY tenant_id, month, ref) x ORDER BY x.tenant_id, x.month, x.s DESC, x.ref"
            ),
            {"since": since, "kind": kind},
        )


JUMP_MIN_BYTES = GB  # Mindestzuwachs eines Sprungs
JUMP_MIN_QUOTA_SHARE = 0.10  # bzw. 10 % des Kontingents, wenn das mehr ist
JUMP_MEDIAN_FACTOR = 2.0  # deutlich über dem üblichen Monatszuwachs
CAUSE_MIN_SHARE = 0.40  # Gruppe erklärt mindestens 40 % des Zuwachses
CAUSE_ORDER = ("event", "album", "assignment", "protocol", "cloud_import", "photos")


def detect_jump(points: list[dict], quota_bytes: int | None) -> dict | None:
    """Monat mit dem grössten Zuwachs, wenn er deutlich über dem üblichen liegt: mehr als
    ``JUMP_MEDIAN_FACTOR`` × Median der Monatszuwächse und mehr als 1 GB bzw. 10 % des Kontingents.
    Zuwächse nur zwischen aufeinanderfolgenden Monaten; mindestens drei nötig."""
    growths: list[tuple[str, int]] = []
    for previous, current in zip(points, points[1:]):
        prev_month = date.fromisoformat(previous["month"] + "-01")
        if _shift_month(prev_month, 1).strftime("%Y-%m") == current["month"]:
            growths.append((current["month"], current["bytes"] - previous["bytes"]))
    if len(growths) < 3:
        return None
    values = sorted(value for _, value in growths)
    middle = len(values) // 2
    median = values[middle] if len(values) % 2 else (values[middle - 1] + values[middle]) / 2
    month, growth = max(growths, key=lambda item: (item[1], item[0]))
    minimum = max(JUMP_MIN_BYTES, (quota_bytes or 0) * JUMP_MIN_QUOTA_SHARE)
    if growth <= minimum or growth <= JUMP_MEDIAN_FACTOR * max(median, 0):
        return None
    return {"month": month, "growth_bytes": growth}


def pick_cause(rows: dict[str, tuple[str, int]], growth: int) -> tuple[str, str, int] | None:
    """Aussagekräftigste Gruppe mit klarem Anteil am Zuwachs (Reihenfolge ``CAUSE_ORDER``)."""
    for kind in CAUSE_ORDER:
        if kind in rows and rows[kind][1] >= CAUSE_MIN_SHARE * growth:
            return kind, rows[kind][0], rows[kind][1]
    return None


def _visible_title(db: Session, user, kind: str, ref: str) -> str | None:
    """Titel nur, wenn die anfragende Person das Objekt sehen darf - sonst None (generischer Text).
    Immer auf den eigenen Mandanten beschränkt; nie Personennamen oder Hochladende."""
    from app.core.permissions import P
    from app.services import context_visibility_service
    from app.services.access_service import AccessService

    tenant_id = user.current_tenant_id
    # Härtung: refs kommen nur aus bigint-/uuid-Spalten, eine unerwartete Form ergibt aber nie
    # einen Fehler (kein 500 für den ganzen Verlauf), sondern den generischen Satz.
    if kind == "album":
        try:
            uuid.UUID(ref)
        except ValueError:
            return None
    elif not ref.isdigit():
        return None
    # Klassifizierung (K7): Bezeichnungen nur bis zur Stufe, die die Person in der App sieht
    from app.services import content_access

    level = content_access.clearance_for(user, "app").max_level
    if kind == "event" and user.can(P.MEETINGS_READ):
        return db.execute(
            text("SELECT title FROM event WHERE id = :id AND tenant_id = :t AND GREATEST(classification, classification_min) <= :lvl"),
            {"id": int(ref), "t": tenant_id, "lvl": level},
        ).scalar()
    if kind == "album" and user.can(P.PHOTOS_READ):
        row = db.execute(
            text(
                "SELECT name, submission_assignment_id FROM photo_album WHERE id = CAST(:id AS uuid) AND tenant_id = :t "
                "AND GREATEST(classification, classification_min) <= :lvl"
            ),
            {"id": ref, "t": tenant_id, "lvl": level},
        ).one_or_none()
        if row is None:
            return None
        readable = context_visibility_service.readable_assignment_ids(db, user)
        if row[1] is not None and readable is not None and row[1] not in readable:
            return None
        return row[0]
    if kind == "assignment" and (user.can(P.SUBMISSIONS_READ) or user.can(P.SUBMISSIONS_MANAGE)):
        readable = context_visibility_service.readable_assignment_ids(db, user)
        if readable is not None and int(ref) not in readable:
            return None
        return db.execute(
            text("SELECT title FROM submission_assignment WHERE id = :id AND tenant_id = :t AND GREATEST(classification, classification_min) <= :lvl"),
            {"id": int(ref), "t": tenant_id, "lvl": level},
        ).scalar()
    if kind == "protocol" and AccessService().can_read_protocol(db, user, int(ref)):
        row = db.execute(text("SELECT title, protocol_number FROM protocol WHERE id = :id AND tenant_id = :t"), {"id": int(ref), "t": tenant_id}).one_or_none()
        return (row[0] or row[1]) if row is not None else None
    return None


def jump_explanation(db: Session, user, tenant_id: int, points: list[dict], quota_bytes: int | None) -> dict | None:
    """«Der Sprung im <Monat> kommt vor allem von …» aus den vorberechneten Monatsquellen."""
    jump = detect_jump(points, quota_bytes)
    if jump is None:
        return None
    month = date.fromisoformat(jump["month"] + "-01")
    rows = {
        str(kind): (str(ref), int(value))
        for kind, ref, value in db.execute(
            text("SELECT kind, ref, bytes FROM tenant_storage_month_source WHERE tenant_id = :t AND month = :m AND kind <> 'total'"),
            {"t": tenant_id, "m": month},
        ).all()
    }
    cause = pick_cause(rows, jump["growth_bytes"])
    if cause is None:
        return None
    kind, ref, value = cause
    title = _visible_title(db, user, kind, ref) if ref else None
    return {"month": jump["month"], "growth_bytes": jump["growth_bytes"], "kind": kind, "bytes": value, "title": title}


# --- Lesen: Plattform -------------------------------------------------------------------------


def storage_settings(db: Session) -> dict:
    row = db.execute(
        text("SELECT price_rp_per_tb_month, oversell_factor, runway_warn_days, updated_at FROM platform_storage_settings WHERE id = 1")
    ).one_or_none()
    if row is None:
        return {"price_rp_per_tb_month": None, "oversell_factor": 1.5, "runway_warn_days": 90, "updated_at": None}
    return {
        "price_rp_per_tb_month": row[0],
        "oversell_factor": float(row[1]),
        "runway_warn_days": int(row[2]),
        "updated_at": row[3],
    }


def update_storage_settings(db: Session, *, price_rp_per_tb_month: int | None, oversell_factor: float, runway_warn_days: int) -> None:
    db.execute(
        text(
            "UPDATE platform_storage_settings SET price_rp_per_tb_month = :price, oversell_factor = :factor, "
            "runway_warn_days = :days, updated_at = now() WHERE id = 1"
        ),
        {"price": price_rp_per_tb_month, "factor": oversell_factor, "days": runway_warn_days},
    )


def _platform_series(db: Session, metric: str, since: date) -> list[tuple[date, int]]:
    rows = db.execute(
        text("SELECT day, bytes FROM platform_storage_sample WHERE metric = :m AND day >= :since ORDER BY day"),
        {"m": metric, "since": since},
    ).all()
    return [(day, int(value)) for day, value in rows]


def _platform_used_series(db: Session, since: date) -> list[tuple[date, int]]:
    values = dict(_platform_series(db, "used_total", since))
    for day, value in db.execute(
        text("SELECT day, value FROM platform_metric_daily WHERE metric = 'storage.bytes_total' AND dimension = '' AND day >= :since"),
        {"since": since},
    ).all():
        values.setdefault(day, int(value))
    return sorted(values.items())


def hints(*, external: bool, capacity_bytes: int | None, sold: int, runway_days: float | None, config: dict) -> list[dict]:
    """Hinweise ohne Alarm: Reichweite kurz, verkauft > Kapazität × Faktor, Kapazität fehlt."""
    found: list[dict] = []
    if not external and capacity_bytes is None:
        found.append({"code": "capacity_unknown"})
    if runway_days is not None and runway_days < config["runway_warn_days"]:
        found.append({"code": "runway_short", "days": int(runway_days), "threshold": config["runway_warn_days"]})
    if not external and capacity_bytes and sold > capacity_bytes * config["oversell_factor"]:
        found.append({"code": "oversold", "factor": config["oversell_factor"], "ratio": round(sold / capacity_bytes, 2)})
    if external and config["price_rp_per_tb_month"] is None:
        found.append({"code": "price_missing"})
    return found


def current_tenant_totals(db: Session) -> tuple[dict[int, int], bool]:
    """Verbrauch je Mandant aus der letzten Tagesmessung (billig); ohne Messung live über alle
    Dateien. Zweiter Wert: True, wenn live gerechnet wurde (Security-Review 1.11: die
    Admin-Übersicht soll nicht bei jedem Blättern alle Dateien aufsummieren)."""
    from app.services.storage_service import StorageService

    rows = db.execute(
        text(
            "SELECT tenant_id, sum(bytes) FROM tenant_storage_sample "
            "WHERE day = (SELECT max(day) FROM tenant_storage_sample) GROUP BY tenant_id"
        )
    ).all()
    if rows:
        return {int(t): int(v) for t, v in rows}, False
    return StorageService().total_bytes_by_tenant(db), True


def platform_overview(db: Session, *, today: date | None = None) -> dict:
    """Kennzahlen, Verlauf 12 Monate und Hinweise der Plattform-Speicherübersicht. Verbrauch aus der
    letzten Tagesmessung (vor der ersten Messung live), Verlauf aus den Tagesmessungen."""
    today = today or today_local()
    config = storage_settings(db)
    provider = active_profile_provider(db)
    external = provider is not None and provider != "garage_local"
    used = sum(current_tenant_totals(db)[0].values())
    sold = sold_bytes(db, today)
    capacity = None if external else (int(settings.storage_capacity_bytes) if settings.storage_capacity_bytes else None)
    since = _shift_month(today.replace(day=1), -(HISTORY_MONTHS - 1))
    used_series = _platform_used_series(db, min(since, today - timedelta(days=TREND_DAYS)))
    trend = forecast(used_series, capacity, used_bytes=used)
    runway_days = None if trend.months_left is None else trend.months_left * 30
    latest_day = db.execute(text("SELECT max(day) FROM platform_storage_sample")).scalar()
    latest: dict[str, int] = {}
    if latest_day is not None:
        latest = {str(m): int(b) for m, b in db.execute(text("SELECT metric, bytes FROM platform_storage_sample WHERE day = :d"), {"d": latest_day}).all()}
    namespaces = {key.split(":", 1)[1]: value for key, value in latest.items() if key.startswith("namespace:")}
    sold_points = {p["month"]: p["bytes"] for p in monthly_last(_platform_series(db, "sold", since), today=today)}
    cap_points = {p["month"]: p["bytes"] for p in monthly_last(_platform_series(db, "capacity", since), today=today)}
    history = []
    for point in monthly_last([p for p in used_series if p[0] >= since], today=today):
        values = {"used": point["bytes"]}
        if point["month"] in sold_points:
            values["sold"] = sold_points[point["month"]]
        if point["month"] in cap_points:
            values["capacity"] = cap_points[point["month"]]
        history.append({"month": point["month"], "values": values})
    price = config["price_rp_per_tb_month"]
    return {
        "mode": "external" if external else "local",
        "provider": provider,
        "used_bytes": used,
        "database_bytes": latest.get("database"),
        "namespaces": namespaces,
        "measured_on": latest_day,
        "capacity_bytes": capacity,
        "capacity_configured": bool(settings.storage_capacity_bytes),
        "sold_bytes": sold,
        "oversell_ratio": round(sold / capacity, 2) if capacity else None,
        "free_bytes": max(capacity - used, 0) if capacity else None,
        "rate_bytes_per_month": trend.rate_bytes_per_month,
        "runway_days": None if runway_days is None else int(runway_days),
        "monthly_cost_rp": round(used / TB_BILLING * price) if external and price is not None else None,
        "sold_value_rp": round(sold / TB_BILLING * price) if external and price is not None else None,
        "history": history,
        "hints": hints(external=external, capacity_bytes=capacity, sold=sold, runway_days=runway_days, config=config),
        "settings": config,
    }


def tenant_rows(db: Session, *, today: date | None = None, over_ratio: float | None = None, offset: int = 0, limit: int = 50) -> dict:
    """Tabelle je Mandant: Kontingent, Verbrauch, Anteil, Trend 30 Tage. Sortiert nach Anteil am
    Kontingent (ohne Kontingent nach Verbrauch), seitenweise - nie die ganze Mandantenliste.
    Verbrauch aus der letzten Tagesmessung (vor der ersten Messung live)."""
    today = today or today_local()
    totals, _live = current_tenant_totals(db)
    before = today - timedelta(days=30)
    past = {
        int(t): int(v)
        for t, v in db.execute(
            text(
                "SELECT tenant_id, sum(bytes) FROM tenant_storage_sample WHERE day = "
                "(SELECT max(day) FROM tenant_storage_sample WHERE day <= :before) GROUP BY tenant_id"
            ),
            {"before": before},
        ).all()
    }
    rows = []
    for tenant_id, public_id, name, quota in db.execute(
        text("SELECT id, public_id, name, storage_quota_bytes FROM tenant WHERE contract_ends_on IS NULL OR contract_ends_on >= :today"),
        {"today": today},
    ).all():
        used = totals.get(tenant_id, 0)
        share = used / quota if quota else None
        rows.append({
            "tenant_id": str(public_id),
            "name": name,
            "quota_bytes": quota,
            "used_bytes": used,
            "share": None if share is None else round(share, 4),
            "trend_30d_bytes": used - past[tenant_id] if tenant_id in past else None,
        })
    over_count = sum(1 for r in rows if r["share"] is not None and r["share"] >= 0.8)
    if over_ratio is not None:
        rows = [r for r in rows if r["share"] is not None and r["share"] >= over_ratio]
    rows.sort(key=lambda r: (r["share"] is None, -(r["share"] or 0), -r["used_bytes"]))
    return {"total": len(rows), "over_80_count": over_count, "items": rows[offset : offset + limit]}
