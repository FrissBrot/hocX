"""Profil aus Listen, Zuweisungs-Journal und System-Liste «Funktionen» (hocX 1.17, P3).

Konzept ``personen-listen-KONZEPT-v2`` Abschnitte 2 und 3, Entscheide R1, R2, R4, R6.

Schema:

- ``list_definition.show_in_profile`` (ab Werk aus, Entscheid R2: der Bestand erscheint nach dem
  Update nirgends), ``profile_label`` (Bezeichnung im Profil, z. B. «Kommission»),
  ``profile_config`` (``{"person_columns": [Spalten-Keys], "since_column": Spalten-Key}``: welche
  Personenspalten fürs Profil zählen, welche Datumsspalte die Rolle «gültig seit» hat; Keys statt
  IDs, damit Klon und Import ohne Umschreiben gelten) und ``system_key`` (``'function'`` =
  Funktions-Liste, eindeutig je Mandant, immer im Profil und aktiv - Prüfung auch in der Datenbank).
- ``list_assignment`` (Zuweisungs-Journal, Entscheid R1): je Eintrag, Personenspalte und Person eine
  Zeile mit ``valid_from``/``valid_to`` (leer = läuft bzw. «seit unbekannt») und der Bezeichnung des
  Eintrags (``label_text``), damit gelöschte oder umbenannte Einträge lesbar bleiben. Abgeleitet
  (services/list_profile_service.py), nie von Hand bearbeitet. Fremdschlüssel über
  ``(tenant_id, list_definition_id)`` und ``(tenant_id, user_id)``: Löschen der Liste oder der Person
  löscht ihr Journal; Löschen des Eintrags lässt die Zeilen stehen (``list_entry_id`` NULL).
  RLS ``tenant_isolation``; kein GRANT für Connector, Abgabebox und Foto-Dienst.

Daten: Jede bestehende Organisation bekommt die leere System-Liste «Funktionen» (Name in der
Sprache der Organisation; gibt es den Namen schon, «Funktionen (Profil)») mit den Spalten Funktion
(Text, Pflicht, Bezeichnung), Personen (Personen, Verantwortliche, zählt fürs Profil), Gremium
(Auswahl ohne Optionen) und Seit (Datum, «gültig seit»). Neue Organisationen bekommen sie über
``list_profile_service.ensure_function_list``. Bestehende Listen bleiben unverändert (Profil aus).

Rückbau: Journal und Spalten entfallen; leere System-Listen ohne Kreis-Bindung werden gelöscht,
gefüllte bleiben als gewöhnliche Listen stehen.

Revision ID: 1520_list_profile
Revises: 1610_protocol_search_doc
Create Date: 2026-12-14
"""

import sqlalchemy as sa  # noqa: F401
from alembic import op

revision = "1520_list_profile"
down_revision = "1610_protocol_search_doc"
branch_labels = None
depends_on = None

SCOPE = "(SELECT public.hocx_rls_tenant())"
BASE = f"({SCOPE} IS NULL OR tenant_id = {SCOPE})"

# Texte der System-Liste je Sprache (Stand dieser Migration; services/list_profile_service.py führt
# dieselben für neue Organisationen): Liste, Zusatz bei Namensgleichheit, Profil-Bezeichnung, Spalten
TEXTS = {
    "de": ("Funktionen", "Profil", "Funktion", "Funktion", "Personen", "Gremium", "Seit"),
    "fr": ("Fonctions", "profil", "Fonction", "Fonction", "Personnes", "Organe", "Depuis"),
    "it": ("Funzioni", "profilo", "Funzione", "Funzione", "Persone", "Organo", "Dal"),
    "en": ("Functions", "profile", "Function", "Function", "People", "Body", "Since"),
}


