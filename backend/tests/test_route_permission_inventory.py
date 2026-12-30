"""Routen-Inventar (RBAC, docs/RBAC_ARCHITECTURE_PROPOSAL.md T-1): jede Mandanten-Route prüft
eine Berechtigung - direkt (require_permission/require_any_permission/documents.permissions)
oder über eine Hilfsfunktion im selben Modul -, oder sie steht mit Begründung in ALLOWED.

Die Prüfungen laufen in hocX imperativ im Funktionsrumpf statt als Depends (SECURITY-RULES §1.3),
deshalb liest dieser Test den Quelltext statt der FastAPI-Dependencies. Eine neue Route ohne
Prüfung lässt ihn fehlschlagen - die Lösung ist eine Prüfung, nicht ein Eintrag in ALLOWED.
Plattform-Routen (admin*.py) brauchen stattdessen eine Admin-Dependency (core/admin_security.py).
"""
from __future__ import annotations

import ast
from pathlib import Path

ROUTES = Path(__file__).resolve().parents[1] / "app" / "api" / "routes"
CHECKS = {
    "require_permission",
    "require_any_permission",
    "require_export",
    "require_view",
    "require_edit",
    "require_publish",
    "require_brand",
    # documents/permissions.py: templates.edit + Feature document_designer
    "require_design",
}
ADMIN_DEPENDENCIES = ("get_current_admin", "require_admin_write", "require_admin_owner")

