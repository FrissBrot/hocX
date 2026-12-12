"""Anwesenheit pro Termin - Kern (hocX 1.16, Pakete A1/A2/A4; Konzept 2026-12-11, Entscheide Q1-Q12).

Die Anwesenheit gehört neu zum **Termin**: eine Zeile je Person und Termin (``event_attendance``).
Das Protokoll zeigt und bearbeitet dieselben Zeilen; der Block-Schnappschuss
(``attendance_entries``) bleibt als eingefrorene Kopie für PDF, Statistik und Dokumente
(``services/event_attendance_service.py``).

Schema:

- ``event``: ``attendance_enabled`` (Schalter «Anwesenheit erfassen»), ``invitation_circle_id``
  (Einladungskreis = gemeinsames Objekt «Kreis» aus K2, Entscheid Q2; NULL = Vorgabe der Terminart),
  ``rsvp_deadline_hours`` (Abmeldefrist in Stunden vor Beginn; NULL = Vorgabe, 0 = bis Beginn),
  ``attendance_closed_at/by`` («Anwesenheit abschliessen»: Zeilen gesperrt). Neu ``UNIQUE (tenant_id, id)``
  für die zusammengesetzten Fremdschlüssel.
- ``template``: ``attendance_enabled_default``, ``default_invitation_circle_id``, ``rsvp_deadline_hours``
  (Vorgaben der Sitzungsvorlage, Q3).
- ``tenant.attendance_list_visible_to_invited`` (Q6, Standard ja: Eingeladene sehen Zu-/Absagen der
  anderen, nie den Grund).
- ``event_attendance`` (``tenant_id`` NOT NULL, RLS ``tenant_isolation``): Rückmeldung
  (offen/zugesagt/abgemeldet, wer/wann/Kanal, verspätet) und Anwesenheit (anwesend/verspätet/
  entschuldigt/abwesend, wer/wann) getrennt; ``participant_id`` wird beim Löschen der Person NULL,
  der Namens-Schnappschuss bleibt. Eindeutig je Termin und Person.
- ``event_attendance_reason`` (eigene Tabelle, RLS): Abmeldegrund (Kategorie + freiwillige Notiz,
  Q7). Bewusst getrennt: kein Recht für ``hocx_connector``, Abgabebox oder Foto-Dienst, nie in
  Dokumenten/Exporten an Dritte; die Notiz wird 90 Tage nach dem Termin automatisch gelöscht
  (``note_delete_after``, Job ``attendance_reason_purge``).
- ``protocol.event_id`` wird **Pflicht** (Q4): Fremdschlüssel über ``(tenant_id, event_id)`` ohne
  ON DELETE-Aktion (ein Termin mit Protokoll lässt sich nicht löschen), höchstens ein Protokoll je
  Sitzungsvorlage und Termin (``uq_protocol_event_template``). Trigger ``trg_protocol_ensure_event``
  legt für jeden Weg ohne Termin (Import, Klon) einen Sitzungstermin an.
- Recht ``attendance.manage`` («Anwesenheit erfassen», Q5) für die Standardrollen Schreiber und
  Präsident (Admin hat alle Rechte); ``hocx_seed_tenant_roles`` neu.

Bestand (automatisch, kein Bereinigungs-Knopf):

1. Protokolle ohne Termin (bzw. mit Termin eines fremden Mandanten) bekommen einen Sitzungstermin
   (Datum = Protokolldatum, Titel = Protokolltitel, Stufe = Stufe des Protokolls, Zyklen wie beim
   Anlegen).
2. Mehrere Protokolle derselben Sitzungsvorlage am selben Termin: das älteste behält ihn, jedes
   weitere bekommt einen eigenen Termin (gleiches Datum, gleicher Tag).
3. Anwesenheit -> Zeilen: je Termin die Anwesenheitsblöcke seiner Protokolle (erster Block gewinnt,
   weitere ergänzen Personen bzw. einen fehlenden Status) und die eingebettete Anwesenheit in
   Matrix-Spalten mit genau einem Termin (Q9). Einträge ohne Personen-ID: Zeile nur mit Namen. Bei
   offenen Protokollen gilt der Startwert «abwesend» als «offen».
4. Abgeschlossene Protokolle: Schnappschuss bleibt unverändert; ihr Termin ist «abgeschlossen».
   Statistik und Dokumente lesen weiter den Schnappschuss - die Zahlen bleiben gleich.

Revision ID: 1200_event_attendance
Revises: 1180_abgabebox_classification
Create Date: 2026-12-12
"""

