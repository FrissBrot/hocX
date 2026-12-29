"""Werkzeug-Kontext des KI-Assistenten (hocX 1.17, Paket T0; Plan A2 1.2/1.4).

``AssistantPrincipal`` erfüllt ``context.ToolContext`` für den Kanal ``assistant``:

- **Identität:** die Web-Sitzung der Person (``build_current_user`` frisch je Frage), gekürzt auf
  ``ASSISTANT_READ_ALLOWLIST`` und den Kanal ``assistant`` (``rights.cut_user``) - nie MFA-Nachweis.
- **Stufe:** eigener Kanal ``assistant`` im Katalog, höchstens «intern». Ein Opt-in «vertraulich»
  des Connectors (Kanal ``connector``, K8) öffnet den Assistenten nie mit.
- **Filter:** keine Verbindung, darum feste Standardfilter: alles, was die Person in der App bis
  «intern» sieht - abgeschlossene Protokolle, sichtbare Pendenzen (offen und erledigt), Termine,
  Dateien der Standardquellen (Ablage, Protokollanhänge; ohne Abgaben und Cloud-Importe). Keine Fotos und keine Abgaben (Inhalte Aussenstehender, Plan A2 1.3).
- **Pseudonymisierung (Paket ANON, ``anon.py``):** immer an, nicht abschaltbar (Grundsatz 14.12.2026).
  Ein ``Pseudonymizer`` je Frage (``masker``): typisierte Platzhalter («[Person 3]», «[Betrag 1]» …)
  bedeuten über alle Werkzeugaufrufe und die Frage dasselbe; ``policy.emit`` schickt jedes
  Werkzeugergebnis zentral hindurch, ``unmask`` setzt in der Antwort nur gesendete Platzhalter wieder
  ein. Was ANON kennen muss (``KnownEntities``: Personen, Übernamen, Organisation, Partner, Adressen,
  Geburtsdaten), lädt der Aufrufer mit der App-Rolle **vor** der Werkzeug-Phase
  (``anon.load_known_entities``) - ``hocx_connector`` darf Kontaktdaten nicht lesen.
- **Limits:** eigenes Subjekt je Person (``assistant:<Mandant>:<Person>``), kleineres Budget je
  Werkzeugantwort (Plan A2 2.2: ~6'000 Zeichen, Listen höchstens 15 Zeilen).
- **Datenbank:** die Werkzeug-Phase läuft in ``tool_db_role.tool_session`` unter der eigenen Rolle
  ``hocx_assistant`` (zweite Linie, Migration 1620); ``executor.run_tool`` lehnt Aufrufe des Kanals
  ohne diese Bindung ab.
- **Vertraulich (A2):** nur wenn die Organisation es erlaubt UND die Person die Frage bestätigt hat
  (``confidential_level=2``) - dann Stufe höchstens «vertraulich», nie über der App-Stufe der Sitzung
  (MFA-Nachweis), Werkzeug-Session mit ``level=2``. Sonst unverändert «intern».
- **Quellen und Zahlen (A2):** ``annotate_output`` (aus ``policy.emit``) gibt jeder Quellenangabe
  eine Kennung je Frage (``q1`` …) und jedem Zahlenblock eine (``z1`` …) und merkt sich Titel, Datum,
  relativen Pfad bzw. die Zahlen - daraus baut hocX Quellen-Chips und die Zahlen-Karte, das Modell
  nennt nur Kennungen.
- **Rückersetzung:** kollisionssicher (interne Tokens mit Zufallskennung, wörtliche «[Person 3]» in
  Daten werden entschärft), nur für tatsächlich gesendete Platzhalter; A2 zeigt die Antwort als Text
  (``unmask(..., escape=…)`` für eine andere Anzeige).

Wer ihn wann baut (Freigabe-Kette, zweites Opt-in, Recht ``assistant.data``, Bereichsauswahl der
Organisation): ``app/assistant/data_service.py`` (Paket A2).
"""
from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass, field, replace
from typing import Any

from sqlalchemy.orm import Session

from app.claude_access.config_schema import EventFilter, FileFilter, ProtocolFilter, TodoFilter
from app.claude_access.constants import AREA_PERMISSION
from app.claude_access.context import READ_PROOF_PERMISSIONS, Budget
from app.claude_access.anon import KnownEntities, Pseudonymizer
from app.claude_access.rights import cut_user
from app.claude_access.source_anchor import ANCHOR_KEY
from app.core.permissions import P
from app.core.security import CurrentUser

