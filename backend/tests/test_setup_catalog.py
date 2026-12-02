"""Einrichtung 1.11: Katalog - Schritte je Rechte- und Feature-Kombination, gesperrt, neu im Abo,
Downgrade, Pflichtschritte. Ohne Datenbank (Regeln über SetupContext und ein Mandanten-Stub)."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from app.core.permissions import SYSTEM_ROLE_PERMISSIONS, expand
from app.services.setup import catalog
from app.services.setup.catalog import SetupContext
from app.services.setup.service import _Tenant, _evaluate, _next_steps, _progress

STARTED = datetime(2026, 12, 1, tzinfo=UTC)
ALL_FEATURES = frozenset({"finance", "abgabebox", "custom_domain", "task_packages", "custom_roles", "photo_sharing", "claude_access"})


def _perms(role: str) -> frozenset[str]:
    return frozenset(str(key) for key in expand({str(key) for key in SYSTEM_ROLE_PERMISSIONS[role]}))


def _ctx(role: str = "admin", *, features=ALL_FEATURES, read_only=frozenset(), mfa=False, permissions=None) -> SetupContext:
    return SetupContext(permissions=permissions if permissions is not None else _perms(role), features_full=frozenset(features),
                        features_read_only=frozenset(read_only), mfa_required=mfa)


def _tenant(mode: str = "wizard", enabled: dict | None = None) -> _Tenant:
    return _Tenant(row=SimpleNamespace(setup_mode=mode, setup_started_at=STARTED), enabled_at=enabled or {})


def _eval(key: str, ctx: SetupContext, *, tenant=None, done=False, manual=None, legacy=False, statuses=None):
    return _evaluate(catalog.get(key), ctx=ctx, tenant=tenant or _tenant(), derived=(done, None), manual=manual,
                     legacy=legacy, statuses=statuses or {}, names={})


def _person_keys(ctx: SetupContext) -> list[str]:
    return [step.key for step in catalog.PERSON_STEPS if step.applies(ctx)]


def test_catalog_keys_are_unique_and_fit_the_db_check():
    keys = [step.key for step in catalog.STEPS]
    assert len(keys) == len(set(keys))
    assert all(step.group in catalog.GROUPS for step in catalog.STEPS)
    assert all(key.isidentifier() and key.islower() and len(key) <= 40 for key in keys)
    assert [step.key for step in catalog.TENANT_STEPS][:3] == ["profil", "brand", "avv"]  # AVV vorgezogen


def test_person_steps_depend_on_permissions_not_role_codes():
    assert _person_keys(_ctx("admin")) == ["security", "mobile", "notify"]
    assert _person_keys(_ctx("writer")) == ["security", "mobile", "mprofile", "work", "notify"]
    assert _person_keys(_ctx("kassier")) == ["security", "mobile", "mprofile", "kasse", "notify"]
    assert _person_keys(_ctx("reader")) == ["security", "mobile", "mprofile", "notify"]
    # Eigene Rolle mit finances.manage, aber ohne Feature «finance»: kein Kassen-Schritt
    custom = frozenset({"finances.manage", "finances.read"})
    assert "kasse" not in _person_keys(_ctx(permissions=custom, features=ALL_FEATURES - {"finance"}))
    assert "kasse" in _person_keys(_ctx(permissions=custom))


def test_step_without_feature_is_locked_and_not_counted():
    ctx = _ctx(features=ALL_FEATURES - {"finance"})
    step = _eval("finance", ctx)
    assert step["feature_state"] == "locked" and step["permitted"] is False
    assert _progress([step]) == {"done": 0, "total": 0, "open": 0}
    assert _next_steps([step], limit=3, derivable_only=False) == []


def test_feature_booked_after_setup_start_is_new_and_first():
    tenant = _tenant(enabled={"finance": STARTED + timedelta(days=3), "abgabebox": STARTED - timedelta(days=3)})
    ctx = _ctx()
    finance = _eval("finance", ctx, tenant=tenant)
    abgabebox = _eval("abgabebox", ctx, tenant=tenant)
    assert finance["feature_state"] == "new" and abgabebox["feature_state"] == "included"
    assert _next_steps([abgabebox, finance], limit=1, derivable_only=False) == ["finance"]
    # Erledigt ist nicht mehr «neu»
    assert _eval("finance", ctx, tenant=tenant, done=True)["feature_state"] == "included"


def test_downgrade_hides_open_steps_but_keeps_done_ones():
    ctx = _ctx(features=ALL_FEATURES - {"task_packages"}, read_only={"task_packages"})
    assert _eval("packages", ctx) is None
    assert _eval("packages", ctx, done=True)["status"] == "done"


def test_tenant_step_permission_hint():
    custom = frozenset({"settings.manage"})
    step = _eval("members", _ctx(permissions=custom))
    assert step["permitted"] is False and step["missing_permissions"] == ["participants.manage"]
    assert _eval("members", _ctx())["permitted"] is True


def test_required_and_not_needed_rules():
    avv = _eval("avv", _ctx())
    assert avv["can_mark_not_needed"] is False and avv["can_skip"] is False
    security = _eval("security", _ctx(mfa=True))
    assert security["required"] is True and security["can_skip"] is False and security["can_mark_not_needed"] is False
    assert _eval("security", _ctx(mfa=False))["can_skip"] is True


def test_derived_done_beats_manual_status_and_legacy_fills_manual_only_steps():
    manual = SimpleNamespace(status="not_needed", set_by_user_id=None, set_at=STARTED, choice={})
    assert _eval("files", _ctx(), done=True, manual=manual)["source"] == "derived"
    assert _eval("files", _ctx(), manual=manual)["status"] == "not_needed"
    writer = _ctx("writer")
    assert _eval("work", writer, legacy=True)["status"] == "done"
    assert _eval("work", writer, legacy=False)["status"] == "open"
    assert _eval("roles", _ctx(), legacy=True)["status"] == "done"
    assert _eval("cycle", _ctx(), legacy=True)["status"] == "open"  # ableitbar: bleibt offen


def test_avv_blocks_members_and_invite_only_in_wizard_mode():
    ctx = _ctx()
    assert _eval("members", ctx, tenant=_tenant("wizard"), statuses={"avv": "open"})["blocked"] is True
    assert _eval("members", ctx, tenant=_tenant("wizard"), statuses={"avv": "done"})["blocked"] is False
    assert _eval("invite", ctx, tenant=_tenant("card"), statuses={"avv": "open"})["blocked"] is False
