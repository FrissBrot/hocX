"""Inventar der frischen Bestätigung (Step-up) für Mandanten-Routen (Register B-10, 1.19).

Gegenstück zu ``test_admin_step_up.py::test_every_mutating_admin_route_has_step_up_or_a_reason``:
Jede mutierende Mandanten-Route, die eine Verwaltungsberechtigung verlangt (``access.manage``,
``settings.manage``, ``data.export``, ``participants.export``), verlangt eine frische Bestätigung
(``require_recent_auth`` bzw. die Bestätigung im Vorgang ``action_confirmation``) - direkt, über eine
Hilfsfunktion im selben Modul oder begründet im Service (``STEP_UP_IN_SERVICE``) - oder steht mit
Begründung in ``NO_STEP_UP``. Eine neue sensible Route ohne beides lässt den Test scheitern: dann
wird bewusst entschieden, nicht still übernommen.

Wie das Routen-Inventar (``test_route_permission_inventory.py``) liest der Test den Quelltext: die
Prüfungen laufen imperativ im Funktionsrumpf (SECURITY-RULES §1.3). Routen, deren Berechtigung nur
der Service prüft, erkennt er über die Begründungen in dessen ``ALLOWED``.

Grenzen (bewusst): ein Marker irgendwo in der Aufruf-Hülle zählt, auch in einem Zweig (bedingte
Bestätigung wie «nur beim Abschwächen»); die Wirkung prüfen die Einzeltests unten bzw. der Fachtest.
Andere Rechte (z. B. finances.*, integrations.manage) haben eigene Bestätigungen (finance_confirm) und
sind nicht Teil dieses Inventars. Plattform-Routen (admin*.py) prüft test_admin_step_up.py.

Entscheide 1.19 (B-10, Querreview 1.14 offen): Konto löschen, Aufbewahrung (Fristen, Umsetzen) und
Datenschutz-Einstellungen verlangen eine frische Bestätigung - alle drei wirken endgültig (Löschung)
bzw. bestimmen, wer Personendaten anderer sieht, und sind selten. Personen OHNE Konto löschen bleibt
ohne (Mitgliederpflege, kein Zugang betroffen), ebenso Vorschläge verwerfen (löscht nichts).
"""
from __future__ import annotations

import ast
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi import HTTPException

from tests.test_route_permission_inventory import ALLOWED, ROUTES, _route_functions

SENSITIVE = {"ACCESS_MANAGE", "SETTINGS_MANAGE", "DATA_EXPORT", "PARTICIPANTS_EXPORT"}
SENSITIVE_CODES = ("access.manage", "settings.manage", "data.export", "participants.export")
MARKERS = {"require_recent_auth", "action_confirmation"}
MUTATING = {"post", "put", "patch", "delete"}

# Step-up liegt im Service (nach dessen Rechte- und Schutzprüfung): Route -> (Datei unter app/, Funktion).
# Der Test prüft, dass die Funktion dort tatsächlich einen Marker aufruft.
STEP_UP_IN_SERVICE = {
    "users.delete_user": ("services/user_service.py", "delete_user"),
}