# Rückmeldung/Anwesenheit je Person an einem Termin (1.19, Entscheid A2): nur mit «Anwesenheit führen» der vollen
# Rolle - gilt nur als Lesenachweis (``sources/events.attendance_rows``, Werkzeug ``event_get``), nie im gekürzten
# Benutzer. Ohne das Recht nur die Zahlen (wie ``attendance_stats``).
ATTENDANCE_PROOFS: frozenset[str] = frozenset({P.ATTENDANCE_MANAGE.value})
# Leserechte des Assistenten: wie der Connector, aber ohne Fotos und Abgaben (Plan A2 1.4). Seit 1.18
# (Paket FK) zusätzlich ``finances.read`` - ausschliesslich, damit das Werkzeug ``finance_numbers``
# angeboten wird, wenn die Organisation «Fragen zu Finanzzahlen» eingeschaltet und die Person Leserecht
# Finanzen hat; das Werkzeug liefert nur Aggregate (keine Buchungen/Personen/IBAN) und liest nur die
# beiden Sichten der Rolle ``hocx_assistant`` (1780), nie die Finanz-Basistabellen. Nie fines.*,
# participants.*, meetings.read_drafts, settings.*, data.export. ``meetings.edit`` (Listen) gilt nur als
# Lesenachweis (``read_proofs``, Paket W), nie im gekürzten Benutzer.
# 1.19 (P9): ``projects.read`` - Werkzeuge ``projects_list``/``project_get`` (Sicht wie die App: Kreis, Leitung,
# Stufe); ``projects.manage`` gilt nur als Lesenachweis für «alle Kreise» (``PROJECT_SCOPE_PROOFS``), nie im gekürzten
# Benutzer (es ist ein Schreibrecht).
ASSISTANT_READ_ALLOWLIST: frozenset[str] = frozenset(
    {P.MEETINGS_READ.value, P.FILES_READ.value, P.TODOS_READ_ALL.value, P.FINANCES_READ.value, P.PROJECTS_READ.value,
     # 1.20 (N8): «Mein Konto» - nur die eigenen Einstellungen und Zahlen, kein Leserecht auf Inhalte der App
     P.ASSISTANT_DATA.value}
)
# Abgaben-Stand (1.20, N4, Entscheid A4 b): nur Stand und Zahlen, nie Inhalte. ``submissions.read`` der vollen Rolle gilt
# nur als Lesenachweis (der Connector hat das Recht im gekürzten Benutzer, der Assistent nie)
SUBMISSION_PROOFS: frozenset[str] = frozenset({P.SUBMISSIONS_READ.value})
# Projekte (1.19, P9): wer Projekte verwaltet, sieht in der App alle Kreise (``project_service.scope_for``) - im
# Assistenten nur als Lesenachweis für diese Sicht (``sources/projects.scope``), nie als Recht eines Werkzeugs.
PROJECT_SCOPE_PROOFS: frozenset[str] = frozenset({P.PROJECTS_MANAGE.value})
# Bildtext im Bereich Dateien (Entscheid 22.12.2026, 1.19): erkannten Text von Bildern aus Dateien liest der
# Assistent nur, wenn die Person Fotos sehen darf (wie in der App). ``photos.read`` gilt dafür nur als
# Lesenachweis (``read_proofs``, geprüft in ``sources/files._verify_ocr_images``), nie im gekürzten Benutzer -
# sonst sähen andere Leseregeln Fotos. Kein Werkzeug hat ``photos.read`` als Recht im Kanal assistant.
IMAGE_TEXT_PROOFS: frozenset[str] = frozenset({P.PHOTOS_READ.value})
# Bereiche, die der Kanal überhaupt kennt (1.18: «finance», nur Aggregat-Zahlen, eigener Org-Schalter)
# 1.19: «people» (Personen-Stammdaten, Lesenachweis participants.read) und «access» (Zugriffe anderer
# Personen, Lesenachweis access.manage mit MFA-Nachweis) - beide folgen den Rechten der Person in der App,
# kein eigener Org-Bereich (``settings_service.data_access``)
# 1.19 (P9): «projects» folgt ebenfalls den Rechten der Person (projects.read, Abo-Funktion «projects»)
# 1.20: «account» (eigenes Konto/Organisation, N8) und «submission_status» (Abgaben-Stand ohne Inhalte, N4) folgen
# ebenfalls den Rechten der Person
ASSISTANT_AREAS: tuple[str, ...] = ("protocols", "todos", "events", "files", "finance", "people", "access", "projects",
                                    "account", "submission_status")
