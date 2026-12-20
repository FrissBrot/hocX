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
Compiler und Bindungen beim Export mit dem exportierenden Benutzer (context.BuildContext). Seit
1.14 gilt «alles oder nichts»: fehlt ein Datenrecht, das der Inhalt braucht, entsteht kein
Dokument, sondern eine 403-Antwort mit den fehlenden Rechten (missing_access_detail).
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
        # Adresse, Telefon, Geburtsdatum (1.18, P9): wie die Kontaktdaten-API. Der zweite Faktor
        # wird über die Stufe erzwungen (contact_details ist «vertraulich», level_missing verlangt MFA).
        "contact_details": user.can(P.PARTICIPANTS_CONTACT_DETAILS),
        "roles": user.can(P.PARTICIPANTS_MANAGE) or user.can(P.ACCESS_MANAGE),
        "finance": user.can(P.FINANCES_READ),
        "files": drafts or user.can(P.FILES_READ),
        "photos": drafts or user.can(P.PHOTOS_READ),
        # Pendenzen ohne Protokoll anderer Personen (1.14, todo_visibility): nur mit «Alle Pendenzen sehen»
        "todos": user.can(P.TODOS_READ_ALL),
        # Security-Review 10.12.2026 HIGH-1: was beim Erstellen fehlen würde, fehlt auch beim Lesen
        "people_all": user.can(P.REPORTS_PERSONAL),
        "fines_all": user.can(P.REPORTS_PERSONAL),
        "drafts": drafts,
        "lists": user.can(P.MEETINGS_EDIT),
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


# Sicht eines Exports (options_json.view). Seit 1.14 gibt es nur noch die volle Sicht: wer einen
# Export erstellt, hat alle Datenrechte, die sein Inhalt braucht («alles oder nichts»). Exporte
# mit einer persönlichen Sicht («user:<id>»), eingeschränkte Fassungen (options_json.restricted)
# und persönliche PDFs (options_json.personal) aus früheren Versionen werden nie mehr ausgeliefert
# (is_legacy_variant, Altbestand) und laufen über die Aufbewahrungsfrist bzw. das nächste PDF
# desselben Protokolls aus.
FULL_VIEW = "full"


def is_legacy_variant(options: dict | None, *, protocol_related: bool) -> bool:
    """Eingeschränkte bzw. persönliche Fassung aus der Zeit vor 1.14: nie mehr ausliefern."""
    options = options or {}
    if options.get("personal") or options.get("restricted"):
        return True
    return protocol_related and options.get("view") not in (None, FULL_VIEW)


# Nutzerentscheid 1.12.2 / 10.12.2026: ein abgeschlossenes Protokoll sehen alle Leser vollständig,
# auch als PDF - dasselbe gespeicherte PDF für alle (Bussen, Finanzen, Anwesenheit, Bilder des
# Protokolls). Was nicht zum Protokoll gehört und nur eine eigene Vorlage hineinbringen kann
# (Kontaktdaten und Rollen der Mitglieder, Bilder ohne Protokollbezug, Pendenzen ohne Protokoll,
# mandantenweite Personen-/Finanzdaten), bleibt an die eigenen Rechte gebunden.
CLOSED_PROTOCOL_GUARDED_TAGS = frozenset({"contacts", "contact_details", "roles", "files", "photos", "todos", "people_all", "fines_all", "drafts", "lists"})


# Lesekreis ersetzt das Leserecht im PDF (K3, Entscheid «wer im Lesekreis ist, sieht das ganze
# Protokoll inkl. PDF»): Mitglieder des Kreises lesen das finale PDF auch ohne die Rechte für die
# Inhalte, die zum Protokoll selbst gehören (Bilder, Ablage-Dateien und Listen des Protokolls).
# Was nicht zum Protokoll gehört (Kontaktdaten, Rollen, Pendenzen ohne Protokoll, Daten über alle
# Personen, Entwürfe, mandantenweite Finanz-/Personendaten), bleibt an die eigenen Rechte gebunden.
CIRCLE_RELEASED_TAGS = frozenset({"files", "photos", "lists"})


