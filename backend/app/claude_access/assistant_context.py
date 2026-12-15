"""Werkzeug-Kontext des KI-Assistenten (hocX 1.17, Paket T0; Plan A2 1.2/1.4).

``AssistantPrincipal`` erfüllt ``context.ToolContext`` für den Kanal ``assistant``:

- **Identität:** die Web-Sitzung der Person (``build_current_user`` frisch je Frage), gekürzt auf
  ``ASSISTANT_READ_ALLOWLIST`` und den Kanal ``assistant`` (``rights.cut_user``) - nie MFA-Nachweis.
- **Stufe:** eigener Kanal ``assistant`` im Katalog, höchstens «intern». Ein Opt-in «vertraulich»
  des Connectors (Kanal ``connector``, K8) öffnet den Assistenten nie mit.
- **Filter:** keine Verbindung, darum feste Standardfilter: alles, was die Person in der App bis
  «intern» sieht - abgeschlossene Protokolle, sichtbare Pendenzen (offen und erledigt), Termine,
  Dateien der Standardquellen (Ablage, Protokollanhänge; ohne Word-Importe, Abgaben und Cloud-
  Importe). Keine Fotos und keine Abgaben (Inhalte Aussenstehender, Plan A2 1.3).
- **Namen:** immer maskiert, nicht abschaltbar (Entscheid Nutzer 14.12.2026). Ein Masker je Frage
  (``masker``): «Person 3» bedeutet über alle Werkzeugaufrufe dieselbe Person, ``unmask`` setzt die
  Namen in der Antwort an die Person wieder ein (die Namen gehen nie an den Anbieter).
- **Limits:** eigenes Subjekt je Person (``assistant:<Mandant>:<Person>``), kleineres Budget je
  Werkzeugantwort (Plan A2 2.2: ~6'000 Zeichen, Listen höchstens 15 Zeilen).
- **Datenbank:** die Werkzeug-Phase läuft in ``tool_db_role.tool_session`` unter der Rolle
  ``hocx_connector`` (zweite Linie, Migration 1590); ``executor.run_tool`` lehnt Aufrufe des Kanals
  ohne diese Bindung ab.
- **Rückersetzung (offen für A2):** ``unmask`` ersetzt jeden vergebenen Platzhalter, auch einen, der
  wörtlich in Daten steht, und Namen werden roh eingesetzt - A2 zeigt die Antwort als Text (escaped)
  und vergibt Platzhalter nur für tatsächlich ausgelieferte Objekte.

Paket T0 baut nur den Kontext. Wer ihn wann baut (Freigabe-Kette, zweites Opt-in, Recht
``assistant.data``, Bereichsauswahl der Organisation), kommt mit Paket A2.
"""
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy.orm import Session

from app.claude_access.config_schema import EventFilter, FileFilter, ProtocolFilter, TodoFilter
from app.claude_access.constants import AREA_PERMISSION
from app.claude_access.context import READ_PROOF_PERMISSIONS, Budget
from app.claude_access.masking import Masker, masker_for_tenant
from app.claude_access.rights import cut_user
from app.core.permissions import P
from app.core.security import CurrentUser

# Leserechte des Assistenten: wie der Connector, aber ohne Fotos und Abgaben (Plan A2 1.4). Nie
# finances.*, fines.*, participants.*, meetings.read_drafts, settings.*, data.export. ``meetings.edit``
# (Listen) gilt nur als Lesenachweis (``read_proofs``, Paket W), nie im gekürzten Benutzer.
ASSISTANT_READ_ALLOWLIST: frozenset[str] = frozenset({P.MEETINGS_READ.value, P.FILES_READ.value, P.TODOS_READ_ALL.value})
# Bereiche, die der Kanal überhaupt kennt
ASSISTANT_AREAS: tuple[str, ...] = ("protocols", "todos", "events", "files")
ASSISTANT_BUDGET = Budget(response_chars=6_000, list_rows=15)

# Feste Standardfilter (keine Verbindung): alles, was die Person in der App bis «intern» sieht
_FILTERS: dict[str, Any] = {
    "protocols": ProtocolFilter(all_templates=True, mask_names=True),
    "todos": TodoFilter(all_todos=True, only_open=False, mask_names=True),
    "events": EventFilter(all_events=True, mask_names=True),
    "files": FileFilter(all_files=True, mask_names=True, exclude_cloud_imports=True),
}