# Bewusst ohne eigene Funktionsberechtigung - Kategorie: Begründung.
ALLOWED = {
    # Öffentlich bzw. Anmeldung: eigenes Sicherheitsmodell (Token, Rate-Limit, Login-Ablauf).
    "auth.*": "Anmeldung, MFA beim Login, Session, Domain-Bridge, Passwort vergessen, Einladung",
    "public_share.*": "öffentliche Freigabelinks: Token + Rate-Limit (share_link_service)",
    "public_submission_access.*": "persönlicher Abgabe-Link: Token im Body + Rate-Limit (submission_access_service)",
    "public_expense_link.*": "persönlicher Auslagen-Link (1.20 K13): Token im Body + Rate-Limit, reicht nur als die Person des Links ein (expense_link_service)",
    "public_event_rsvp.*": "persönlicher Termin-Link (An-/Abmelden, 1.19 D1): Token im Body + Rate-Limit (event_rsvp_link_service)",
    "public_catalog.*": "öffentlicher Preis-/Kundenkatalog der Website",
    "public_catalog.get_public_customer_logo": "Logo eines auf der Website gelisteten Mandanten: nicht erratbare Kennung, IP-Rate-Limit, sonst 404",
    "public_catalog.get_mail_logo": "Logo einer Organisation im Mailkopf (1.15): nicht erratbare, für alle Empfänger gleiche Kennung, IP-Rate-Limit, sonst 404",
    "maintenance_public.*": "öffentlicher Wartungsstatus",
    "cloud_import_oauth.oauth_callback_form": "OAuth-Callback ohne Sitzung: einmaliger state (Person/Mandant), PKCE, Rate-Limit; Verbindung erst mit Sitzung über finish (files.import)",
    "cloud_import_oauth.oauth_callback_query": "OAuth-Callback ohne Sitzung: einmaliger state (Person/Mandant), PKCE, Rate-Limit; Verbindung erst mit Sitzung über finish (files.import)",
    "system_status.*": "Status-Token (kein Benutzer)",
    "calendar_feeds.get_calendar_feed": "öffentlicher .ics-Abruf: Token + can_subscribe in calendar_feed_service.resolve",
    "caldav_connections.download_caldav_profile": "Apple-Profil: Einmal-Ticket im POST-Body (10 min, einmalig) + Rate-Limit; Person frisch aufgelöst (meetings.read in caldav.connections._resolve_user)",
    "caldav_connections.fetch_caldav_profile": "Apple-Profil-Download nach dem POST: zufälliges Einmal-Handle (TTL 120 s, max. 3 Abrufe, Redis verschlüsselt) aus eingelöstem Ticket + Rate-Limit",
    "caldav_connections.caldav_profile_page_redirect": "nur 303 auf die öffentliche Seite /connections/apple-profile, liefert keine Daten",
    "tenants.tenant_profile_image": "Vereinslogo: angemeldet eigener Mandant/vertraute Partner, ohne Anmeldung nur Login-Branding der App-Domain bzw. Prüfseite (tenant_logo_is_public), IP-Rate-Limit, sonst 404",
    # Eigene Daten (Ressourcenregel R4): ohne Permission, nur das eigene Konto.
    "users.get_me": "eigenes Konto",
    "approvals.list_my_approvals": "eigene Anfragen mit Entscheid (nur anfragende Person im eigenen Mandanten, 1.20 K12)",
    "approvals.get_approval": "Anfrage-Detail: nur anfragende Person oder wer sie nach dem Recht ihrer Art entscheiden darf, sonst 404 wie fremd (1.20 K12)",
    "approvals.withdraw_approval": "eigene Anfrage zurückziehen: nur die anfragende Person, sonst 404 wie fremd (1.20 K12)",
    "event_attendance.get_event_attendance": "Termin-Anwesenheit: meetings.read oder eingeladen (eigene Zeile, Ressourcenregel), sonst 404 wie fremd (_require_view, kein Orakel); Liste/Grund zusätzlich nach Leseregel bzw. attendance.manage (1.16)",
    "event_attendance.list_my_events": "eigene Einladungen (nur Termine mit eigener Zeile, nur Eckdaten, 1.16)",
    "event_attendance.set_my_rsvp": "eigene Rückmeldung: nur die eigene Zeile, nur eingeladen, nur bis Beginn (1.16)",
    "assistant.get_assistant_status": "eigener Zustand des KI-Assistenten (verfügbar ja/nein, keine Daten); Fragen prüfen assistant.use",
    "assistant.delete_assistant_conversation": "eigene Unterhaltung im Verlauf löschen (nur eigene Person und Mandant, fremde 404; 1630)",
    "assistant.delete_assistant_history": "ganzen eigenen Verlauf löschen (nur eigene Person und Mandant; 1630)",
    "dashboard.get_dashboard": "eigene Übersicht: je Widget prüft dashboard_service dieselben Rechte wie der Fach-Endpunkt (ruft dessen Route auf); ohne Recht kein Widget",
    "dashboard.get_my_dashboard_layout": "eigenes Layout der Übersicht (nur Widget-IDs, gefiltert nach eigenen Rechten)",
    "dashboard.put_my_dashboard_layout": "eigenes Layout der Übersicht speichern (nur erlaubte Widgets/Schwerpunkte)",
    "ui_preferences.get_my_ui_preferences": "eigene UI-Einstellungen (Bedienzustände, nur Allowlist-Schlüssel)",
    "ui_preferences.put_my_ui_preference": "eigene UI-Einstellung speichern (Allowlist, strenge Wertform, Grössenlimit)",
    "users.list_my_sessions": "eigene Sitzungen (Angemeldete Geräte)",
    "users.list_my_devices": "eigene bekannte Geräte",
    "users.list_my_security_activity": "eigene Sicherheitsaktivität (nur eigenes Konto)",
    "users.revoke_my_device": "eigenes bekanntes Gerät vergessen, fremde ergeben 404",
    "users.revoke_my_session": "eigene Sitzung beenden, fremde ergeben 404",
    "users.revoke_my_other_sessions": "eigene übrige Sitzungen beenden",
    "users.patch_me": "eigenes Konto",
    "users.request_my_email_change": "eigene Login-Adresse (Bestätigung per Link an die neue Adresse, Step-up)",
    "users.accept_my_hitobito_email": "eigene Login-Adresse aus hitobito übernehmen (Bestätigung per Link, Step-up)",
    "users.ignore_my_hitobito_email": "eigenen Login-Adress-Vorschlag aus hitobito verwerfen",
    "users.cancel_my_email_change": "eigene ausstehende Login-Adresse verwerfen",
    "users.export_my_personal_data": "eigene Datenauskunft (rate-limitiert)",
    "users.get_my_mfa": "eigene MFA",
    "users.patch_my_preferred_mfa_method": "eigene MFA",
    "users.start_my_totp_enrollment": "eigene MFA",
    "users.complete_my_totp_enrollment": "eigene MFA",
    "users.start_my_passkey_registration": "eigene MFA",
    "users.complete_my_passkey_registration": "eigene MFA",
    "users.delete_my_mfa_factor": "eigene MFA",
    "users.cancel_my_support_reset": "eigene MFA: geplante Rücksetzung durch den hocX-Support abbrechen (schwächt nichts)",
    "users.change_my_password": "eigenes Passwort",
    "users.get_my_notification_preferences": "eigene E-Mail-Benachrichtigungen",
    "users.put_my_notification_preferences": "eigene E-Mail-Benachrichtigungen",
    "person_contacts.get_my_contact": "eigene Kontaktdaten (1.17): Route ohne Personen-ID, nur das angemeldete Konto",
    "list_profiles.get_my_assignments": "eigene Zuweisungen aus Profil-Listen (1.17, P3): Route ohne Personen-ID, nur das angemeldete Konto",
    "person_contacts.get_my_contact_history": "eigener Verlauf der Kontaktdaten (1.17): nur das angemeldete Konto",
    "person_contacts.patch_my_contact": "eigene Kontaktdaten ändern (1.17, Selbstbearbeitung): nur das angemeldete Konto, Verlauf und Audit",
    "person_contacts.erase_my_contact_field": "eigenen Wert samt Verlauf entfernen (1.17, Löschbegehren): nur das angemeldete Konto",
    "inbox.get_inbox_summary": "eigene Benachrichtigungen in der App (Zähler)",
    "inbox.list_inbox": "eigene Benachrichtigungen in der App",
    "inbox.set_inbox_item_read": "eigene Benachrichtigung gelesen/ungelesen",
    "inbox.read_all_inbox": "eigene Benachrichtigungen alle gelesen",
    "inbox.mark_inbox_subject_seen": "eigene Benachrichtigungen zu einem geöffneten Subjekt gelesen",
    "calendar_feeds.list_calendar_feeds": "eigene Kalender-Abos",
    "calendar_feeds.delete_calendar_feed": "eigene Kalender-Abos",
    "caldav_connections.list_caldav_connections": "eigene CalDAV-Verbindungen (Kalender-Apps)",
    "caldav_connections.get_caldav_connection": "eigene CalDAV-Verbindung (Prüfung «Verbindung erkannt»)",
    "caldav_connections.revoke_caldav_connection": "eigene CalDAV-Verbindung widerrufen (immer erlaubt, auch nach Rechteentzug)",
    "fines.list_fines": "eigene Bussen; alle nur mit reports.personal (im Rumpf)",
    "fines.open_fines_summary": "Summe der eigenen Bussen; alle nur mit reports.personal (im Rumpf, wie list_fines)",
    "todo_fines.list_todo_fines": "eigene Pendenzen-Bussen; alle nur mit reports.personal (im Rumpf)",
    "claude_access.get_my_access": "eigener Zustand des Claude-Zugriffs (Freigaben, keine Vereinsdaten)",
    "claude_access.list_my_connections": "eigene Claude-Verbindungen",
    "claude_access.revoke_my_connection": "eigene Claude-Verbindung widerrufen (immer erlaubt, auch nach Rechteentzug)",
    "claude_access.get_my_connection_log": "Zugriffsprotokoll der eigenen Claude-Verbindung",
    "claude_access.get_my_connection_status": "Zustand der eigenen Claude-Verbindung (Assistent wartet auf Claude); Rate-Limit",
    "claude_access.inspect_consent": "Zustimmungsseite: zeigt nur eigene vorbereitete Verbindungen; Rate-Limit",
    "claude_access.deny_consent": "Zustimmung ablehnen (gibt nichts frei); Rate-Limit",
    "setup.get_setup": "Einrichtung: Vereinsschritte nur mit settings.manage (Service), sonst nur eigene persönliche Schritte",
    "setup.get_setup_summary": "Einrichtung: wie get_setup, nur Zahlen und nächste Schritte",
    "setup.put_setup_step": "Einrichtung: Vereinsschritt settings.manage + Rechte/Feature des Schritts im Service, persönlicher Schritt nur eigenes Konto",
    "setup.post_setup_welcome_seen": "eigene Einrichtung (Willkommen gesehen)",
    "setup.post_setup_finish": "eigene Einrichtung (Assistent beendet)",
    "setup.post_setup_card": "eigene Einrichtungskarte ein-/ausblenden",
    "setup.post_setup_desktop_link": "Link an die eigene Login-Adresse (ohne Token, 3 pro Stunde)",
    # Prüfung im Service (dort mit require_permission, Tests in test_user_service.py usw.).
    "users.list_users": "UserService (access.manage)",
    "users.create_user": "UserService (access.manage)",
    "tenants.list_tenants": "TenantService._manageable_tenant_ids (settings.manage)",
    "tenants.patch_tenant": "TenantService (settings.manage)",
    "tenants.get_tenant_subscription": "TenantService (settings.manage)",
    "tenants.get_tenant_charges": "TenantService (settings.manage)",
    "tenants.list_tenant_domains": "TenantService (settings.manage)",
    "tenants.create_tenant_domain": "TenantService.require_manageable (settings.manage)",
    "tenants.verify_tenant_domain": "TenantService.require_manageable (settings.manage)",
    "tenants.delete_tenant_domain": "TenantService.require_manageable (settings.manage)",
    "collaboration_ws.protocol_collaboration": "WebSocket: can_read_protocol beim Verbinden und alle 30 s, Schreiben nur mit meetings.edit (_can_edit)",
}