# Bewusst ohne frische Bestätigung - Kategorie: Begründung.
_SETTINGS = "Organisationseinstellung ohne Zugang zu Konten, Rechten oder Daten anderer; settings.manage, Audit"
_WORKFLOW = "Antrag/Entwurf an hocX bzw. Kenntnisnahme, ändert keine Rechte und löscht nichts; settings.manage"
_INVITE = "nimmt Zugang zurück bzw. verwirft eine ausstehende Änderung (schwächt nichts); access.manage"
NO_STEP_UP = {
    "assistant.put_assistant_tenant_history": "Verlauf des Assistenten (Dauer/Aus): kürzer löscht nur eigene Verläufe, Obergrenze der Plattform; settings.manage",
    "caldav_connections.update_caldav_settings": _SETTINGS,
    "claude_access.search_tenant_users": "Suche (liest nur), POST damit der Begriff nicht in der URL steht",
    "claude_access.revoke_tenant_connection": "widerruft eine Claude-Verbindung (schwächt nichts)",
    "context_visibility.put_context_visibility": _SETTINGS,
    "document_studio.apply_protocol_design": "Gestaltung eines Protokolls, kein Datenzugang",
    "document_verification.update_document_verification": _SETTINGS,
    "document_verification.request_identity_verification": _WORKFLOW,
    "document_verification.withdraw_identity_verification": _WORKFLOW,
    "documents.update_document_settings": _SETTINGS,
    "dpa.acknowledge_subprocessor_notice": _WORKFLOW,
    "event_field_config.put_event_field_config": _SETTINGS,
    "event_field_config.put_event_reminder_settings": _SETTINGS,
    "tag_config.patch_tag_config": _SETTINGS,
    "finance_accounting.put_accounting_settings": "Finanzeinstellung; heikle Finanzaktionen haben eigene Bestätigung (finance_confirm)",
    # 1.19 C3: wie put_accounting_settings (nur Einschalten/Umstellen, nie Ausschalten); Vorschau speichert nichts
    "finance_book.switch_method": "Finanzeinstellung wie Buchhaltung einschalten; heikle Finanzaktionen haben eigene Bestätigung (finance_confirm)",
    # 1.19 Rückweg doppelt -> Kassenbuch: frische Bestätigung über finance_confirm (finance.method_back), Pflicht-Häkchen
    "finance_book.request_method_back": "Methode aufs Kassenbuch zurück; frische Bestätigung über finance_confirm (finance.method_back)",
    "finance_book.preview_method_switch": "Vorschau (speichert nichts, SAVEPOINT verworfen); POST wegen Probebuchung",
    "finance_bank.put_settings": "Finanzeinstellung; heikle Finanzaktionen haben eigene Bestätigung (finance_confirm)",
    "finance_supplier_invoices.put_settings": "Vier-Augen-Schalter Lieferantenrechnungen; frische Bestätigung über finance_confirm (finance.supplier_four_eyes)",
    "finance_settings.update_finance_settings": "Finanzeinstellung; heikle Finanzaktionen haben eigene Bestätigung (finance_confirm)",
    "finance_settings.update_fines_switch": "Bussen ein/aus, umkehrbar, kein Datenzugang",
    "hitobito_sources.create_hitobito_connection": "legt nur die Verbindung an; Rechte/Felder übernehmen hat eigenen Step-up",
    "hitobito_sources.relink_hitobito_link": "ordnet eine Person neu zu, ohne Rechte/Login zu übernehmen; Audit",
    "list_profiles.put_function_list": _SETTINGS,
    "media_settings.update_media_settings": _SETTINGS,
    "nonprofit.submit_nonprofit_application": _WORKFLOW,
    "nonprofit.withdraw_nonprofit_application": _WORKFLOW,
    "nonprofit.save_nonprofit_draft": _WORKFLOW,
    "nonprofit.discard_nonprofit_draft": _WORKFLOW,
    "nonprofit.confirm_nonprofit": _WORKFLOW,
    "organization_details.update_organization_details": _SETTINGS,
    "package_requests.post_package_request": _WORKFLOW,
    "package_requests.withdraw_package_request": _WORKFLOW,
    "participants.revoke_participant_invite": _INVITE,
    "participants.cancel_participant_email_change": _INVITE,
    "participants.ignore_participant_hitobito_email": "verwirft einen Adressvorschlag (ändert nichts)",
    # access.manage nur als Verzweigung (E10): ohne das Recht überspringt der Import die Mitteilungsadresse;
    # wie PATCH /participants ohne frische Bestätigung (die verlangt nur die Login-Adresse)
    "participants.preview_participant_update": "Vorschau (schreibt nichts); access.manage nur für die Anzeige der Mitteilungsadresse",
    "participants.update_participants_from_import": "participants.manage; access.manage nur als Verzweigung für die Mitteilungsadresse (wie PATCH, E10)",
    "retention.refresh_retention_proposals": "berechnet nur Vorschläge neu, setzt nichts um",
    "search_synonyms.put_search_synonyms": _SETTINGS,
    "setup.put_setup_mode": _SETTINGS,
    "setup.put_setup_step": "markiert nur einen Einrichtungsschritt; die Aktionen dahinter prüfen selbst",
    "tenants.verify_tenant_domain": "prüft nur DNS einer bereits angelegten Domain (Anlegen und Löschen mit Step-up)",
    "users.cancel_user_support_reset": "bricht eine geplante Faktor-Rücksetzung durch den Support ab (schwächt nichts)",
    "setup.post_setup_team_remind": "Erinnerungsmail an das Team (gedrosselt), kein Datenzugang",
    "tenants.patch_tenant": "Stammdaten (Name, Logo); verifizierter Name gesperrt",
    "tenants.delete_tenant_profile_image": "Logo entfernen, kein Datenzugang",
}