def may_read_final_protocol_pdf(user: CurrentUser, options: dict | None, *, circle_member: bool | None = None) -> bool:
    """Das (eine) PDF eines abgeschlossenen, für ``user`` lesbaren Protokolls.

    «Lesbar» prüft der Aufrufer (AccessService.closed_protocol_export -> can_read_protocol): Lesekreis
    (K2) und Stufe (K3) sind dort schon enthalten. ``circle_member`` (AccessService.
    reading_circle_membership): True = das Protokoll hat einen Lesekreis und die Person ist Mitglied -
    dann ersetzt der Kreis das Leserecht für die Inhalte des Protokolls (CIRCLE_RELEASED_TAGS)."""
    options = options or {}
    if is_legacy_variant(options, protocol_related=True):
        return False
    if "access" not in options:
        return True
    tags = export_access_tags(options, protocol=True)
    lacking = set(lacking_export_access(user))
    if options.get("tenant_wide") and ({"writer", "finance"} & tags & lacking):
        return False
    guarded = CLOSED_PROTOCOL_GUARDED_TAGS - CIRCLE_RELEASED_TAGS if circle_member else CLOSED_PROTOCOL_GUARDED_TAGS
    return not (tags & guarded & lacking)


# Klassifizierung eines Dokuments (K3): Datenmarken, deren Inhalt «vertraulich» ist (wie Migration
# 1020 für den Bestand). Mit Protokollbezug zählen nur Daten ausserhalb des Protokolls - die Inhalte
# des Protokolls bringt dessen eigene Stufe mit (Mindeststufe aus dem Inhalt).
# «confidential_list» (1.18, P5): Liste der Stufe «vertraulich» im Dokument (providers/lists.py)
# «contact_details» (1.18, P9): Adresse, Telefon, Geburtsdatum der Personen (providers/people.py)
CONFIDENTIAL_EXPORT_TAGS = frozenset({"finance", "fines_all", "contacts", "contact_details", "roles", "people_all", "confidential_list"})
CONFIDENTIAL_PROTOCOL_EXPORT_TAGS = frozenset({"fines_all", "contacts", "contact_details", "roles", "people_all", "confidential_list"})


def document_level(tags: set[str] | frozenset[str], *, protocol_level: int | None, tenant_wide: bool = False) -> int:
    """Mindeststufe eines Dokuments: max(Stufe des Protokolls, Stufe der Datenmarken). Ohne
    Protokoll und ohne vertrauliche Marken 0 (gewählte Standardstufe «intern» gilt)."""
    from app.services.content_access import CONFIDENTIAL, PUBLIC

    if protocol_level is None:
        marks = CONFIDENTIAL if set(tags) & CONFIDENTIAL_EXPORT_TAGS else PUBLIC
        return marks
    # Mandantenweite Finanzdaten wie ohne Protokoll «vertraulich»; Personendaten («writer») sind es
    # auch ohne Protokoll nicht (nur Kontaktdaten, Rollen, Daten über alle Personen)
    confidential = set(tags) & CONFIDENTIAL_PROTOCOL_EXPORT_TAGS or (tenant_wide and "finance" in tags)
    return max(protocol_level, CONFIDENTIAL if confidential else PUBLIC)


def level_missing(user: CurrentUser, level: int) -> str | None:
    """Fehlt die Clearance für ein Dokument dieser Stufe? «classification_mfa»: die Rolle reicht,
    die Sitzung hat aber keinen MFA-Nachweis; «classification»: die Rolle reicht nicht."""
    from app.services.content_access import clearance_for

    clearance = clearance_for(user, "app")
    if level <= clearance.max_level:
        return None
    return "classification_mfa" if clearance.mfa_missing and level <= clearance.role_level else "classification"


def may_read_draft_protocol_pdf(user: CurrentUser, options: dict | None) -> bool:
    """PDF eines offenen Protokolls (Entwurf) bzw. aus der Entwurfszeit: nur wer das Protokoll
    bearbeiten darf (meetings.edit; lesen prüft der Aufrufer) und die Datenrechte des Inhalts hat."""
    if is_legacy_variant(options, protocol_related=True) or not user.can(P.MEETINGS_EDIT):
        return False
    # Ohne protocol=True: Altbestand vor Version 3 zählt als «todos» - eigene Protokollvorlagen
    # konnten unmarkiert Pendenzen ohne Protokoll enthalten (Security-Review 9.12.2026, MEDIUM-1)
    return may_read_export(user, options)


