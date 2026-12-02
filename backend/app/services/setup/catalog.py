"""Katalog der Einrichtungsschritte (hocX 1.11, Plan 2026-11-30 §2) - die einzige Quelle.

Das Frontend bekommt die Schritte über ``GET /api/setup`` und hält keinen eigenen Katalog. Ein
neuer Schritt braucht nur einen Eintrag hier, eine Ableitungsregel in ``derive.py`` (oder keine:
dann nur von Hand) und Übersetzungen ``setup.steps.<key>.*`` - keine Migration (``step_key`` wird
gegen diesen Katalog geprüft, nicht per CHECK).

Welche Schritte jemand sieht, hängt nur an Berechtigungen und Features, nie an Rollen-Codes:

- Vereinsschritte (``scope="tenant"``) sieht, wer ``settings.manage`` hat. Erledigen darf nur, wer
  zusätzlich die Rechte in ``permissions`` hat; sonst erscheint der Schritt mit ``permitted=false``
  und den fehlenden Rechten.
- Persönliche Schritte (``scope="person"``) gelten je nach ``applies`` für jedes Konto mit Login.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable, Literal

from app.core.features_generated import F
from app.core.permissions import P

GROUPS = ("org", "people", "meet", "files", "modules", "safe", "me")


@dataclass(frozen=True)
class SetupContext:
    """Was die Regeln über das betrachtete Konto wissen müssen (ohne DB-Zugriff)."""

    permissions: frozenset[str]
    features_full: frozenset[str]
    features_read_only: frozenset[str]
    mfa_required: bool

    def can(self, permission: str) -> bool:
        return permission in self.permissions

    @property
    def manages_settings(self) -> bool:
        return self.can(P.SETTINGS_MANAGE)


def _always(_ctx: SetupContext) -> bool:
    return True


def _never(_ctx: SetupContext) -> bool:
    return False


@dataclass(frozen=True)
class Step:
    key: str
    group: str
    scope: Literal["tenant", "person"]
    # Zusätzlich nötige Rechte zum Erledigen (Vereinsschritte: neben settings.manage)
    permissions: tuple[str, ...] = ()
    # Buchbares Feature; ohne -> «Nicht in eurem Abo» (gesperrt, nicht gezählt)
    feature: str | None = None
    # Persönliche Schritte: gilt dieser Schritt für das Konto?
    applies: Callable[[SetupContext], bool] = _always
    # Pflicht: nicht überspringbar und nicht «nicht nötig»
    required: Callable[[SetupContext], bool] = _never
    # «Nicht nötig» erlaubt (AVV: nie)
    not_needed_allowed: bool = True
    # Nur aus den Daten erledigt, nie von Hand (AVV: nur mit echter Annahme)
    derived_only: bool = False
    # Nur von Hand erledigt (keine Ableitung) - gilt im Kartenmodus von Bestandsvereinen als erledigt
    manual_only: bool = False
    # Schritt erst nach diesen Schritten (nur im Modus «wizard» als harte Sperre, Entscheid E2)
    blocked_by: tuple[str, ...] = ()
    # Am Computer einfacher (Mobil: «Link an meine E-Mail»)
    desktop_preferred: bool = False
    # Geschätzte Minuten (Anzeige im Assistenten)
    minutes: int = 1
    # Im Kartenmodus von Bestandsvereinen bei fehlender Ableitung als erledigt werten
    legacy_done_without_data: bool = field(default=False)


def _not_admin(ctx: SetupContext) -> bool:
    return not ctx.manages_settings


def _writer(ctx: SetupContext) -> bool:
    return ctx.can(P.MEETINGS_EDIT) and not ctx.manages_settings


def _cashier(ctx: SetupContext) -> bool:
    return ctx.can(P.FINANCES_MANAGE) and F.FINANCE in ctx.features_full and not ctx.manages_settings


def _mfa_required(ctx: SetupContext) -> bool:
    return ctx.mfa_required


STEPS: tuple[Step, ...] = (
    # ── Organisation ──
    Step("profil", "org", "tenant", minutes=2),
    Step("brand", "org", "tenant", minutes=2),
    # AVV vorgezogen (Plan §2): Import und Einladung erst danach
    Step("avv", "org", "tenant", not_needed_allowed=False, derived_only=True, minutes=1),
    # ── Personen und Zugriff ──
    Step("members", "people", "tenant", permissions=(P.PARTICIPANTS_MANAGE,), blocked_by=("avv",), desktop_preferred=True, minutes=3),
    Step("roles", "people", "tenant", permissions=(P.ACCESS_MANAGE,), legacy_done_without_data=True, minutes=1),
    Step("invite", "people", "tenant", permissions=(P.PARTICIPANTS_MANAGE, P.ACCESS_MANAGE), blocked_by=("avv",), desktop_preferred=True, minutes=2),
    # ── Sitzungen und Termine ──
    Step("cycle", "meet", "tenant", permissions=(P.TEMPLATES_MANAGE,), minutes=1),
    Step("template", "meet", "tenant", permissions=(P.TEMPLATES_MANAGE,), desktop_preferred=True, minutes=1),
    Step("events", "meet", "tenant", permissions=(P.MEETINGS_EDIT,), desktop_preferred=True, minutes=2),
    Step("packages", "meet", "tenant", feature=F.TASK_PACKAGES, minutes=1),
    # ── Ablage ──
    Step("files", "files", "tenant", permissions=(P.FILES_MANAGE,), minutes=1),
    # Entscheid E8: für alle sichtbar, Teilen nur mit photo_sharing (im Schritt selbst)
    Step("photos", "files", "tenant", permissions=(P.PHOTOS_MANAGE,), minutes=1),
    # ── Zusatzmodule ──
    Step("finance", "modules", "tenant", permissions=(P.FINANCES_MANAGE,), feature=F.FINANCE, minutes=2),
    Step("abgabebox", "modules", "tenant", permissions=(P.SUBMISSIONS_MANAGE,), feature=F.ABGABEBOX, minutes=1),
    Step("domain", "modules", "tenant", feature=F.CUSTOM_DOMAIN, minutes=2),
    Step("claude", "modules", "tenant", feature=F.CLAUDE_ACCESS, minutes=1),
    # ── Persönlich ──
    Step("security", "safe", "person", required=_mfa_required, minutes=1),
    Step("mobile", "me", "person", minutes=2),
    Step("mprofile", "me", "person", applies=_not_admin, manual_only=True, minutes=1),
    Step("work", "me", "person", applies=_writer, manual_only=True, minutes=1),
    Step("kasse", "me", "person", applies=_cashier, manual_only=True, minutes=1),
    Step("notify", "me", "person", minutes=1),
)

BY_KEY: dict[str, Step] = {step.key: step for step in STEPS}
TENANT_STEPS = tuple(step for step in STEPS if step.scope == "tenant")
PERSON_STEPS = tuple(step for step in STEPS if step.scope == "person")
STATUSES = ("done", "skipped", "not_needed")


def get(key: str) -> Step | None:
    return BY_KEY.get(key)