def _route_functions(tree: ast.Module):
    for node in tree.body:
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        for decorator in node.decorator_list:
            target = decorator.func if isinstance(decorator, ast.Call) else decorator
            if isinstance(target, ast.Attribute) and isinstance(target.value, ast.Name) and target.value.id == "router":
                yield node
                break


def _called_names(node: ast.AST) -> set[str]:
    names: set[str] = set()
    for call in ast.walk(node):
        if not isinstance(call, ast.Call):
            continue
        func = call.func
        if isinstance(func, ast.Attribute):
            names.add(func.attr)
        elif isinstance(func, ast.Name):
            names.add(func.id)
        # run_coroutine_in_thread(_impl, ...) / run_in_threadpool(helper, ...)
        for arg in call.args:
            if isinstance(arg, ast.Name):
                names.add(arg.id)
    return names


def _checking_functions(tree: ast.Module) -> set[str]:
    """Funktionen des Moduls, die (transitiv über andere Modul-Funktionen) prüfen."""
    functions = {node.name: node for node in tree.body if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))}
    calls = {name: _called_names(node) for name, node in functions.items()}
    checking = {name for name, names in calls.items() if names & CHECKS}
    changed = True
    while changed:
        changed = False
        for name, names in calls.items():
            if name not in checking and names & checking:
                checking.add(name)
                changed = True
    return checking


