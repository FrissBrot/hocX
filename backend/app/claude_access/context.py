"""Werkzeug-Kontext (hocX 1.17, Paket T0): die schmale Schnittstelle, über die Quellen (``sources/``)
und Werkzeuge (``tools/``) den Aufrufer sehen.

Zwei Principals erfüllen sie:

- ``policy.ConnectionPrincipal`` - Claude-Connector (OAuth-Token -> ``ClaudeConnection``), Kanal
  ``connector``. Verhalten wie bis 1.16 (Filter, Maskierung und Limits der Verbindung).
- ``assistant_context.AssistantPrincipal`` - KI-Assistent (Web-Sitzung), Kanal ``assistant``: feste
  Standardfilter, Namensmaskierung immer an (umkehrbar, ein Masker je Frage), eigene Limits.

Quellen und Werkzeuge greifen nie direkt auf ``.connection``, ``.config``, ``.caps`` oder ``.owner``
zu (AST-Test ``tests/test_claude_access_tool_context.py``); alles, was sie brauchen, steht hier. So
laufen beide Wege über **eine** Registry (``tools/registry.py``, Feld ``channels``), **eine**
Ausführung (``executor.run_tool``) und **eine** Nachprüfung (``policy.emit``).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal, Protocol, runtime_checkable

if TYPE_CHECKING:
    from sqlalchemy.orm import Session

    from app.claude_access.masking import Masker
    from app.core.security import CurrentUser
    from app.services.content_access import Clearance

ToolChannel = Literal["connector", "assistant"]
# Rechte, die nur als Lesenachweis gelten (siehe ToolContext.read_proofs)
# 1.19: participants.read (Personen-Stammdaten), participants.manage (Rollen auf der Personenseite) und
# access.manage (Zugriffe anderer Personen; nur mit MFA-Nachweis der Sitzung, build_assistant_principal)
# 1.19 (KI-Werkzeuge für Neuheiten): partners.read (Geschäftspartner und Zahler, Werkzeug ``finance_partners``)
READ_PROOF_PERMISSIONS: frozenset[str] = frozenset({"meetings.edit", "participants.read", "participants.manage", "access.manage",
                                                    "partners.read"})
TOOL_CHANNELS: tuple[str, ...] = ("connector", "assistant")


@dataclass(frozen=True)
class Budget:
    """Grössen je Kanal: Zeichen je Werkzeugantwort (``emit`` kürzt darauf) und Zeilen je Liste."""

    response_chars: int
    list_rows: int


@runtime_checkable
class ToolContext(Protocol):
    # Kanal der Klassifizierung (Katalog ``classification.channels``) und der Registry
    channel: ToolChannel
    # Gekürzter Benutzer (nur Leserechte der Allowlist des Kanals, nie MFA-Nachweis)
    user: CurrentUser
    # Grund, der jeden Werkzeugaufruf sperrt (None = frei)
    blocked_reason: str | None
    # Limit-Reservierungen dieses Aufrufs (Bilder/Originale), die der Executor zurückbucht
    reservations: list
    # Lesenachweise (1.17, Paket W): Rechte der vollen Rolle, die ein Werkzeug als Leserecht verlangt,
    # die aber nie in den gekürzten Benutzer kommen (sonst wirkten sie auf Leseregeln der App) -
    # heute nur ``meetings.edit`` für Listen (die App zeigt Listen nur damit). ``executor.run_tool``
    # prüft ``READ_PROOF_PERMISSIONS`` hier statt am gekürzten Benutzer.
    read_proofs: frozenset[str]

    @property
    def tenant_id(self) -> int: ...

    @property
    def clearance(self) -> Clearance:
        """Höchste Stufe, die der Kanal ausgibt (connector und assistant: höchstens «intern»)."""
        ...

    @property
    def limit_key(self) -> str | int:
        """Subjekt der Mengenlimits in Redis (Verbindung bzw. Person im Assistenten)."""
        ...

    @property
    def budget(self) -> Budget: ...

    @property
    def language(self) -> str:
        """Sprache für gerenderte Inhalte (Protokoll-Markdown)."""
        ...

    @property
    def originals_allowed(self) -> bool: ...

    @property
    def names_forced(self) -> bool:
        """Namensmaskierung ist nicht abwählbar (Organisation erzwingt sie bzw. Assistent immer)."""
        ...

    @property
    def tenant_name(self) -> str: ...

    def area_denial(self, area: str) -> str | None:
        """Warum ``area`` gerade nicht abrufbar ist (None = erlaubt)."""
        ...

    def tenant_allows(self, area: str) -> bool:
        """Obergrenze der Organisation für den Kanal (ohne Leserecht und Filter)."""
        ...

    def filters(self, area: str) -> Any:
        """Filter des Bereichs (``config_schema.*Filter``) oder None (Bereich gibt nichts frei)."""
        ...

    def mask_names_for(self, area: str) -> bool: ...

    def masker(self, db: Session) -> Masker:
        """Masker für diese Antwort (Connector: je Aufruf neu, Assistent: einer je Frage)."""
        ...

    def self_description(self) -> dict[str, Any]:
        """Kopf der Übersichtswerkzeuge (``hocx_overview``, ``hocx_whoami``)."""
        ...

    def filter_summary(self, db: Session) -> dict[str, Any]:
        """Zusammenfassung der Filter je Bereich für ``hocx_overview``."""
        ...