def _texts_sql() -> str:
    def q(value: str) -> str:
        return "'" + value.replace("'", "''") + "'"

    return ", ".join(f"({q(lang)}, {', '.join(q(v) for v in values)})" for lang, values in TEXTS.items())


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE public.list_definition
            ADD COLUMN show_in_profile boolean NOT NULL DEFAULT false,
            ADD COLUMN profile_label text,
            ADD COLUMN profile_config jsonb NOT NULL DEFAULT '{}'::jsonb,
            ADD COLUMN system_key text,
            ADD CONSTRAINT ck_list_definition_profile_label CHECK (profile_label IS NULL OR char_length(profile_label) BETWEEN 1 AND 60),
            ADD CONSTRAINT ck_list_definition_profile_config CHECK (jsonb_typeof(profile_config) = 'object' AND pg_column_size(profile_config) < 4096),
            ADD CONSTRAINT ck_list_definition_system_key CHECK (system_key IS NULL OR system_key IN ('function')),
            ADD CONSTRAINT ck_list_definition_system_profile CHECK (system_key IS NULL OR (show_in_profile AND is_active))
        """
    )
    op.execute("CREATE UNIQUE INDEX uq_list_definition_system_key ON public.list_definition (tenant_id, system_key) WHERE system_key IS NOT NULL")
    op.execute(
        """
        CREATE TABLE public.list_assignment (
            id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            tenant_id bigint NOT NULL REFERENCES tenant(id) ON DELETE CASCADE,
            list_definition_id bigint NOT NULL,
            list_entry_id bigint REFERENCES list_entry(id) ON DELETE SET NULL,
            column_key text NOT NULL,
            user_id bigint NOT NULL,
            valid_from date,
            valid_to date,
            label_text text,
            column_title text,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT fk_list_assignment_list FOREIGN KEY (tenant_id, list_definition_id)
                REFERENCES list_definition (tenant_id, id) ON DELETE CASCADE,
            CONSTRAINT fk_list_assignment_user FOREIGN KEY (tenant_id, user_id)
                REFERENCES app_user (tenant_id, id) ON DELETE CASCADE,
            CONSTRAINT ck_list_assignment_period CHECK (valid_to IS NULL OR valid_from IS NULL OR valid_to >= valid_from),
            CONSTRAINT ck_list_assignment_lengths CHECK (
                char_length(column_key) BETWEEN 1 AND 64 AND char_length(coalesce(label_text, '')) <= 500
                AND char_length(coalesce(column_title, '')) <= 200
            )
        )
        """
    )
    op.execute("CREATE INDEX idx_list_assignment_user ON public.list_assignment (tenant_id, user_id)")
    op.execute("CREATE INDEX idx_list_assignment_list ON public.list_assignment (tenant_id, list_definition_id)")
    op.execute("CREATE INDEX idx_list_assignment_running ON public.list_assignment (list_definition_id) WHERE valid_to IS NULL")
    op.execute("CREATE INDEX idx_list_assignment_entry ON public.list_assignment (list_entry_id) WHERE list_entry_id IS NOT NULL")
    op.execute(
        "CREATE UNIQUE INDEX uq_list_assignment_running ON public.list_assignment (list_entry_id, column_key, user_id) "
        "WHERE valid_to IS NULL AND list_entry_id IS NOT NULL"
    )
    op.execute(f"CREATE POLICY tenant_isolation ON public.list_assignment FOR ALL USING {BASE} WITH CHECK {BASE}")  # sql-ok: feste Policy
    op.execute("ALTER TABLE public.list_assignment ENABLE ROW LEVEL SECURITY")
    # Connector, Abgabebox und Foto-Dienst lesen das Journal nie (Konzept Abschnitt 7, Punkt 4)
    for role in ("hocx_connector", "hocx_abgabebox", "hocx_photo_worker"):
        op.execute(
            f"DO $$ BEGIN IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{role}') THEN "
            f"REVOKE ALL ON public.list_assignment FROM {role}; END IF; END $$"
        )  # sql-ok: feste Rollennamen

    # System-Liste «Funktionen» je Organisation (kein Knopf, Entscheid R4)
    op.execute(
        f"""
        DO $$
        DECLARE
            t record;
            txt record;
            list_name text;
            suffix_no int;
            def_id bigint;
            label_id bigint;
            people_id bigint;
            people_key text;
            since_key text;
        BEGIN
            FOR t IN SELECT id, default_language FROM public.tenant ORDER BY id LOOP
                IF EXISTS (SELECT 1 FROM public.list_definition WHERE tenant_id = t.id AND system_key = 'function') THEN
                    CONTINUE;
                END IF;
                SELECT * INTO txt FROM (VALUES {_texts_sql()}) AS v(lang, list_name, suffix, profile_label, c_label, c_people, c_body, c_since)
                    WHERE v.lang = COALESCE(t.default_language, 'de');
                IF NOT FOUND THEN
                    SELECT * INTO txt FROM (VALUES {_texts_sql()}) AS v(lang, list_name, suffix, profile_label, c_label, c_people, c_body, c_since)
                        WHERE v.lang = 'de';
                END IF;
                list_name := txt.list_name;
                suffix_no := 1;
                WHILE EXISTS (SELECT 1 FROM public.list_definition WHERE tenant_id = t.id AND name = list_name) LOOP
                    list_name := txt.list_name || ' (' || txt.suffix || CASE WHEN suffix_no > 1 THEN ' ' || suffix_no ELSE '' END || ')';
                    suffix_no := suffix_no + 1;
                END LOOP;
                INSERT INTO public.list_definition (tenant_id, name, is_active, show_in_profile, profile_label, system_key)
                    VALUES (t.id, list_name, TRUE, TRUE, txt.profile_label, 'function')
                    RETURNING id INTO def_id;
                INSERT INTO public.list_column (list_definition_id, title, value_type, sort_index, config_json, is_required)
                    VALUES (def_id, txt.c_label, 'text', 10, '{{}}'::jsonb, TRUE) RETURNING id INTO label_id;
                INSERT INTO public.list_column (list_definition_id, title, value_type, sort_index, config_json, is_required)
                    VALUES (def_id, txt.c_people, 'participants', 20, '{{}}'::jsonb, FALSE) RETURNING id, key INTO people_id, people_key;
                INSERT INTO public.list_column (list_definition_id, title, value_type, sort_index, config_json, is_required)
                    VALUES (def_id, txt.c_body, 'choice', 30, '{{"options": []}}'::jsonb, FALSE);
                INSERT INTO public.list_column (list_definition_id, title, value_type, sort_index, config_json, is_required)
                    VALUES (def_id, txt.c_since, 'date', 40, '{{}}'::jsonb, FALSE) RETURNING key INTO since_key;
                UPDATE public.list_definition
                    SET label_column_id = label_id, responsible_column_id = people_id,
                        profile_config = jsonb_build_object('person_columns', jsonb_build_array(people_key), 'since_column', since_key)
                    WHERE id = def_id;
            END LOOP;
        END $$
        """  # sql-ok: feste Texte aus dieser Migration
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS public.list_assignment")
    # Nur die von hier angelegten, leeren System-Listen entfernen (Name aus TEXTS, genau vier Spalten,
    # keine Einträge, keine Kreis-Bindung); eine übernommene eigene Liste bleibt als gewöhnliche Liste
    names = ", ".join("'" + values[0].replace("'", "''") + "'" for values in TEXTS.values())
    op.execute(
        f"""
        DELETE FROM public.list_definition d
        WHERE d.system_key IS NOT NULL
          AND split_part(d.name, ' (', 1) IN ({names})
          AND (SELECT count(*) FROM public.list_column c WHERE c.list_definition_id = d.id) = 4
          AND NOT EXISTS (SELECT 1 FROM public.list_entry e WHERE e.list_definition_id = d.id)
          AND NOT EXISTS (SELECT 1 FROM public.circle_source s WHERE s.list_definition_id = d.id)
        """  # sql-ok: feste Namen aus dieser Migration
    )
    op.execute("DROP INDEX IF EXISTS public.uq_list_definition_system_key")
    op.execute(
        """
        ALTER TABLE public.list_definition
            DROP CONSTRAINT IF EXISTS ck_list_definition_system_profile,
            DROP CONSTRAINT IF EXISTS ck_list_definition_system_key,
            DROP CONSTRAINT IF EXISTS ck_list_definition_profile_config,
            DROP CONSTRAINT IF EXISTS ck_list_definition_profile_label,
            DROP COLUMN IF EXISTS system_key,
            DROP COLUMN IF EXISTS profile_config,
            DROP COLUMN IF EXISTS profile_label,
            DROP COLUMN IF EXISTS show_in_profile
        """
    )