def _allowed(module: str, function: str) -> bool:
    return f"{module}.{function}" in ALLOWED or f"{module}.*" in ALLOWED


def test_every_tenant_route_checks_a_permission():
    missing = []
    for path in sorted(ROUTES.glob("*.py")):
        module = path.stem
        if module.startswith("admin") or module == "__init__":
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        checking = _checking_functions(tree)
        for route in _route_functions(tree):
            if route.name in checking or _allowed(module, route.name):
                continue
            missing.append(f"{module}.{route.name} ({path.name}:{route.lineno})")
    assert missing == [], "Routen ohne Berechtigungsprüfung:\n" + "\n".join(missing)


def test_platform_routes_require_a_platform_admin():
    missing = []
    for path in sorted(ROUTES.glob("admin*.py")):
        if path.stem == "admin_auth":
            continue
        source = path.read_text(encoding="utf-8")
        if "APIRouter(dependencies=[Depends(get_current_admin)])" in source:
            continue  # gilt für jede Route des Moduls
        tree = ast.parse(source)
        for route in _route_functions(tree):
            defaults = " ".join(ast.unparse(value) for value in route.args.defaults + route.args.kw_defaults if value is not None)
            decorators = " ".join(ast.unparse(decorator) for decorator in route.decorator_list)
            if any(name in defaults or name in decorators for name in ADMIN_DEPENDENCIES):
                continue
            missing.append(f"{path.stem}.{route.name} ({path.name}:{route.lineno})")
    assert missing == [], "Plattform-Routen ohne Admin-Dependency:\n" + "\n".join(missing)


def test_allowlist_has_no_stale_entries():
    """Ein Eintrag für eine Route, die es nicht mehr gibt (oder die inzwischen selbst prüft),
    wird entfernt statt mitgeschleppt."""
    existing: dict[str, set[str]] = {}
    checking_by_module: dict[str, set[str]] = {}
    for path in ROUTES.glob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        existing[path.stem] = {route.name for route in _route_functions(tree)}
        checking_by_module[path.stem] = _checking_functions(tree)
    stale = []
    for entry in ALLOWED:
        module, function = entry.split(".", 1)
        if function == "*":
            if module not in existing:
                stale.append(entry)
        elif function not in existing.get(module, set()) or function in checking_by_module.get(module, set()):
            stale.append(entry)
    assert stale == []
