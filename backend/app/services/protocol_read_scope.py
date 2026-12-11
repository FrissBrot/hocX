"""Welche Protokolle ein Konto lesen darf - die EINE Regel als SQL-Bedingung (hocX 1.5.2, Lesekreise 1.15).

Aufgebaut wird der Scope nur über ``AccessService.protocol_read_scope``; ``None`` statt eines Scopes
heisst dort: alle Protokolle des eigenen Mandanten (``meetings.read_drafts``).

Regel für Leser ohne «Entwürfe ansehen» (Lesekreise, Paket K2, Entscheide F4 B / F5 A):

- Protokoll **ohne** Lesekreis (``reading_circle_id IS NULL``): bisherige Regel - eingeschränkte
  Leser (``mode="assigned"``) die zugeordneten Protokolle in jedem Status, übrige Leser
  (``mode="final"``) nur abgeschlossene.
- Protokoll **mit** Lesekreis: allein der Kreis entscheidet - lesbar nur abgeschlossen und nur, wenn
  das Konto Mitglied ist (``circle_ids``: Kreise, in denen die Person direkt oder über eine ihrer
  Rollen steht). Der Kreis sieht keine Entwürfe; eine Zuordnung über die Sitzungsvorlage öffnet ein
  Protokoll mit Lesekreis nicht.

``condition`` (SQL auf einer Protocol-Entität bzw. einem Alias), ``readable`` (IN-Bedingung auf eine
Protokoll-ID-Spalte), ``sql_fragment`` (Text-Abfragen) und ``allows`` (ein bereits geladenes
Objekt) setzen dieselbe Regel um - Listen, Zählungen, Einzelabrufe und der Connector laufen so nie
auseinander. Das Modul hat keine Abhängigkeit zu ``access_service`` (kein Import-Zyklus mit
``todo_visibility``).
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, replace
from typing import Any, Literal

from sqlalchemy import and_, false, or_, select

from app.models.entities import Protocol

# Status eines abgeschlossenen (eingefrorenen) Protokolls (ck_protocol_status).
FINAL_PROTOCOL_STATUS = "abgeschlossen"


@dataclass(frozen=True)
class ProtocolReadScope:
    """Welche Protokolle ein Konto lesen darf, als SQL-Bedingung für Listen - dieselbe Regel wie
    AccessService.can_read_protocol (1.5.2, Verdacht 2)."""

    tenant_id: int | None
    # "none": kein meetings.read; "assigned": eingeschränkter Leser (protocol_ids = zugeordnete
    # Protokolle ohne Lesekreis); "final": nur abgeschlossene
    mode: Literal["none", "assigned", "final"]
    protocol_ids: frozenset[int] = frozenset()
    # Kreise, in denen das Konto Mitglied ist (direkt oder über eine Rolle)
    circle_ids: frozenset[int] = frozenset()
    # Nur abgeschlossene Protokolle, auch für eingeschränkte Leser (Connector, Auskunft)
    final_only: bool = False

    def only_final(self) -> ProtocolReadScope:
        """Derselbe Scope, verschärft auf abgeschlossene Protokolle."""
        return replace(self, final_only=True)

    @property
    def is_empty(self) -> bool:
        return self.tenant_id is None or self.mode == "none"

    def condition(self, protocol: Any = Protocol):
        """SQL-Bedingung «lesbar» auf ``protocol`` (Protocol oder ein Alias davon)."""
        if self.is_empty:
            return false()
        final = protocol.status == FINAL_PROTOCOL_STATUS
        in_circle = protocol.reading_circle_id.in_(sorted(self.circle_ids)) if self.circle_ids else false()
        without_circle = protocol.reading_circle_id.is_(None)
        if self.mode == "assigned":
            assigned = and_(protocol.id.in_(sorted(self.protocol_ids)), without_circle) if self.protocol_ids else false()
            readable = or_(assigned, and_(final, in_circle))
            if self.final_only:
                readable = and_(final, readable)
        else:
            readable = and_(final, or_(without_circle, in_circle))
        return and_(protocol.tenant_id == self.tenant_id, readable)

    def readable(self, protocol_id_column):
        """IN-Bedingung auf eine Spalte mit Protokoll-IDs."""
        if self.is_empty:
            return false()
        return protocol_id_column.in_(select(Protocol.id).where(self.condition(Protocol)))

    def sql_fragment(self, alias: str = "p") -> tuple[str, dict]:
        """Dieselbe Regel für Text-Abfragen: ``alias`` ist eine Protokolltabelle (Spalten id,
        tenant_id, status, reading_circle_id). Liefert « AND …» und die gebundenen Parameter."""
        if self.is_empty:
            return " AND FALSE", {}
        params: dict[str, Any] = {
            "scope_tenant_id": self.tenant_id,
            "scope_final_status": FINAL_PROTOCOL_STATUS,
            "scope_circle_ids": sorted(self.circle_ids) or [0],
        }
        final = f"{alias}.status = :scope_final_status"  # sql-ok: fester Alias aus dem Code
        in_circle = f"{alias}.reading_circle_id = ANY(:scope_circle_ids)"  # sql-ok: fester Alias aus dem Code
        tenant = f"{alias}.tenant_id = :scope_tenant_id"  # sql-ok: fester Alias aus dem Code
        if self.mode == "assigned":
            params["scope_protocol_ids"] = sorted(self.protocol_ids) or [0]
            assigned = f"({alias}.id = ANY(:scope_protocol_ids) AND {alias}.reading_circle_id IS NULL)"  # sql-ok: fester Alias aus dem Code
            readable = f"({assigned} OR ({final} AND {in_circle}))"
            if self.final_only:
                readable = f"({final} AND {readable})"
        else:
            readable = f"({final} AND ({alias}.reading_circle_id IS NULL OR {in_circle}))"  # sql-ok: fester Alias aus dem Code
        return f" AND {tenant} AND {readable}", params

    def allows(self, protocol: Any) -> bool:
        """Ein geladenes Objekt (Attribute ``id``, ``status``, ``reading_circle_id`` und optional
        ``tenant_id``) - dieselbe Regel wie ``condition``. Fehlt ``reading_circle_id``, ist das ein
        Programmierfehler (AttributeError), kein stilles «ohne Kreis»."""
        if self.is_empty:
            return False
        tenant_id = getattr(protocol, "tenant_id", self.tenant_id)
        if tenant_id != self.tenant_id:
            return False
        final = protocol.status == FINAL_PROTOCOL_STATUS
        circle_id = protocol.reading_circle_id
        if circle_id is not None:
            return final and circle_id in self.circle_ids
        if self.mode == "assigned":
            return protocol.id in self.protocol_ids and (final or not self.final_only)
        return final

    def cache_token(self) -> str:
        """Kurzer, stabiler Teil eines Cache-Schlüssels: Ergebnisse nie zwischen Konten mit
        verschiedener Protokollsicht teilen (B-3) - Zuordnungen und Kreise gehören dazu."""
        if self.is_empty:
            return "none"
        parts = [self.mode, "f" if self.final_only else ""]
        if self.mode == "assigned":
            parts.append(",".join(str(i) for i in sorted(self.protocol_ids)))
        parts.append("c" + ",".join(str(i) for i in sorted(self.circle_ids)))
        if self.mode == "final" and not self.circle_ids:
            return "final"
        digest = hashlib.sha256("|".join(parts).encode()).hexdigest()[:16]
        return f"{self.mode}-{digest}"