def may_read_protocol_context_export(user: CurrentUser, options: dict | None, created_by: int | None) -> bool:
    """Anderer Export mit Protokollbezug (Einladung, Traktandenliste, Anwesenheit): eigene immer,
    fremde mit den Datenrechten ihres Inhalts (eine eigene Vorlage kann eine Mitgliederliste,
    Finanzdaten oder Bilder enthalten)."""
    if is_legacy_variant(options, protocol_related=True):
        return False
    if created_by is not None and created_by == user.user_id:
        return True
    # Altbestand vor Version 3 zählt als «todos» (Security-Review 9.12.2026, MEDIUM-1)
    return may_read_export(user, options)


# Datenmarken fehlender Rechte (BuildContext.note_missing) → Berechtigungen aus dem Katalog, von
# denen eine genügt. Anzeigename: documentPdf «missingAccess.permission.<key>» (wie in den Rollen).
MISSING_ACCESS_PERMISSIONS: dict[str, tuple[str, ...]] = {
    "writer": (str(P.PARTICIPANTS_MANAGE), str(P.MEETINGS_EDIT)),
    "contacts": (str(P.PARTICIPANTS_CONTACTS),),
    "contact_details": (str(P.PARTICIPANTS_CONTACT_DETAILS),),
    "roles": (str(P.PARTICIPANTS_MANAGE), str(P.ACCESS_MANAGE)),
    "finance": (str(P.FINANCES_READ),),
    "fines_all": (str(P.REPORTS_PERSONAL),),
    "people_all": (str(P.REPORTS_PERSONAL),),
    "drafts": (str(P.MEETINGS_READ_DRAFTS),),
    "todos": (str(P.TODOS_READ_ALL),),
    "files": (str(P.FILES_READ), str(P.MEETINGS_READ_DRAFTS)),
    "photos": (str(P.PHOTOS_READ), str(P.MEETINGS_READ_DRAFTS)),
    "file": (str(P.FILES_READ), str(P.PHOTOS_READ)),
    "lists": (str(P.MEETINGS_EDIT),),
    "draft_edit": (str(P.MEETINGS_EDIT),),
}


# Stufe statt Recht (K3): eigene Anzeigenamen in der «alles oder nichts»-Meldung
LEVEL_MISSING_TEXTS = {"classification": "missingAccess.classification", "classification_mfa": "missingAccess.classificationMfa"}


def missing_access_detail(language: str, missing: list, *, pdf: bool) -> dict:
    """403-Antwort für fehlende Datenrechte (1.14, «alles oder nichts»): je Recht die Berechtigungen
    aus dem Katalog (eine genügt), ihr Anzeigename und wofür sie gebraucht werden, dazu die fertige
    Meldung in der Sprache der Person."""
    from app.documents.strings import text

    grouped: dict[str, list[str]] = {}
    for entry in missing:
        blocks = grouped.setdefault(entry.tag, [])
        label = text(language, "missingAccess.draftFor") if entry.tag == "draft_edit" else entry.block
        if label and label not in blocks:
            blocks.append(label)
    items = []
    parts = []
    separator = text(language, "missingAccess.or")
    for tag, blocks in grouped.items():
        keys = MISSING_ACCESS_PERMISSIONS.get(tag, ())
        if tag in LEVEL_MISSING_TEXTS:
            labels = [text(language, LEVEL_MISSING_TEXTS[tag])]
        else:
            labels = [text(language, f"missingAccess.permission.{key.replace('.', '_')}") for key in keys] or [text(language, "missingAccess.unknownPermission")]
        permission = separator.join(labels)
        items.append({"tag": tag, "permissions": list(keys), "labels": labels, "for": blocks})
        parts.append(text(language, "missingAccess.item", permission=permission, **{"for": ", ".join(blocks)}) if blocks else permission)
    kind = "Pdf" if pdf else "Export"
    count = "One" if len(items) == 1 else "Other"
    message = text(language, f"missingAccess.message{kind}{count}", items="; ".join(parts))
    if "draft_edit" in grouped:
        message = f"{message} {text(language, 'missingAccess.draftHint')}"
    if grouped.keys() & LEVEL_MISSING_TEXTS.keys():
        message = f"{message} {text(language, 'missingAccess.classificationHint')}"
    return {"code": "documentAccessMissing", "message": message, "missing": items}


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