ASSISTANT_BUDGET = Budget(response_chars=6_000, list_rows=15)
# Stufe L («Gründlicher», Plan 2.2): Listen bis 30 Zeilen; die Zeichen wachsen mit, sonst kürzte ``emit``
# eine Liste mit 30 Zeilen wieder ab (Deckel der Eingabe-Tokens von L: 150'000)
ASSISTANT_BUDGET_DEEP = Budget(response_chars=12_000, list_rows=30)

# Feste Standardfilter (keine Verbindung): alles, was die Person in der App bis «intern» sieht
_FILTERS: dict[str, Any] = {
    "protocols": ProtocolFilter(all_templates=True, mask_names=True),
    "todos": TodoFilter(all_todos=True, only_open=False, mask_names=True),
    "events": EventFilter(all_events=True, mask_names=True),
    "files": FileFilter(all_files=True, mask_names=True, exclude_cloud_imports=True),
}


@dataclass(frozen=True)
class AccessViewer:
    """Was ``role_service.ensure_can_manage_account`` von der fragenden Person braucht (Schutzregel 1 für
    ``person_access``/``access_who``): ihre vollen Rechte, Reichweiten und Stufe - nur zum Vergleich, nie
    als Recht eines Werkzeugs (die Werkzeuge laufen weiter mit dem gekürzten Benutzer)."""

    permissions: frozenset[str]
    assigned_only: frozenset[str]
    max_classification: int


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
    # Pseudonymisierung dieser Frage (ANON); Pflicht, siehe build_assistant_principal
    # (ohne: kein Werkzeugergebnis geht hinaus, ``policy.outgoing_anonymizer``)
    pseudonymizer: Pseudonymizer | None = field(default=None, repr=False, compare=False)
    # A2: 2 = vertrauliche Inhalte für diese Frage bestätigt (Opt-in der Organisation + Klick), sonst 1
    confidential_level: int = 1
    # A2: eigenes Limit-Subjekt für die stille Nachprüfung «welche vertraulichen Objekte kämen dazu»
    limit_suffix: str = ""
    # A2: Quellen (q1 …) und Zahlenblöcke (z1 …) dieser Frage, von annotate_output gefüllt
    sources: dict[str, dict[str, Any]] = field(default_factory=dict, repr=False, compare=False)
    numbers: dict[str, dict[str, Any]] = field(default_factory=dict, repr=False, compare=False)
    current_tool: str | None = None
    # Stufe L («Gründlicher»): grösseres Budget je Werkzeugergebnis (``data_service`` setzt es beim Hochstufen)
    deep: bool = False
    # Verlauf (1630): (Bereich, Kennung) jedes Objekts, das tatsächlich an den Anbieter ging
    # (``policy.emit`` nach Nachprüfung, Stufe und ANON) - für die erneute Prüfung beim Öffnen
    emitted: list[tuple[str, Any]] = field(default_factory=list, repr=False, compare=False)
    # 1.19: nur mit Lesenachweis access.manage (sonst None); Zugriffsabfragen dieser Frage fürs Audit
    access_viewer: AccessViewer | None = field(default=None, repr=False, compare=False)
    access_lookups: list[tuple[str, int | None, str | None]] = field(default_factory=list, repr=False, compare=False)
    # 1.20 (N8/N4): Angaben, die hocX mit der App-Sitzung bestimmt (Konto, Abo, Kontingent bzw. lesbare Abgaben) -
    # ``data_service`` setzt sie; die Werkzeuge lesen nur diese festen Werte, nie Tabellen der App
    facts: Callable[[], dict[str, Any]] | None = field(default=None, repr=False, compare=False)
    submission_scope: Callable[[], set[int] | None] | None = field(default=None, repr=False, compare=False)
    channel: str = field(default="assistant", init=False)

    def record_access_lookup(self, kind: str, person_id: int | None, area: str | None) -> None:
        if len(self.access_lookups) < 20:
            self.access_lookups.append((kind, person_id, area))

    def record_emitted(self, items) -> None:
        for area, public_id in items:
            if (area, public_id) not in self.emitted:
                self.emitted.append((area, public_id))

    @property
    def tenant_id(self) -> int:
        return self.user.current_tenant_id

    @property
    def clearance(self):
        from app.services.content_access import Clearance, clearance_for

        base = clearance_for(self.user, "assistant")
        if self.confidential_level < 2:
            return base
        # Bestätigte Frage: höchstens «vertraulich» und nie über der App-Stufe der Sitzung (der gekürzte
        # Benutzer trägt dafür Rollenstufe und MFA-Nachweis der Sitzung, siehe build_assistant_principal)
        app_level = clearance_for(self.user, "app").max_level
        return Clearance(tenant_id=base.tenant_id, user_id=base.user_id, channel="assistant",
                         max_level=min(app_level, CONFIDENTIAL_LEVEL), role_level=base.role_level)

    @property
    def limit_key(self) -> str:
        return f"assistant{self.limit_suffix}:{self.tenant_id}:{self.user.user_id}"

    @property
    def budget(self) -> Budget:
        return ASSISTANT_BUDGET_DEEP if self.deep else ASSISTANT_BUDGET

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
        permission = AREA_PERMISSION[area]
        if permission.value in READ_PROOF_PERMISSIONS:
            # «people»/«access» (1.19): Recht der vollen Rolle als Lesenachweis, nie im gekürzten Benutzer
            if permission.value not in self.read_proofs:
                return "permission_missing"
        elif not self.user.can(permission):
            return "permission_missing"
        return None

    def filters(self, area: str):
        return _FILTERS.get(area) if area in self.areas else None

    def mask_names_for(self, area: str) -> bool:
        # Immer an, nicht abschaltbar (Entscheid 14.12.2026)
        return True

    def masker(self, db: Session) -> Pseudonymizer:
        """Ein Pseudonymisierer je Frage: dieselbe Nummer für dasselbe Objekt über alle Werkzeugaufrufe."""
        if self.pseudonymizer is None:
            raise RuntimeError("AssistantPrincipal ohne Pseudonymisierung (build_assistant_principal mit known=…)")
        return self.pseudonymizer

    def mask(self, db: Session, text: str | None) -> str:
        """Text an den Anbieter (z. B. die Frage selbst): pseudonymisiert, sichtbar, als gesendet gemerkt."""
        return self.masker(db).outgoing(text)

    def unmask(self, text: str | None, *, escape=None) -> str:
        """Antwort an die Person: gesendete Platzhalter dieser Frage wieder durch Klartext ersetzen."""
        if self.pseudonymizer is None:
            return text or ""
        return self.pseudonymizer.unmask(text, escape=escape)

    def self_description(self) -> dict[str, Any]:
        return {}

    def annotate_output(self, data: Any) -> Any:
        """Kennungen je Frage an Quellen (``quelle`` -> ``kennung: q1``) und Zahlenblöcke (``zahlen`` ->
        ``kennung: z1``) - vor ANON, damit die gemerkten Titel die internen Tokens tragen (Anzeige über
        ``unmask``). Gibt eine Kopie zurück."""
        def walk(value: Any) -> Any:
            if isinstance(value, list):
                return [walk(item) for item in value]
            if not isinstance(value, dict):
                return value
            # Reihenfolge der Schlüssel bleibt (``emit`` kürzt am Ende: Zahlen und Quellen, die eine Quelle
            # bewusst früh liefert, dürfen nicht hinter lange Listen rutschen)
            result = {}
            for key, item in value.items():
                if key == "quelle":
                    if isinstance(item, dict) and isinstance(item.get("pfad"), str):
                        kennung = f"q{len(self.sources) + 1}"
                        self.sources[kennung] = {"title": item.get("titel"), "date": item.get("datum"), "path": item["pfad"],
                                                 "tool": self.current_tool}
                        # Fundstellen-Anker (1.19): Rohtext bleibt bei hocX, geht nie an den Anbieter
                        if isinstance(item.get(ANCHOR_KEY), dict):
                            self.sources[kennung]["anchor"] = item[ANCHOR_KEY]
                        result[key] = {**{name: entry for name, entry in item.items() if name != ANCHOR_KEY}, "kennung": kennung}
                    else:
                        result[key] = walk(item)
                elif key == "zahlen":
                    flat = _flat_numbers(item) if isinstance(item, dict) else {}
                    if flat:
                        kennung = f"z{len(self.numbers) + 1}"
                        self.numbers[kennung] = {"values": flat, "stand": value.get("stand"), "tool": self.current_tool}
                        result[key] = {"kennung": kennung, **item}
                    else:
                        result[key] = walk(item) if not isinstance(item, dict) else item
                else:
                    result[key] = walk(item)
            return result

        return walk(data)

    def filter_summary(self, db: Session) -> dict[str, Any]:
        return {"areas": [area for area in ASSISTANT_AREAS if area in self.areas]}


