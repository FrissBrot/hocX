"""Standardrollen Kassier/Leser: Kontaktdaten und Projekte lesen (Entscheid 22.12.)

Revision ID: 2030_kassier_reader_rights
Revises: 2020_partner_payer_link
Create Date: 2026-12-22

Nutzer-Entscheide vom 22.12.2026 (1.19, «Entscheid-Nachträge»):

* **Kassier** bekommt ``participants.contact_details`` (samt eingeschlossenem ``participants.read``; Adresse, Telefon, Geburtsdatum): Rechnungen an
  Drittadressen (GP3) sind an dieses Recht gebunden. Das Recht bleibt MFA-/Passkey-pflichtig
  (Katalog ``requires_mfa``/``requires_passkey``) - ein Konto mit der Standardrolle Kassier verlangt
  danach einen Passkey (wie jede Rolle mit diesem Recht).
* **Kassier** und **Leser** bekommen ``projects.read``. Sichtbar sind damit Projekte ohne Kreis, Projekte
  der eigenen Kreise und die selbst geleiteten/stellvertretenen (``project_service.ProjectScope``);
  Bearbeiten nur als Leitung/Stellvertretung (Ressourcenregel im Dienst) oder mit ``projects.manage``.

Nur die Standardrollen (``system_key``) bestehender Mandanten; benutzerdefinierte Rollen bleiben
unverändert. Neue Mandanten über ``hocx_seed_tenant_roles`` (Katalog = ``SYSTEM_ROLES``).

Bekannte Grenze des Rückbaus: Standardrollen sind bearbeitbar; hat eine Organisation eines dieser Rechte
vorher selbst an Kassier/Leser vergeben, entfernt der Downgrade es mit (nicht unterscheidbar).
"""

import importlib.util
from pathlib import Path

from alembic import op

revision = "2030_kassier_reader_rights"
down_revision = "2020_partner_payer_link"
branch_labels = None
depends_on = None


def _load(filename: str):
    """Frühere Migration als Modul laden (liefen produktiv bzw. ändern sich nicht mehr)."""
    path = Path(__file__).with_name(filename)
    spec = importlib.util.spec_from_file_location(f"hocx_migration_{path.stem}", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


_M1200 = _load("1200_event_attendance.py")
_MTIME = _load("2010_time_tracking.py")

# Standardrollen wie permissions/catalog.json (system_roles): Stand Zeiterfassung plus diese Rechte.
NEW_FOR_ROLE: dict[str, tuple[str, ...]] = {
    # participants.read: vom Kontaktdaten-Recht eingeschlossen (implies); Standardrollen tragen ihre
    # Implikationen ausdrücklich (tests/test_rbac.py::test_implications_are_closed_in_the_standard_roles)
    "kassier": ("participants.read", "participants.contact_details", "projects.read"),
    "reader": ("projects.read",),
}
PREVIOUS_SYSTEM_ROLES: dict[str, tuple[str, ...]] = dict(_MTIME.SYSTEM_ROLES)
SYSTEM_ROLES: dict[str, tuple[str, ...]] = {
    role: (*keys, *(key for key in NEW_FOR_ROLE.get(role, ()) if key not in keys)) for role, keys in PREVIOUS_SYSTEM_ROLES.items()
}


def _quote(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def upgrade() -> None:
    # Nur Zuordnungen (keine Tabellen): die Rechte selbst gibt es seit 1510 bzw. 2000.
    for role, keys in NEW_FOR_ROLE.items():
        for key in keys:
            op.execute(
                "INSERT INTO public.tenant_role_permission (role_id, permission_key) "
                f"SELECT r.id, {_quote(key)} FROM public.tenant_role r WHERE r.system_key = {_quote(role)} "  # sql-ok: Literale aus dieser Migration
                "ON CONFLICT DO NOTHING"
            )
    op.execute(_M1200._seed_function(SYSTEM_ROLES))


def downgrade() -> None:
    op.execute(_M1200._seed_function(PREVIOUS_SYSTEM_ROLES))
    for role, keys in NEW_FOR_ROLE.items():
        for key in keys:
            if key in PREVIOUS_SYSTEM_ROLES.get(role, ()):
                continue
            op.execute(
                "DELETE FROM public.tenant_role_permission p USING public.tenant_role r "
                f"WHERE p.role_id = r.id AND r.system_key = {_quote(role)} AND p.permission_key = {_quote(key)}"  # sql-ok: Literale aus dieser Migration
            )
