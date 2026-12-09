"""Rechte des Document Studio - abgebildet auf die zentralen Berechtigungen (RBAC,
core/permissions.py), keine eigene Berechtigungsarchitektur.

| Fähigkeit              | Berechtigung            | Prüfung                 |
|------------------------|-------------------------|-------------------------|
| Dokumente exportieren  | meetings.read           | ``require_export``      |
| Vorlagen ansehen       | meetings.read           | ``require_view``        |
| Vorlagen bearbeiten    | templates.edit          | ``require_edit``        |
| Eigene Vorlagen/Bausteine gestalten | templates.edit + Feature document_designer | ``require_design`` |
| Vorlagen veröffentlichen, archivieren, zuweisen | settings.manage | ``require_publish`` |
| Corporate Design (Brand Studio, Assets) verwalten | settings.manage | ``require_brand`` |
| Systemvorlagen verwalten | Plattform-Admin (Adminportal) | admin_security    |

Datenrechte (Mitgliederdaten, Finanzen, Protokoll-Leserecht eingeschränkter Leser) prüfen
Compiler und Bindungen beim Export mit dem exportierenden Benutzer (context.BuildContext).
"""
from __future__ import annotations

from app.core.features_generated import F
from app.core.permissions import P
from app.core.security import CurrentUser, require_feature, require_permission


def require_export(user: CurrentUser) -> CurrentUser:
    return require_permission(user, P.MEETINGS_READ)


def require_view(user: CurrentUser) -> CurrentUser:
    return require_permission(user, P.MEETINGS_READ)


def require_edit(user: CurrentUser) -> CurrentUser:
    return require_permission(user, P.TEMPLATES_EDIT)


def require_design(user: CurrentUser) -> CurrentUser:
    """Eigene Vorlagen und Bausteine anlegen, gestalten, veröffentlichen (Abo-Feature; nach einem
    Downgrade bleiben bestehende Vorlagen nutzbar, nur Änderungen sind gesperrt)."""
    require_edit(user)
    return require_feature(user, F.DOCUMENT_DESIGNER, write=True)


def require_publish(user: CurrentUser) -> CurrentUser:
    return require_permission(user, P.SETTINGS_MANAGE)


def require_brand(user: CurrentUser) -> CurrentUser:
    return require_permission(user, P.SETTINGS_MANAGE)


def sees_personal_data(user: CurrentUser) -> bool:
    """Personendaten (Mitgliederlisten, Anwesenheitslisten, Ein-/Austritte, Listen) in Dokumenten:
    Teilnehmerpflege oder Protokollführung - bisher Rolle writer/admin (Katalog-Zugriff "writer")."""
    return user.can(P.PARTICIPANTS_MANAGE) or user.can(P.MEETINGS_EDIT)


# Datenrechte eines Exports (BuildContext.used_access, gespeichert in options_json.access).
# Ab Version 2 (options_json.access_version) steht «contacts» nur, wenn das Dokument wirklich
# E-Mail-Adressen enthält; davor schloss «writer» die Kontaktdaten ein. Ab Version 3 (1.14) steht
# «todos», wenn das Dokument Pendenzen ohne Protokoll enthält (providers.todos.mark_todo_rows_used,
# Statistik); ältere Exporte OHNE Protokollbezug zählen, als enthielten sie welche (vor 1.14 nicht
# markiert). Altbestand ganz ohne Angabe zählt als EXPORT_ACCESS_TAGS (Stand vor
# «files»/«photos»/«roles», wie bisher lesbar), ohne Protokollbezug zusätzlich «todos».
EXPORT_ACCESS_VERSION = 3
CONTACTS_ACCESS_VERSIONS = (2, 3)
TODOS_ACCESS_VERSION = 3
EXPORT_ACCESS_TAGS = ("writer", "contacts", "finance")


def lacking_export_access(user: CurrentUser) -> list[str]:
    """Welche Datenrechte dem Konto für fremde Exporte fehlen - je Marke dieselbe Regel wie beim
    Erzeugen bzw. wie die Daten-API: Personendaten (sees_personal_data), E-Mail-Adressen
    (participants.contacts), Rollen (participants.manage/access.manage), Finanzen, Bilder aus
    Ablage bzw. Fotos wie die Einbettungsregel der Dateien (files.read bzw. photos.read oder
    meetings.read_drafts)."""
    drafts = user.can(P.MEETINGS_READ_DRAFTS)
    checks = {
        "writer": sees_personal_data(user),
        "contacts": user.can(P.PARTICIPANTS_CONTACTS),
        "roles": user.can(P.PARTICIPANTS_MANAGE) or user.can(P.ACCESS_MANAGE),
        "finance": user.can(P.FINANCES_READ),
        "files": drafts or user.can(P.FILES_READ),
        "photos": drafts or user.can(P.PHOTOS_READ),
        # Pendenzen ohne Protokoll anderer Personen (1.14, todo_visibility): nur mit «Alle Pendenzen sehen»
        "todos": user.can(P.TODOS_READ_ALL),
    }
    return [tag for tag, allowed in checks.items() if not allowed]