CONFIDENTIAL_LEVEL = 2


def _flat_numbers(numbers: dict[str, Any], prefix: str = "") -> dict[str, float | int]:
    """Zahlen eines Blocks als ``{"anwesenheit.anwesend": 3}`` (nur Zahlen, keine Listen)."""
    flat: dict[str, float | int] = {}
    for key, value in numbers.items():
        name = f"{prefix}{key}"
        if isinstance(value, bool) or value is None:
            continue
        if isinstance(value, (int, float)):
            flat[name] = value
        elif isinstance(value, dict):
            flat.update(_flat_numbers(value, f"{name}."))
    return flat


def build_assistant_principal(full_user: CurrentUser, *, areas: Iterable[str], known: KnownEntities,
                              blocked_reason: str | None = None, pseudonymizer: Pseudonymizer | None = None,
                              confidential: bool = False, limit_suffix: str = "") -> AssistantPrincipal:
    """Kontext aus der Sitzung (``full_user`` frisch aus ``build_current_user``). ``areas``: von der
    Organisation erlaubte Bereiche (Pflicht, kein Standard «alle»); alles ausserhalb von
    ``ASSISTANT_AREAS`` fällt weg. ``known``: ``anon.load_known_entities`` mit der App-Rolle (Pflicht,
    sonst kennte ANON Kontaktdaten und Partner nicht). Werkzeuge laufen nur in ``tool_db_role.tool_session``
    (``executor.run_tool`` lehnt sonst ab)."""
    if pseudonymizer is None:
        pseudonymizer = Pseudonymizer(known=known)
    elif pseudonymizer.known is not known:
        # Ein mitgegebener Pseudonymisierer (z. B. der der Frage) muss dieselben bekannten Daten tragen
        raise ValueError("build_assistant_principal: pseudonymizer passt nicht zu known")
    user = cut_user(full_user, allowlist=ASSISTANT_READ_ALLOWLIST, channel="assistant")
    level = 1
    if confidential:
        # Nur nach Bestätigung je Frage: Rollenstufe und MFA-Nachweis der Sitzung bleiben, damit
        # Leseregeln der App mit dem gekürzten Benutzer «vertraulich» so sehen wie die Person selbst
        # (nie mehr, nie über «vertraulich»). Ohne Step-up-Merkmale (Sitzung, Anmeldezeit bleiben leer).
        user = replace(user, max_classification=min(int(full_user.max_classification), CONFIDENTIAL_LEVEL),
                       mfa_verified=bool(full_user.mfa_verified))
        level = CONFIDENTIAL_LEVEL
    allowed = frozenset(area for area in areas if area in ASSISTANT_AREAS)
    proofs = frozenset(permission for permission in READ_PROOF_PERMISSIONS | IMAGE_TEXT_PROOFS | ATTENDANCE_PROOFS | PROJECT_SCOPE_PROOFS
                       | SUBMISSION_PROOFS
                       if full_user.can(P(permission)))
    if not full_user.mfa_verified:
        # Zugriffe anderer Personen nur aus einer Sitzung mit zweitem Faktor (access.manage verlangt MFA)
        proofs = proofs - {P.ACCESS_MANAGE.value}
    viewer = None
    if P.ACCESS_MANAGE.value in proofs:
        viewer = AccessViewer(permissions=frozenset(full_user.permissions), assigned_only=frozenset(full_user.assigned_only),
                              max_classification=int(full_user.max_classification))
    return AssistantPrincipal(user=user, areas=allowed, language=full_user.preferred_language or "de",
                              blocked_reason=blocked_reason, read_proofs=proofs, pseudonymizer=pseudonymizer,
                              confidential_level=level, limit_suffix=limit_suffix, access_viewer=viewer)
