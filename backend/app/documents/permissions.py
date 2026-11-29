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
# Altbestand ohne Angabe zählt als diese beiden (Stand vor «files»/«photos», wie bisher lesbar).
EXPORT_ACCESS_TAGS = ("writer", "finance")


def lacking_export_access(user: CurrentUser) -> list[str]:
    """Welche Datenrechte dem Konto für fremde Exporte fehlen. «writer»-Dokumente können
    Kontaktdaten enthalten (Mitgliederliste mit E-Mail), deshalb zusätzlich participants.contacts.
    Bilder aus der Ablage bzw. den Fotos (Bausteine image/image_gallery) wie die Rollenprüfung der
    Dateien: files.read bzw. photos.read."""
    lacking: list[str] = []
    if not (sees_personal_data(user) and user.can(P.PARTICIPANTS_CONTACTS)):
        lacking.append("writer")
    if not user.can(P.FINANCES_READ):
        lacking.append("finance")
    if not user.can(P.FILES_READ):
        lacking.append("files")
    if not user.can(P.PHOTOS_READ):
        lacking.append("photos")
    return lacking


def may_read_export(user: CurrentUser, access: object) -> bool:
    """Darf ``user`` einen fremden Export ohne Protokollbezug lesen, dessen Inhalt die Datenrechte
    ``access`` verlangte? Ohne gespeicherte Angabe (Exporte vor dieser Regel) zählen
    EXPORT_ACCESS_TAGS."""
    needed = set(access) if isinstance(access, list) else set(EXPORT_ACCESS_TAGS)
    return not needed.intersection(lacking_export_access(user))


def may_read_protocol_export(user: CurrentUser, options: dict | None, created_by: int | None) -> bool:
    """Fremder Export MIT Protokollbezug (Protokoll, Einladung, Traktandenliste, Anwesenheit):
    zusätzlich zur Sicht (protocol_export_view_allows) die gespeicherten Datenrechte - eine eigene
    Vorlage kann eine Mitgliederliste, Finanzdaten oder Bilder enthalten. Eigene Exporte immer;
    Altbestand ohne Angabe bleibt lesbar wie bisher (die Sicht regelte ihn schon)."""
    if created_by is not None and created_by == user.user_id:
        return True
    access = (options or {}).get("access")
    return access is None or may_read_export(user, access)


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
