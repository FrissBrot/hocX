"""Personen und Zugriffe für den KI-Assistenten (hocX 1.19): Stammdaten einer Person (``person_get``),
Zugriff einer Person je Bereich (``person_access``) und «wer kann …» (``access_who``) - nur lesend,
nur im Kanal ``assistant``.

Wer was sieht (wie die App):

- **Stammdaten** (Eintritt, Austritt, Mitglied ja/nein, Funktionen und Gruppen aus den Profil-Listen):
  wer die Personenseite sieht (``participants.read``, Lesenachweis). Funktionen nur aus Profil-Listen bis
  zur Stufe des Kanals («intern», ``list_profile_service.visible_rows`` mit dem gekürzten Benutzer). Rollen
  nur mit ``participants.manage`` oder ``access.manage`` (wie ``participants._overview_reads``). Nie
  Kontaktdaten, E-Mail, Geburtsdatum.
- **Zugriffe** (Rollen, Rechte je Bereich, Konto, Abo-Funktion, Einstufung): nur wer Logins und Rollen
  verwaltet (``access.manage``, Lesenachweis mit MFA-Nachweis der Sitzung) und nur für Konten, deren
  Rechte und Stufe er selbst hat (Schutzregel 1 wie «Ansehen als», ``role_service.ensure_can_manage_account``).

Personen kommen nur als Platzhalter aus dieser Frage («[Person 3]»), aufgelöst von ANON
(``person_for_label``); fremde Mandanten fallen über die Mandantenbindung (RLS) und die ausdrückliche
Bedingung ``tenant_id`` weg. Unbekannt, fremd und nicht einsehbar ergeben dieselbe Antwort (kein Orakel).
Gelesen wird unter der Rolle ``hocx_assistant``: ``app_user``, ``tenant_role``, ``tenant_role_permission``,
``user_role``, ``user_mfa_factor`` (nur ``id``/``user_id``), Profil-Listen - keine neue Freigabe nötig.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.claude_access.context import ToolContext
from app.claude_access.policy import register_verifier
from app.core.permissions import CATALOG, SCOPE_ALL, SCOPED_PERMISSIONS, P
from app.core.swiss_date import swiss_today
from app.models import AppUser, TenantRole, TenantRolePermission, UserMfaFactor, UserRole

# Bezeichnungen der Standardrollen (Anzeige; eigene Rollen tragen ihren Namen)
SYSTEM_ROLE_LABELS = {"admin": "Administrator", "president": "Präsidium", "writer": "Schreiber", "kassier": "Kassier",
                      "reader": "Leser"}
LEVEL_LABELS = {0: "öffentlich", 1: "intern", 2: "vertraulich"}
# Höchstens so viele Personen in einer «wer kann»-Liste (Rest nur als Anzahl)
WHO_LIMIT = 30


@dataclass(frozen=True)
class AreaRule:
    """Ein Bereich der App: Recht zum Sehen und zum Bearbeiten (Katalog), Abo-Funktion (``features.json``)
    Abgeleitet aus Navigation/Hilfe-Landkarte
    (``help/map.json``; Test ``test_access_areas_match_help_map``)."""

    label: str
    see: P
    edit: P
    feature: str | None
    note: str | None = None


AREAS: dict[str, AreaRule] = {
    "finanzen": AreaRule("Finanzen", P.FINANCES_READ, P.FINANCES_MANAGE, "finance",
                         "Rechte gelten für alle Finanzbücher der Organisation (keine Rechte je Buch)."),
    "buchhaltung": AreaRule("Buchhaltung (Konten, Journal, Berichte)", P.FINANCES_READ, P.FINANCES_MANAGE, "accounting",
                            "Geschäftsjahr abschliessen verlangt zusätzlich finances.close."),
    "rechnungen": AreaRule("Rechnungen und Beiträge", P.FINANCES_READ, P.FINANCES_MANAGE, "invoicing"),
    "bussen": AreaRule("Bussen", P.FINANCES_READ, P.FINES_MANAGE, "fines"),
    "geschaeftspartner": AreaRule("Geschäftspartner", P.PARTNERS_READ, P.PARTNERS_MANAGE, "business_partners"),
    "protokolle": AreaRule("Protokolle", P.MEETINGS_READ, P.MEETINGS_EDIT, None,
                           "Sehen = abgeschlossene Protokolle; Entwürfe verlangen meetings.read_drafts."),
    "pendenzen": AreaRule("Pendenzen", P.TODOS_READ_ALL, P.MEETINGS_EDIT, None,
                          "Eigene Pendenzen sieht jede Person; alle Pendenzen verlangen todos.read_all."),
    "termine": AreaRule("Termine", P.MEETINGS_READ, P.MEETINGS_EDIT, None),
    "anwesenheit": AreaRule("Anwesenheit", P.MEETINGS_READ, P.ATTENDANCE_MANAGE, None),
    "listen": AreaRule("Listen", P.MEETINGS_EDIT, P.MEETINGS_EDIT, None),
    "vorlagen": AreaRule("Sitzungsvorlagen", P.TEMPLATES_EDIT, P.TEMPLATES_EDIT, None),
    "dateien": AreaRule("Dateien", P.FILES_READ, P.FILES_MANAGE, None),
    "fotos": AreaRule("Fotos", P.PHOTOS_READ, P.PHOTOS_MANAGE, None),
    "mitglieder": AreaRule("Mitglieder", P.PARTICIPANTS_READ, P.PARTICIPANTS_MANAGE, None,
                           "Kontaktdaten verlangen participants.contacts."),
    "abgaben": AreaRule("Abgaben", P.SUBMISSIONS_READ, P.SUBMISSIONS_MANAGE, "abgabebox"),
    "projekte": AreaRule("Projekte", P.PROJECTS_READ, P.PROJECTS_MANAGE, "projects"),
    "zeiterfassung": AreaRule("Zeiterfassung (alle Zeiten)", P.TIME_READ_ALL, P.TIME_MANAGE, "time_tracking"),
    "einstellungen": AreaRule("Einstellungen der Organisation", P.SETTINGS_MANAGE, P.SETTINGS_MANAGE, None),
    "zugriff": AreaRule("Logins und Rollen", P.ACCESS_MANAGE, P.ACCESS_MANAGE, None),
    "sicherheit": AreaRule("Sicherheit und Anmeldungen", P.SECURITY_READ, P.SECURITY_READ, None),
    "verlauf": AreaRule("Verlauf (Aktivitäten)", P.ACTIVITY_READ, P.ACTIVITY_READ, None),
    "datenexport": AreaRule("Datenexport", P.DATA_EXPORT, P.DATA_EXPORT, None),
    "assistent": AreaRule("KI-Assistent (Datenfragen)", P.ASSISTANT_DATA, P.ASSISTANT_DATA, "assistant"),
}
AREA_CODES: tuple[str, ...] = tuple(AREAS)


# ── Viewer (wer fragt) ──────────────────────────────────────────────────────


def viewer(ctx: ToolContext):
    """Rechte der fragenden Person für die Schutzregel 1 (nur Kanal assistant mit Lesenachweis
    ``access.manage``); sonst None."""
    return getattr(ctx, "access_viewer", None)


def may_see_roles(ctx: ToolContext) -> bool:
    return P.PARTICIPANTS_MANAGE.value in ctx.read_proofs or P.ACCESS_MANAGE.value in ctx.read_proofs


# ── Person ──────────────────────────────────────────────────────────────────


def resolve_person(db: Session, ctx: ToolContext, label: str) -> AppUser | None:
    """Person zu einem Platzhalter dieser Frage (nie zu einem Namen). Nur der eigene Mandant."""
    person_id = ctx.masker(db).person_for_label(label.strip())
    if person_id is None:
        return None
    return db.scalar(select(AppUser).where(AppUser.id == person_id, AppUser.tenant_id == ctx.tenant_id))


def label(db: Session, ctx: ToolContext, person_id: int) -> str:
    return ctx.masker(db).label(person_id)


def membership(person: AppUser, today: date | None = None) -> dict:
    today = today or swiss_today()
    left = person.left_at is not None and person.left_at < today
    return {
        "mitglied": not left,
        "eingetreten": person.joined_at.isoformat() if person.joined_at else None,
        "ausgetreten": person.left_at.isoformat() if person.left_at else None,
        # Austritt in der Zukunft: noch Mitglied bis und mit diesem Tag
        "austritt_geplant": bool(person.left_at is not None and person.left_at >= today),
    }


def functions(db: Session, ctx: ToolContext, person: AppUser) -> list[dict]:
    """Funktionen, Gruppen, Ämtli aus den Profil-Listen, die die Person in der App sieht (bis «intern»)."""
    from dataclasses import replace

    from app.services.list_profile_service import visible_rows

    # Nie die Ausnahme «eigene Zuweisungen immer» (own): auch für die fragende Person selbst nur Profil-Listen
    # bis zur Stufe des Kanals (Security-Review 1.19)
    rows = visible_rows(db, replace(ctx.user, user_id=0), person, history=True)
    return [{
        "liste": row["list_name"], "bezeichnung": row["label"], "wert": row["value"], "spalte": row["column_title"],
        "seit": row["valid_from"].isoformat() if row["valid_from"] else None,
        "bis": row["valid_to"].isoformat() if row["valid_to"] else None, "laufend": bool(row["current"]),
    } for row in rows[:30]]


# ── Rollen und Rechte ───────────────────────────────────────────────────────


@dataclass
class Rights:
    permissions: frozenset[str]
    assigned_only: frozenset[str]
    max_classification: int
    # (Rollen-ID, Anzeigename, wirksame Rechte dieser Rolle)
    roles: list[tuple[int, str, frozenset[str]]] = field(default_factory=list)


def role_label(name: str | None, system_key: str | None) -> str:
    return SYSTEM_ROLE_LABELS.get(system_key or "", name or "Rolle")


def rights_of(db: Session, user_ids: list[int]) -> dict[int, Rights]:
    """Wirksame Rechte je Konto wie ``build_current_user`` (abgelaufene Zuweisungen zählen nicht), ohne
    Features (die gelten für den ganzen Mandanten, siehe ``feature_state``)."""
    from app.core.security import _assigned_only, _effective  # noqa: PLC2701 - dieselbe Rechnung wie je Anfrage
    from app.services import role_service

    if not user_ids:
        return {}
    rows = db.execute(
        select(UserRole.user_id, TenantRole.id, TenantRole.public_id, TenantRole.name, TenantRole.system_key, TenantRole.require_mfa,
               TenantRole.require_passkey, TenantRole.max_classification, TenantRolePermission.permission_key,
               TenantRolePermission.scope)
        .select_from(UserRole)
        .join(TenantRole, TenantRole.id == UserRole.role_id)
        .outerjoin(TenantRolePermission, TenantRolePermission.role_id == TenantRole.id)
        .where(UserRole.user_id.in_(user_ids), (UserRole.expires_at.is_(None)) | (UserRole.expires_at > func.now()))
    ).all()
    by_user: dict[int, list] = {user_id: [] for user_id in user_ids}
    for row in rows:
        by_user[row.user_id].append(row)
    role_ids = sorted({row.id for row in rows})
    role_rights = role_service.role_permissions(db, role_ids)
    result: dict[int, Rights] = {}
    for user_id, own in by_user.items():
        roles: dict[int, tuple[int, str, frozenset[str]]] = {}
        for row in own:
            roles.setdefault(row.id, (row.id, role_label(row.name, row.system_key), role_rights.get(row.id, frozenset())))
        result[user_id] = Rights(permissions=_effective(own), assigned_only=_assigned_only(own),
                                 max_classification=max((int(row.max_classification) for row in own), default=0),
                                 roles=list(roles.values()))
    return result


def manageable(db: Session, ctx: ToolContext, user_id: int) -> bool:
    """Schutzregel 1 wie «Ansehen als»: Rechte und Stufe des Kontos sind eine Teilmenge der eigenen."""
    from app.services import role_service

    actor = viewer(ctx)
    if actor is None:
        return False
    try:
        role_service.ensure_can_manage_account(db, actor, user_id)
    except HTTPException:
        return False
    return True


def manageable_rights(ctx: ToolContext, rights: Rights) -> bool:
    """Schutzregel 1 ohne weitere Abfragen (für Listen über alle Konten, ``access_who``): dieselbe Rechnung
    wie ``role_service._ensure_subset``/``_ensure_clearance`` auf den schon geladenen Rechten."""
    actor = viewer(ctx)
    if actor is None:
        return False
    if rights.permissions - actor.permissions:
        return False
    if any(key in actor.assigned_only and key not in rights.assigned_only for key in rights.permissions):
        return False
    return rights.max_classification <= actor.max_classification


def has_factor(db: Session, user_id: int) -> bool:
    return db.scalar(select(UserMfaFactor.id).where(UserMfaFactor.user_id == user_id).limit(1)) is not None


def account(person: AppUser, today: date | None = None) -> dict:
    today = today or swiss_today()
    left = person.left_at is not None and person.left_at < today
    reason = None
    if not person.login_enabled:
        reason = "kein Login (Person ohne Konto)"
    elif not person.is_active:
        reason = "Konto deaktiviert"
    elif left:
        reason = "ausgetreten (Anmeldung gesperrt)"
    return {"login": bool(person.login_enabled), "aktiv": bool(person.is_active), "kann_sich_anmelden": reason is None,
            "grund": reason}


def feature_state(ctx: ToolContext, feature: str | None) -> str:
    """full | read_only | switched_off | none - Abo-Funktion des eigenen Mandanten (gilt für alle Konten
    gleich; ``switched_off``: gebucht, aber in der Organisation ausgeschaltet, z. B. Bussen)."""
    if feature is None:
        return "full"
    user = ctx.user
    if feature in user.current_tenant_disabled_features:
        return "switched_off"
    if feature in user.current_tenant_features:
        return "full"
    if feature in user.current_tenant_read_only_features:
        return "read_only"
    return "none"


def _granted(rights: Rights, permission: P) -> list[str]:
    return [name for _id, name, perms in rights.roles if permission.value in perms]


def decide(ctx: ToolContext, rights: Rights, can_login: bool, rule: AreaRule, permission: P, *, write: bool) -> dict:
    """Ja/Nein mit Grund für ein Recht in einem Bereich (Reihenfolge wie die App: Konto, Abo, Recht)."""
    # Abo-Funktion des Bereichs UND die des Rechts selbst (wie ``CurrentUser.can``), die strengere gilt
    states = [feature_state(ctx, code) for code in dict.fromkeys((rule.feature, CATALOG[permission].feature)) if code]
    state = next((value for value in ("switched_off", "none", "read_only") if value in states), "full")
    feature = next((code for code in (rule.feature, CATALOG[permission].feature) if code and feature_state(ctx, code) == state),
                   rule.feature)
    roles = _granted(rights, permission)
    holds = permission.value in rights.permissions
    if not can_login:
        return {"erlaubt": False, "grund": "Konto kann sich nicht anmelden"}
    if state == "switched_off":
        return {"erlaubt": False, "grund": f"Funktion «{feature}» ist in der Organisation ausgeschaltet"}
    if state == "none":
        return {"erlaubt": False, "grund": f"Funktion «{feature}» ist im Abo der Organisation nicht enthalten"}
    if state == "read_only" and write:
        return {"erlaubt": False, "grund": f"Funktion «{feature}» ist nach einem Abowechsel nur noch lesbar"}
    if not holds:
        return {"erlaubt": False, "grund": f"keine Rolle mit dem Recht {permission.value}"}
    result: dict = {"erlaubt": True, "grund": f"Recht {permission.value} aus Rolle " + ", ".join(f"«{name}»" for name in roles)
                    if roles else f"Recht {permission.value}"}
    if permission in SCOPED_PERMISSIONS and permission.value in rights.assigned_only:
        result["reichweite"] = "nur zugewiesene"
    elif permission in SCOPED_PERMISSIONS:
        result["reichweite"] = SCOPE_ALL
    if CATALOG[permission].requires_mfa:
        result["hinweis"] = "Recht verlangt einen zweiten Faktor bei der Anmeldung"
    return result


def area_entry(ctx: ToolContext, rights: Rights, can_login: bool, code: str) -> dict:
    rule = AREAS[code]
    entry = {"bereich": rule.label, "sehen": decide(ctx, rights, can_login, rule, rule.see, write=False),
             "bearbeiten": decide(ctx, rights, can_login, rule, rule.edit, write=True)}
    if rule.note:
        entry["hinweis"] = rule.note
    return entry


def accounts(db: Session, tenant_id: int) -> list[AppUser]:
    """Konten mit Login des Mandanten (Personen ohne Login haben keine Rechte in der App)."""
    return list(db.scalars(select(AppUser).where(AppUser.tenant_id == tenant_id, AppUser.login_enabled.is_(True))
                           .order_by(AppUser.id)))


def verify_access(db: Session, ctx: ToolContext, ids) -> set:
    """Nachprüfung der Personen, deren Zugriffe ``person_access``/``access_who`` ausgaben (Bereich «access»):
    nur Konten des eigenen Mandanten, deren Rechte und Stufe die fragende Person heute selbst hat (Schutzregel 1).
    Läuft bei der Ausgabe (``policy.emit``) und beim Öffnen eines Verlaufseintrags (``history.still_visible``):
    hat die fragende Person seither Rechte verloren oder die Zielperson welche dazubekommen, gilt der Eintrag als
    nicht mehr verfügbar."""
    unique = list(dict.fromkeys(ids))
    if not unique or viewer(ctx) is None:
        return set()
    people = dict(db.execute(select(AppUser.id, AppUser.public_id).where(
        AppUser.tenant_id == ctx.tenant_id, AppUser.public_id.in_(unique))).all())
    if not people:
        return set()
    rights = rights_of(db, list(people))
    empty = Rights(permissions=frozenset(), assigned_only=frozenset(), max_classification=0, roles=[])
    return {public_id for user_id, public_id in people.items() if manageable_rights(ctx, rights.get(user_id, empty))}


register_verifier("access", verify_access)