from __future__ import annotations

import calendar
import json
import uuid
from datetime import date, timedelta

import sqlalchemy as sa
from alembic import op

revision = "1200_event_attendance"
down_revision = "1180_abgabebox_classification"
branch_labels = None
depends_on = None

SCOPE = "(SELECT public.hocx_rls_tenant())"
BASE = f"({SCOPE} IS NULL OR tenant_id = {SCOPE})"

# Standardrollen wie permissions/catalog.json (system_roles); Stand 1020 plus assistant.use (1170) plus attendance.manage.
SYSTEM_ROLE_MAX: dict[str, int] = {"admin": 2, "president": 2, "writer": 1, "kassier": 2, "reader": 1}
PREVIOUS_SYSTEM_ROLES: dict[str, tuple[str, ...]] = {
    "president": (
        "meetings.read", "meetings.read_drafts", "meetings.approve", "todos.complete_own", "todos.read_all",
        "participants.read", "participants.contacts", "finances.read", "reports.personal", "files.read", "photos.read",
        "submissions.read",
    ),
    "writer": (
        "meetings.read", "meetings.read_drafts", "meetings.edit", "meetings.approve", "todos.complete_own",
        "templates.edit", "participants.read", "participants.contacts", "participants.manage", "finances.read",
        "reports.personal", "files.read", "files.manage", "photos.read", "photos.manage", "time_markers.manage",
        "sharing.public", "submissions.read", "submissions.review", "submissions.manage",
    ),
    "kassier": (
        "meetings.read", "meetings.read_drafts", "todos.complete_own", "finances.read", "finances.manage",
        "fines.manage", "reports.personal", "submissions.read",
    ),
    "reader": ("meetings.read", "todos.complete_own"),
}
# 1170_assistant_a1 gab allen Standardrollen ausser admin «Assistent nutzen» (Stand der Seed-Funktion davor)
PREVIOUS_SYSTEM_ROLES = {role: (*keys, "assistant.use") for role, keys in PREVIOUS_SYSTEM_ROLES.items()}
NEW_PERMISSION = "attendance.manage"
SYSTEM_ROLES = {
    key: (*value, NEW_PERMISSION) if key in ("president", "writer") else value
    for key, value in PREVIOUS_SYSTEM_ROLES.items()
}

# Zurückgestellter Constraint-Trigger auf protocol (0283): vor ALTER TABLE protocol ausführen
_PROTOCOL_DEFERRED = "public.trg_protocol_protocol_revision"
_STATUSES = ("present", "late", "excused", "absent")
_DONE = ("durchgeführt", "abgeschlossen")