def export_access_tags(options: dict | None, *, protocol: bool = False) -> set[str]:
    """Verlangte Datenrechte eines gespeicherten Exports, Altbestand eingerechnet. ``protocol``:
    Export mit Protokollbezug - dort gilt Altbestand vor Version 3 nicht als Pendenzen-Export
    (Protokoll-PDFs enthalten die Pendenzen des Protokolls, dafür gilt die Protokoll-Sicht)."""
    options = options or {}
    access = options.get("access")
    version = options.get("access_version")
    tags = set(access) if isinstance(access, list) else set(EXPORT_ACCESS_TAGS)
    if "writer" in tags and version not in CONTACTS_ACCESS_VERSIONS:
        tags.add("contacts")  # vor Version 2: «writer» konnte E-Mail-Adressen enthalten
    if not protocol and (version != TODOS_ACCESS_VERSION or not isinstance(access, list)):
        tags.add("todos")  # vor Version 3 (1.14): Pendenzen ohne Protokoll nicht markiert
    return tags


def may_read_export(user: CurrentUser, options: dict | None, *, protocol: bool = False) -> bool:
    """Darf ``user`` einen fremden Export lesen, dessen Inhalt die Datenrechte in ``options``
    (options_json) verlangte? Ohne Protokollbezug ist das die ganze Inhaltsprüfung: z. B. verlangt
    nur ein Export, der Pendenzen ohne Protokoll enthält, «Alle Pendenzen sehen» (Nutzerentscheid
    9.12.2026)."""
    return not export_access_tags(options, protocol=protocol).intersection(lacking_export_access(user))


def may_read_protocol_export(user: CurrentUser, options: dict | None, created_by: int | None) -> bool:
    """Fremder Export MIT Protokollbezug (Protokoll, Einladung, Traktandenliste, Anwesenheit):
    zusätzlich zur Sicht (protocol_export_view_allows) die gespeicherten Datenrechte - eine eigene
    Vorlage kann eine Mitgliederliste, Finanzdaten oder Bilder enthalten. Eigene Exporte immer;
    Altbestand ohne Angabe bleibt lesbar wie bisher (die Sicht regelte ihn schon)."""
    if created_by is not None and created_by == user.user_id:
        return True
    own_view = (options or {}).get("view") == f"user:{user.user_id}"
    if own_view or "todos" not in lacking_export_access(user):
        # Eigene Sicht (document_view_key: enthält nur, was diese Person sieht) bzw. mit «Alle
        # Pendenzen sehen»: Altbestand ohne Angabe wie bisher, sonst die gespeicherten Marken
        return "access" not in (options or {}) or may_read_export(user, options, protocol=True)
    if "access" not in (options or {}):
        # Altbestand: wie bisher lesbar, ausser ohne «Alle Pendenzen sehen» - eine eigene
        # Protokollvorlage konnte vor 1.14 unmarkiert Pendenzen ohne Protokoll enthalten
        return "todos" not in lacking_export_access(user)
    # Vor Version 3 zählt auch hier «todos» (Security-Review 9.12.2026, MEDIUM-1); das finale PDF
    # eines abgeschlossenen Protokolls prüft may_read_closed_protocol_export
    return may_read_export(user, options)


# Nutzerentscheid 1.12.2: ein abgeschlossenes Protokoll sehen alle Leser vollständig (Bussen,
# Finanzen, Anwesenheit, Bilder). Nur Kontaktdaten und Rollen der Mitglieder gehören nicht zum
# Protokollinhalt und bleiben an die eigenen Rechte gebunden.
# «files»/«photos»: Bilder ohne Protokollbezug; «tenant_wide»: mandantenweite Personen- bzw.
# Finanzdaten (Mitgliederlisten, Statistik), die nicht zum Protokoll selbst gehören (Security-Review)
# «todos»: Pendenzen ohne Protokoll (gehören nicht zum Protokollinhalt, 1.14)
CLOSED_PROTOCOL_GUARDED_TAGS = frozenset({"contacts", "roles", "files", "photos", "todos"})


def may_read_closed_protocol_export(user: CurrentUser, options: dict | None, created_by: int | None) -> bool:
    """Fremdes PDF eines abgeschlossenen, für ``user`` lesbaren Protokolls: lesbar, ausser es
    enthält Kontaktdaten oder Rollen ohne das passende Recht. Das persönliche PDF einer anderen
    Person nie."""
    options = options or {}
    if created_by is not None and created_by == user.user_id:
        return True
    if options.get("personal"):
        return False
    if "access" not in options:
        return True
    tags = export_access_tags(options, protocol=True)
    # Mandantenweite Daten (options_json.tenant_wide) brauchen dieselben Rechte wie ohne Protokollbezug
    lacking = set(lacking_export_access(user))
    if options.get("tenant_wide") and ({"writer", "finance"} & tags & lacking):
        return False
    return not (tags & CLOSED_PROTOCOL_GUARDED_TAGS & lacking)


def capabilities(user: CurrentUser) -> dict[str, bool]:
    reads = user.can(P.MEETINGS_READ)
    return {
        "export": reads,
        "view_templates": reads,
        # Eigene Vorlagen gestalten: Berechtigung und Abo-Feature document_designer
        # (permissions/features.json); ohne Feature ist das Studio nur zum Ansehen und Exportieren
        "edit_templates": user.can(P.TEMPLATES_EDIT) and user.has_feature(F.DOCUMENT_DESIGNER),
        "publish_templates": user.can(P.SETTINGS_MANAGE),
        "manage_brand": user.can(P.SETTINGS_MANAGE),
        "finance_data": user.can(P.FINANCES_READ),
        "personal_data": sees_personal_data(user),
    }