# Entscheide B-10: diese Routen MÜSSEN eine frische Bestätigung verlangen.
DECIDED = {
    "users.delete_user", "participants.delete_participant", "participants.bulk_delete_participants",
    "retention.update_retention_policy", "retention.decide_retention_proposals", "privacy_settings.update_privacy_settings",
}


def _calls(node: ast.AST) -> set[str]:
    names: set[str] = set()
    for call in ast.walk(node):
        if isinstance(call, ast.Call):
            func = call.func
            names.add(func.attr if isinstance(func, ast.Attribute) else func.id if isinstance(func, ast.Name) else "")
            names |= {arg.id for arg in call.args if isinstance(arg, ast.Name)}
    return names


def _permissions(node: ast.AST) -> set[str]:
    return {n.attr for n in ast.walk(node) if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name) and n.value.id == "P"}


def _inventory() -> dict[str, dict]:
    """``modul.funktion`` -> {sensitive, step_up} für alle mutierenden Mandanten-Routen."""
    result: dict[str, dict] = {}
    for path in sorted(ROUTES.glob("*.py")):
        module = path.stem
        if module.startswith("admin") or module == "__init__":
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        functions = {n.name: n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
        calls = {name: _calls(node) for name, node in functions.items()}

        def closure(name: str) -> set[str]:
            seen, todo = set(), [name]
            while todo:
                current = todo.pop()
                if current in seen or current not in functions:
                    continue
                seen.add(current)
                todo += [c for c in calls[current] if c in functions]
            return seen

        for route in _route_functions(tree):
            methods = {d.func.attr for d in route.decorator_list if isinstance(d, ast.Call) and isinstance(d.func, ast.Attribute)}
            if not methods & MUTATING:
                continue
            key = f"{module}.{route.name}"
            reachable = closure(route.name)
            note = ALLOWED.get(key, "")
            sensitive = bool(set().union(*(_permissions(functions[n]) for n in reachable)) & SENSITIVE) or any(c in note for c in SENSITIVE_CODES)
            step_up = any(calls[n] & MARKERS for n in reachable)
            result[key] = {"sensitive": sensitive, "step_up": step_up, "where": f"{path.name}:{route.lineno}"}
    return result


def test_every_sensitive_tenant_route_has_step_up_or_a_reason():
    inventory = _inventory()
    missing = [
        f"{key} ({info['where']})" for key, info in sorted(inventory.items())
        if info["sensitive"] and not info["step_up"] and key not in STEP_UP_IN_SERVICE and key not in NO_STEP_UP
    ]
    assert missing == [], ("Mandanten-Routen mit Verwaltungsrecht ohne frische Bestätigung und ohne Begründung "
                           "(require_recent_auth ergänzen oder in NO_STEP_UP begründen):\n" + "\n".join(missing))


def test_inventory_lists_have_no_stale_or_contradicting_entries():
    inventory = _inventory()
    assert all(reason for reason in NO_STEP_UP.values())
    assert not set(NO_STEP_UP) & set(STEP_UP_IN_SERVICE)
    for key in NO_STEP_UP:
        assert key in inventory and inventory[key]["sensitive"], f"{key}: Route fehlt oder ist nicht (mehr) sensibel"
        assert not inventory[key]["step_up"], f"{key}: verlangt inzwischen eine Bestätigung - Eintrag entfernen"
    app_root = ROUTES.parents[1]
    for key, (relative, function) in STEP_UP_IN_SERVICE.items():
        assert key in inventory and inventory[key]["sensitive"], f"{key}: Route fehlt oder ist nicht (mehr) sensibel"
        assert not inventory[key]["step_up"], f"{key}: Route verlangt selbst eine Bestätigung - Eintrag entfernen"
        tree = ast.parse((app_root / relative).read_text(encoding="utf-8"))
        bodies = [n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == function]
        assert bodies and any(_calls(body) & MARKERS for body in bodies), f"{key}: {relative}:{function} verlangt keine Bestätigung (mehr)"


def test_b10_decisions_are_in_the_inventory():
    inventory = _inventory()
    for key in DECIDED:
        assert key in inventory, f"{key}: Route fehlt"
        assert inventory[key]["sensitive"], key
        assert inventory[key]["step_up"] or key in STEP_UP_IN_SERVICE, key
        assert key not in NO_STEP_UP


# ── Wirkung der Entscheide (Route direkt aufgerufen) ─────────────────────────────────────────


@pytest.fixture
def org(db):
    from app.core.security import build_current_user
    from tests.factories import make_app_user, make_tenant

    tenant = make_tenant(db)
    admin = make_app_user(db, email=f"b10-admin-{tenant.id}@example.com", tenant_id=tenant.id, role_code="admin")
    actor = build_current_user(db, admin)
    actor.auth_time = datetime.now(UTC) - timedelta(hours=1)
    return tenant, actor


def _needs_step_up(call) -> None:
    with pytest.raises(HTTPException) as exc:
        call()
    assert exc.value.status_code == 403 and exc.value.detail["code"] == "step_up_required", exc.value.detail


def test_privacy_settings_need_a_fresh_confirmation(db, org):
    from app.api.routes import privacy_settings

    tenant, actor = org
    body = privacy_settings.PrivacySettingsWrite(statistics_per_person_public=True)
    _needs_step_up(lambda: privacy_settings.update_privacy_settings(body, db=db, user=actor))
    actor.auth_time = datetime.now(UTC)
    assert privacy_settings.update_privacy_settings(body, db=db, user=actor).statistics_per_person_public is True


def test_retention_policy_and_applying_need_a_fresh_confirmation_dismissing_not(db, org, monkeypatch):
    import uuid

    from app.api.routes import retention

    tenant, actor = org
    _needs_step_up(lambda: retention.update_retention_policy(retention.RetentionPolicyUpdate(submissions_months=12), db=db, user=actor))
    decided: list[str] = []
    monkeypatch.setattr(retention.retention, "decide", lambda db, tenant_id, ids, *, action, user_id: decided.append(action) or {})
    ids = [uuid.uuid4()]
    _needs_step_up(lambda: retention.decide_retention_proposals(retention.RetentionDecision(ids=ids, action="apply"), db=db, user=actor))
    assert decided == []
    retention.decide_retention_proposals(retention.RetentionDecision(ids=ids, action="dismiss"), db=db, user=actor)
    assert decided == ["dismiss"]
    actor.auth_time = datetime.now(UTC)
    retention.decide_retention_proposals(retention.RetentionDecision(ids=ids, action="apply"), db=db, user=actor)
    assert decided == ["dismiss", "apply"]
    assert retention.update_retention_policy(retention.RetentionPolicyUpdate(submissions_months=12), db=db, user=actor).submissions_months == 12


def test_deleting_an_account_needs_a_fresh_confirmation(db, org):
    from app.api.routes import participants, users
    from app.models import Participant
    from app.schemas.participant import ParticipantBulkDelete
    from tests.factories import make_app_user

    tenant, actor = org
    first = make_app_user(db, email=f"b10-a-{tenant.id}@example.com", tenant_id=tenant.id, role_code="reader")
    second = make_app_user(db, email=f"b10-b-{tenant.id}@example.com", tenant_id=tenant.id, role_code="reader")
    third = make_app_user(db, email=f"b10-c-{tenant.id}@example.com", tenant_id=tenant.id, role_code="reader")
    _needs_step_up(lambda: users.delete_user(first.public_id, db=db, user=actor))
    _needs_step_up(lambda: participants.delete_participant(second.public_id, db=db, user=actor))
    _needs_step_up(lambda: participants.bulk_delete_participants(ParticipantBulkDelete(participant_ids=[third.public_id]), db=db, user=actor))
    assert all(db.get(Participant, person.id) is not None for person in (first, second, third))
    actor.auth_time = datetime.now(UTC)
    users.delete_user(first.public_id, db=db, user=actor)
    participants.delete_participant(second.public_id, db=db, user=actor)
    assert participants.bulk_delete_participants(ParticipantBulkDelete(participant_ids=[third.public_id]), db=db, user=actor)["deleted_count"] == 1


def test_person_without_login_needs_no_step_up(db, org):
    """Mitgliederpflege: eine Person ohne Konto löschen betrifft keinen Zugang - ohne frische Bestätigung."""
    from app.api.routes import participants
    from tests.factories import make_participant

    tenant, actor = org
    person = make_participant(db, tenant_id=tenant.id)
    assert not person.login_enabled
    assert participants.delete_participant(person.public_id, db=db, user=actor) == {"message": "Participant deleted"}