def _quote(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def _seed_function(system_roles: dict[str, tuple[str, ...]]) -> str:
    """Wie 1020 (plpgsql, kein SECURITY DEFINER, fester search_path)."""
    pairs = ", ".join(f"({_quote(role)}, {_quote(key)})" for role, keys in system_roles.items() for key in keys)
    roles = ", ".join(f"({_quote(role)}, {level})" for role, level in SYSTEM_ROLE_MAX.items())
    return f"""
        CREATE OR REPLACE FUNCTION public.hocx_seed_tenant_roles(p_tenant_id bigint) RETURNS void
            LANGUAGE plpgsql
            SET search_path = public
        AS $$
        BEGIN
            INSERT INTO tenant_role (tenant_id, system_key, max_classification)
            SELECT p_tenant_id, v.k, v.m FROM (VALUES {roles}) AS v(k, m)
            ON CONFLICT DO NOTHING;
            INSERT INTO tenant_role_permission (role_id, permission_key)
            SELECT r.id, v.permission_key
              FROM tenant_role r
              JOIN (VALUES {pairs}) AS v(system_key, permission_key) ON v.system_key = r.system_key
             WHERE r.tenant_id = p_tenant_id
            ON CONFLICT DO NOTHING;
        END
        $$
    """  # sql-ok: feste Literale aus dieser Migration


def _schema() -> None:
    op.execute("ALTER TABLE public.event ADD CONSTRAINT uq_event_tenant_id UNIQUE (tenant_id, id)")
    op.execute(
        "ALTER TABLE public.event "
        "ADD COLUMN attendance_enabled boolean NOT NULL DEFAULT false, "
        "ADD COLUMN invitation_circle_id bigint, "
        "ADD COLUMN rsvp_deadline_hours integer, "
        "ADD COLUMN attendance_closed_at timestamptz, "
        "ADD COLUMN attendance_closed_by bigint REFERENCES app_user(id) ON DELETE SET NULL, "
        "ADD CONSTRAINT ck_event_rsvp_deadline CHECK (rsvp_deadline_hours IS NULL OR rsvp_deadline_hours BETWEEN 0 AND 8760), "
        "ADD CONSTRAINT fk_event_invitation_circle FOREIGN KEY (tenant_id, invitation_circle_id) REFERENCES circle (tenant_id, id)"
    )
    op.execute("CREATE INDEX idx_event_invitation_circle ON public.event (invitation_circle_id) WHERE invitation_circle_id IS NOT NULL")
    op.execute(
        "ALTER TABLE public.template "
        "ADD COLUMN attendance_enabled_default boolean NOT NULL DEFAULT false, "
        "ADD COLUMN default_invitation_circle_id bigint, "
        "ADD COLUMN rsvp_deadline_hours integer, "
        "ADD CONSTRAINT ck_template_rsvp_deadline CHECK (rsvp_deadline_hours IS NULL OR rsvp_deadline_hours BETWEEN 0 AND 8760), "
        "ADD CONSTRAINT fk_template_default_invitation_circle FOREIGN KEY (tenant_id, default_invitation_circle_id) "
        "REFERENCES circle (tenant_id, id)"
    )
    op.execute(
        "CREATE INDEX idx_template_default_invitation_circle ON public.template (default_invitation_circle_id) "
        "WHERE default_invitation_circle_id IS NOT NULL"
    )
    op.execute("ALTER TABLE public.tenant ADD COLUMN attendance_list_visible_to_invited boolean NOT NULL DEFAULT true")
    op.execute(
        """
        CREATE TABLE event_attendance (
            id bigserial PRIMARY KEY,
            public_id uuid NOT NULL DEFAULT uuidv7(),
            tenant_id bigint NOT NULL REFERENCES tenant(id) ON DELETE CASCADE,
            event_id bigint NOT NULL,
            participant_id bigint,
            participant_name_snapshot text NOT NULL,
            expected text NOT NULL DEFAULT 'expected',
            rsvp text,
            rsvp_at timestamptz,
            rsvp_by bigint REFERENCES app_user(id) ON DELETE SET NULL,
            rsvp_channel text,
            rsvp_late boolean NOT NULL DEFAULT false,
            status text,
            status_at timestamptz,
            status_by bigint REFERENCES app_user(id) ON DELETE SET NULL,
            no_longer_invited boolean NOT NULL DEFAULT false,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT uq_event_attendance_public_id UNIQUE (public_id),
            CONSTRAINT uq_event_attendance_tenant_id UNIQUE (tenant_id, id),
            CONSTRAINT fk_event_attendance_event FOREIGN KEY (tenant_id, event_id)
                REFERENCES event (tenant_id, id) ON DELETE CASCADE,
            CONSTRAINT fk_event_attendance_participant FOREIGN KEY (tenant_id, participant_id)
                REFERENCES app_user (tenant_id, id) ON DELETE SET NULL (participant_id),
            CONSTRAINT ck_event_attendance_expected CHECK (expected IN ('expected', 'optional', 'guest')),
            CONSTRAINT ck_event_attendance_rsvp CHECK (rsvp IS NULL OR rsvp IN ('accepted', 'declined')),
            CONSTRAINT ck_event_attendance_channel CHECK (rsvp_channel IS NULL OR rsvp_channel IN ('app', 'link', 'leitung')),
            CONSTRAINT ck_event_attendance_status CHECK (status IS NULL OR status IN ('present', 'late', 'excused', 'absent')),
            CONSTRAINT ck_event_attendance_name CHECK (char_length(participant_name_snapshot) <= 300)
        )
        """
    )
    op.execute(
        "CREATE UNIQUE INDEX uq_event_attendance_person ON event_attendance (event_id, participant_id) WHERE participant_id IS NOT NULL"
    )
    op.execute("CREATE INDEX idx_event_attendance_tenant ON event_attendance (tenant_id)")
    op.execute("CREATE INDEX idx_event_attendance_participant ON event_attendance (participant_id) WHERE participant_id IS NOT NULL")
    op.execute(
        """
        CREATE TABLE event_attendance_reason (
            attendance_id bigint PRIMARY KEY,
            tenant_id bigint NOT NULL,
            category text NOT NULL DEFAULT 'none',
            note text,
            note_delete_after date,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT fk_event_attendance_reason_attendance FOREIGN KEY (tenant_id, attendance_id)
                REFERENCES event_attendance (tenant_id, id) ON DELETE CASCADE,
            CONSTRAINT ck_event_attendance_reason_category CHECK (category IN ('none', 'work', 'holiday', 'health', 'other')),
            CONSTRAINT ck_event_attendance_reason_note CHECK (note IS NULL OR char_length(note) <= 500)
        )
        """
    )
    op.execute("CREATE INDEX idx_event_attendance_reason_tenant ON event_attendance_reason (tenant_id)")
    op.execute("CREATE INDEX idx_event_attendance_reason_purge ON event_attendance_reason (note_delete_after) WHERE note IS NOT NULL")
    for table in ("event_attendance", "event_attendance_reason"):
        op.execute(f"CREATE POLICY tenant_isolation ON public.{table} FOR ALL USING {BASE} WITH CHECK {BASE}")  # sql-ok: feste Policy
        op.execute(f"ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY")  # sql-ok: feste Namen

    # Jeder Weg, der ein Protokoll ohne Termin anlegt (Import, Klon, Altcode), bekommt einen Sitzungstermin
    op.execute(
        """
        CREATE OR REPLACE FUNCTION public.hocx_protocol_ensure_event() RETURNS trigger
            LANGUAGE plpgsql
            SET search_path = public
        AS $$
        DECLARE
            v_category smallint;
            v_title text;
            v_tag text;
        BEGIN
            IF NEW.event_id IS NULL THEN
                SELECT id INTO v_category FROM event_category WHERE code = 'group_session';
                SELECT coalesce(nullif(btrim(NEW.title), ''), t.name),
                       (SELECT e.tag FROM event e WHERE e.id = coalesce(t.next_event_id, t.last_event_id) AND e.tenant_id = NEW.tenant_id)
                  INTO v_title, v_tag
                  FROM template t WHERE t.id = NEW.template_id AND t.tenant_id = NEW.tenant_id;
                INSERT INTO event (tenant_id, event_date, event_category_id, title, tag, participant_count, classification)
                VALUES (NEW.tenant_id, NEW.protocol_date, v_category, coalesce(v_title, 'Sitzung'), v_tag, 0, NEW.classification)
                RETURNING id INTO NEW.event_id;
            END IF;
            RETURN NEW;
        END
        $$
        """
    )
    op.execute(
        "CREATE TRIGGER trg_protocol_ensure_event BEFORE INSERT ON public.protocol "
        "FOR EACH ROW EXECUTE FUNCTION public.hocx_protocol_ensure_event()"
    )

    op.execute(f"INSERT INTO permission (key) VALUES ({_quote(NEW_PERMISSION)}) ON CONFLICT DO NOTHING")  # sql-ok: Literal
    op.execute(
        "INSERT INTO public.tenant_role_permission (role_id, permission_key) "  # sql-ok: Literal aus dieser Migration
        f"SELECT r.id, {_quote(NEW_PERMISSION)} FROM public.tenant_role r "
        "WHERE r.system_key IN ('writer', 'president') ON CONFLICT DO NOTHING"
    )
    op.execute(_seed_function(SYSTEM_ROLES))


def _cycle_year(day: date, reset_month: int, reset_day: int) -> int:
    """Wie app/core/cycle_utils.get_cycle_year (hier eingefroren: Migrationen importieren keinen App-Code)."""

    def boundary(year: int) -> date:
        last = calendar.monthrange(year, reset_month)[1]
        return date(year, reset_month, min(reset_day, last))

    this_year = boundary(day.year)
    start = (boundary(day.year - 1) if day <= this_year else this_year) + timedelta(days=1)
    return start.year


def _create_event(conn, *, tenant_id: int, day: date, title: str, tag: str | None, classification: int, category: int) -> int:
    event_id = conn.execute(sa.text(
        "INSERT INTO public.event (tenant_id, event_date, event_category_id, title, tag, participant_count, classification) "
        "VALUES (:t, :d, :c, :title, :tag, 0, :cl) RETURNING id"
    ), {"t": tenant_id, "d": day, "c": category, "title": title, "tag": tag, "cl": classification}).scalar_one()
    for config_id, month, reset in conn.execute(sa.text(
        "SELECT id, reset_month, reset_day FROM public.cycle_config WHERE tenant_id = :t"
    ), {"t": tenant_id}):
        conn.execute(sa.text(
            "INSERT INTO public.event_cycle (event_id, cycle_config_id, cycle_year) VALUES (:e, :c, :y) ON CONFLICT DO NOTHING"
        ), {"e": event_id, "c": config_id, "y": _cycle_year(day, month, reset)})
    return event_id


def _bind_protocols(conn) -> None:
    category = conn.execute(sa.text("SELECT id FROM public.event_category WHERE code = 'group_session'")).scalar_one()
    # Termin eines fremden Mandanten (nur bei beschädigten Daten möglich) gilt als «kein Termin»
    conn.execute(sa.text(
        "UPDATE public.protocol p SET event_id = NULL FROM public.event e WHERE e.id = p.event_id AND e.tenant_id <> p.tenant_id"
    ))
    missing = conn.execute(sa.text(
        "SELECT p.id, p.tenant_id, p.protocol_date, coalesce(nullif(btrim(p.title), ''), t.name) AS title, p.classification, "
        "       (SELECT e.tag FROM public.event e WHERE e.id = coalesce(t.next_event_id, t.last_event_id) AND e.tenant_id = p.tenant_id) AS tag "
        "FROM public.protocol p JOIN public.template t ON t.id = p.template_id WHERE p.event_id IS NULL ORDER BY p.id"
    )).all()
    for row in missing:
        event_id = _create_event(
            conn, tenant_id=row.tenant_id, day=row.protocol_date, title=row.title or "Sitzung", tag=row.tag,
            classification=row.classification, category=category,
        )
        conn.execute(sa.text("UPDATE public.protocol SET event_id = :e WHERE id = :p"), {"e": event_id, "p": row.id})
    duplicates = conn.execute(sa.text(
        "SELECT x.id, x.tenant_id, x.protocol_date, x.title, x.classification, e.tag FROM ("
        "  SELECT p.*, row_number() OVER (PARTITION BY p.event_id, p.template_id ORDER BY p.id) AS rn FROM public.protocol p"
        ") x JOIN public.event e ON e.id = x.event_id WHERE x.rn > 1 ORDER BY x.id"
    )).all()
    for row in duplicates:
        event_id = _create_event(
            conn, tenant_id=row.tenant_id, day=row.protocol_date, title=(row.title or "").strip() or "Sitzung", tag=row.tag,
            classification=row.classification, category=category,
        )
        conn.execute(sa.text("UPDATE public.protocol SET event_id = :e WHERE id = :p"), {"e": event_id, "p": row.id})


def _constrain_protocols() -> None:
    op.execute(f"SET CONSTRAINTS {_PROTOCOL_DEFERRED} IMMEDIATE")  # sql-ok: fester Triggername
    op.execute(
        "ALTER TABLE public.protocol DROP CONSTRAINT IF EXISTS protocol_event_id_fkey, "
        "ALTER COLUMN event_id SET NOT NULL, "
        "ADD CONSTRAINT fk_protocol_event FOREIGN KEY (tenant_id, event_id) REFERENCES event (tenant_id, id)"
    )
    op.execute("CREATE UNIQUE INDEX uq_protocol_event_template ON public.protocol (event_id, template_id)")
    op.execute(f"SET CONSTRAINTS {_PROTOCOL_DEFERRED} DEFERRED")  # sql-ok: fester Triggername


def _config(value):
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return {}
    return value if isinstance(value, dict) else {}


def _status(value) -> str | None:
    return value if isinstance(value, str) and value in _STATUSES else None


def _merge(target: dict, key, name: str, participant_id: int | None, status: str | None) -> None:
    """Erster Eintrag gewinnt; ein späterer ergänzt nur einen fehlenden Status."""
    current = target.get(key)
    if current is None:
        target[key] = {"participant_id": participant_id, "name": name, "status": status}
    elif current["status"] is None and status is not None:
        current["status"] = status


def _matrix_columns(config: dict) -> list[tuple[int | None, list[list]]]:
    """Je Matrix-Spalte: (Termin-ID aus den Terminzeilen, Listen eingebetteter Anwesenheitseinträge)."""
    rows = [row for row in config.get("rows") or [] if isinstance(row, dict)]
    result = []
    for column in config.get("columns") or []:
        if not isinstance(column, dict):
            continue
        cells = column.get("row_values") if isinstance(column.get("row_values"), dict) else column.get("values")
        cells = cells if isinstance(cells, dict) else {}
        event_ids: set = set()
        embedded: list[list] = []
        for row in rows:
            cell = cells.get(str(row.get("id") or ""))
            if not isinstance(cell, dict):
                continue
            if str(row.get("row_type") or "") == "event" and cell.get("event_id") is not None:
                event_ids.add(cell.get("event_id"))
            block = cell.get("embedded_block")
            if isinstance(block, dict) and str(block.get("element_type_id")) == "9":
                entries = _config(block.get("configuration_snapshot_json")).get("attendance_entries")
                if isinstance(entries, list):
                    embedded.append(entries)
        if embedded:
            result.append((next(iter(event_ids)) if len(event_ids) == 1 else None, embedded))
    return result


def _backfill_attendance(conn) -> None:
    types = dict(conn.execute(sa.text("SELECT code, id FROM public.element_type WHERE code IN ('attendance', 'matrix')")).all())
    attendance_type, matrix_type = types.get("attendance"), types.get("matrix")
    if attendance_type is None:
        return
    people: dict[int, set[int]] = {}
    public_ids: dict[int, dict[str, int]] = {}

    def person(tenant_id: int, raw) -> int | None:
        if tenant_id not in people:
            rows = conn.execute(sa.text("SELECT id, public_id FROM public.app_user WHERE tenant_id = :t"), {"t": tenant_id}).all()
            people[tenant_id] = {row.id for row in rows}
            public_ids[tenant_id] = {str(row.public_id): row.id for row in rows}
        if isinstance(raw, int) and not isinstance(raw, bool):
            return raw if raw in people[tenant_id] else None
        if isinstance(raw, str):
            if raw.isdigit():
                return int(raw) if int(raw) in people[tenant_id] else None
            try:
                return public_ids[tenant_id].get(str(uuid.UUID(raw)))
            except ValueError:
                return None
        return None

    events: dict[int, dict] = {}
    rows = conn.execute(sa.text(
        "SELECT p.tenant_id, p.event_id, p.status, b.element_type_id, b.configuration_snapshot_json AS config "
        "FROM public.protocol p "
        "JOIN public.protocol_element e ON e.protocol_id = p.id "
        "JOIN public.protocol_element_block b ON b.protocol_element_id = e.id "
        "WHERE b.element_type_id = ANY(:types) "
        "ORDER BY p.id, e.sort_index, b.sort_index, b.id"
    ), {"types": [t for t in (attendance_type, matrix_type) if t is not None]}).all()
    for row in rows:
        config = _config(row.config)
        done = row.status in _DONE
        if row.element_type_id == attendance_type:
            sources = [(row.event_id, [config.get("attendance_entries")], True)]
        else:
            sources = [(event_id, lists, False) for event_id, lists in _matrix_columns(config)]
        for raw_event, lists, from_protocol in sources:
            event_id = raw_event
            if not from_protocol:
                event_id = conn.execute(sa.text(
                    "SELECT id FROM public.event WHERE id = :e AND tenant_id = :t"
                ), {"e": raw_event if isinstance(raw_event, int) else -1, "t": row.tenant_id}).scalar()
            if event_id is None:
                continue
            bucket = events.setdefault(event_id, {"tenant": row.tenant_id, "entries": {}, "protocol": False})
            bucket["protocol"] = bucket["protocol"] or from_protocol
            for entries in lists:
                for entry in entries if isinstance(entries, list) else []:
                    if not isinstance(entry, dict):
                        continue
                    name = entry.get("participant_name")
                    name = (name if isinstance(name, str) and name.strip() else "Unbekannt")[:300]
                    participant_id = person(row.tenant_id, entry.get("participant_id"))
                    status = _status(entry.get("status"))
                    if status == "absent" and not done:
                        status = None  # Startwert offener Protokolle = «offen»
                    _merge(bucket["entries"], participant_id if participant_id is not None else f"name:{name}", name, participant_id, status)
    for event_id, bucket in events.items():
        conn.execute(sa.text("UPDATE public.event SET attendance_enabled = true WHERE id = :e"), {"e": event_id})
        for item in bucket["entries"].values():
            conn.execute(sa.text(
                "INSERT INTO public.event_attendance (tenant_id, event_id, participant_id, participant_name_snapshot, status, status_at) "
                "VALUES (:t, :e, :p, :n, :s, CASE WHEN CAST(:s AS text) IS NULL THEN NULL ELSE now() END) "
                "ON CONFLICT DO NOTHING"
            ), {"t": bucket["tenant"], "e": event_id, "p": item["participant_id"], "n": item["name"], "s": item["status"]})
    # Termine, deren Protokolle alle abgeschlossen sind: Anwesenheit abgeschlossen (eingefroren)
    conn.execute(sa.text(
        "UPDATE public.event e SET attendance_closed_at = now() WHERE e.attendance_enabled "
        "AND EXISTS (SELECT 1 FROM public.protocol p WHERE p.event_id = e.id) "
        "AND NOT EXISTS (SELECT 1 FROM public.protocol p WHERE p.event_id = e.id AND p.status <> 'abgeschlossen')"
    ))


def upgrade() -> None:
    conn = op.get_bind()
    _schema()
    _bind_protocols(conn)
    _constrain_protocols()
    _backfill_attendance(conn)


def downgrade() -> None:
    op.execute(_seed_function(PREVIOUS_SYSTEM_ROLES))
    op.execute(f"DELETE FROM tenant_role_permission WHERE permission_key = {_quote(NEW_PERMISSION)}")  # sql-ok: Literal
    op.execute(f"DELETE FROM permission WHERE key = {_quote(NEW_PERMISSION)}")  # sql-ok: Literal
    op.execute("DROP TRIGGER IF EXISTS trg_protocol_ensure_event ON public.protocol")
    op.execute("DROP FUNCTION IF EXISTS public.hocx_protocol_ensure_event()")
    op.execute(f"SET CONSTRAINTS {_PROTOCOL_DEFERRED} IMMEDIATE")  # sql-ok: fester Triggername
    op.execute("DROP INDEX IF EXISTS public.uq_protocol_event_template")
    op.execute(
        "ALTER TABLE public.protocol DROP CONSTRAINT IF EXISTS fk_protocol_event, ALTER COLUMN event_id DROP NOT NULL, "
        "ADD CONSTRAINT protocol_event_id_fkey FOREIGN KEY (event_id) REFERENCES public.event(id) ON DELETE SET NULL"
    )
    op.execute(f"SET CONSTRAINTS {_PROTOCOL_DEFERRED} DEFERRED")  # sql-ok: fester Triggername
    op.execute("DROP TABLE IF EXISTS event_attendance_reason")
    op.execute("DROP TABLE IF EXISTS event_attendance")
    op.execute("ALTER TABLE public.tenant DROP COLUMN IF EXISTS attendance_list_visible_to_invited")
    op.execute(
        "ALTER TABLE public.template DROP COLUMN IF EXISTS attendance_enabled_default, "
        "DROP COLUMN IF EXISTS default_invitation_circle_id, DROP COLUMN IF EXISTS rsvp_deadline_hours"
    )
    op.execute(
        "ALTER TABLE public.event DROP COLUMN IF EXISTS attendance_enabled, DROP COLUMN IF EXISTS invitation_circle_id, "
        "DROP COLUMN IF EXISTS rsvp_deadline_hours, DROP COLUMN IF EXISTS attendance_closed_at, "
        "DROP COLUMN IF EXISTS attendance_closed_by, DROP CONSTRAINT IF EXISTS uq_event_tenant_id"
    )