@dataclass
class AssistantPrincipal:
    """Werkzeug-Kontext einer Assistenten-Frage (Kanal ``assistant``)."""

    user: CurrentUser
    # Bereiche, die die Organisation für Datenfragen erlaubt (Teilmenge von ASSISTANT_AREAS)
    areas: frozenset[str]
    language: str = "de"
    # Sperre der ganzen Frage (z. B. «Datenfragen aus»); None = frei
    blocked_reason: str | None = None
    reservations: list = field(default_factory=list, repr=False, compare=False)
    # Lesenachweise aus der vollen Rolle (context.READ_PROOF_PERMISSIONS), nie im gekürzten Benutzer
    read_proofs: frozenset[str] = frozenset()
    channel: str = field(default="assistant", init=False)
    _masker: Masker | None = field(default=None, init=False, repr=False, compare=False)

    @property
    def tenant_id(self) -> int:
        return self.user.current_tenant_id

    @property
    def clearance(self):
        from app.services.content_access import clearance_for

        return clearance_for(self.user, "assistant")

    @property
    def limit_key(self) -> str:
        return f"assistant:{self.tenant_id}:{self.user.user_id}"

    @property
    def budget(self) -> Budget:
        return ASSISTANT_BUDGET

    @property
    def originals_allowed(self) -> bool:
        return False

    @property
    def names_forced(self) -> bool:
        return True

    @property
    def tenant_name(self) -> str:
        # Der Name der Organisation geht nie an den Anbieter (Plan A2 1.4, Minimaldaten)
        return ""

    def tenant_allows(self, area: str) -> bool:
        return area in ASSISTANT_AREAS and area in self.areas

    def area_denial(self, area: str) -> str | None:
        if self.blocked_reason is not None:
            return self.blocked_reason
        if area not in ASSISTANT_AREAS:
            return "area_not_in_channel"
        if area not in self.areas:
            return "area_capped"
        if not self.user.can(AREA_PERMISSION[area]):
            return "permission_missing"
        return None

    def filters(self, area: str):
        return _FILTERS.get(area) if area in self.areas else None

    def mask_names_for(self, area: str) -> bool:
        # Immer an, nicht abschaltbar (Entscheid 14.12.2026)
        return True

    def masker(self, db: Session) -> Masker:
        """Ein Masker je Frage: dieselbe Nummer für dieselbe Person über alle Werkzeugaufrufe."""
        if self._masker is None:
            self._masker = masker_for_tenant(db, self.tenant_id)
        return self._masker

    def mask(self, db: Session, text: str | None) -> str:
        """Text an den Anbieter (z. B. die Frage selbst) mit demselben Masker wie die Werkzeuge."""
        return self.masker(db).mask(text)

    def unmask(self, text: str | None) -> str:
        """Antwort an die Person: Platzhalter dieser Frage wieder durch Namen ersetzen."""
        if self._masker is None:
            return text or ""
        return self._masker.unmask(text)

    def self_description(self) -> dict[str, Any]:
        return {}

    def filter_summary(self, db: Session) -> dict[str, Any]:
        return {"areas": [area for area in ASSISTANT_AREAS if area in self.areas]}


def build_assistant_principal(full_user: CurrentUser, *, areas: Iterable[str],
                              blocked_reason: str | None = None) -> AssistantPrincipal:
    """Kontext aus der Sitzung (``full_user`` frisch aus ``build_current_user``). ``areas``: von der
    Organisation erlaubte Bereiche (Pflicht, kein Standard «alle»); alles ausserhalb von
    ``ASSISTANT_AREAS`` fällt weg. Werkzeuge laufen nur in ``tool_db_role.tool_session``
    (``executor.run_tool`` lehnt sonst ab)."""
    user = cut_user(full_user, allowlist=ASSISTANT_READ_ALLOWLIST, channel="assistant")
    allowed = frozenset(area for area in areas if area in ASSISTANT_AREAS)
    proofs = frozenset(permission for permission in READ_PROOF_PERMISSIONS if full_user.can(P(permission)))
    return AssistantPrincipal(user=user, areas=allowed, language=full_user.preferred_language or "de",
                              blocked_reason=blocked_reason, read_proofs=proofs)
