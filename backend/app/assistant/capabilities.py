"""Was der Assistent kann - und warum er etwas nicht findet (hocX 1.19, QW1, Analyse U1).

Nur feste Codes, kein Modell, keine Inhalte: Bereiche, die die fragende Person mit Datenfragen erreicht, und
Themen, die der Assistent nicht liest, je mit festem Grund. Die Antwort ist dieselbe, ob es in einem Bereich
Verborgenes gibt oder nicht (kein Orakel): sie hängt nur von Einstellungen der Organisation, Rechten der Person
und der Werkzeug-Liste ab.

- ``overview``: Fähigkeiten-Übersicht «Das kann ich» (Frage «Was kannst du?» und Startbildschirm).
- ``explain``: zu «Dazu habe ich nichts gefunden»: wo gesucht wurde (Gruppen der benutzten Werkzeuge) und was
  nicht durchsucht wurde, mit Grund.
"""
from __future__ import annotations

import re
from typing import Any

from sqlalchemy.orm import Session

from app.core.permissions import P
from app.core.security import CurrentUser

# Themen mit Datenfragen (Reihenfolge der Anzeige). ``lists``/``stats`` hängen an Protokollen bzw. Terminen.
# 1.20: «submissions» (Abgaben-Stand ohne Inhalte, N4) und «settings» (eigenes Konto/Organisation, N8) haben Werkzeuge
DATA_TOPICS = ("todos", "protocols", "events", "files", "lists", "stats", "people", "projects", "finance", "access",
               "submissions", "settings")
# Themen ohne Werkzeug im Assistenten (fest): bewusst draussen oder noch nicht gebaut
NO_TOOL_TOPICS = ("photos", "finance_items")
# Gründe (feste Codes, übersetzt im Frontend: assistant.capabilities.reason.*)
NOT_YET = "not_yet"
ORG_OFF = "org_off"
NO_PERMISSION = "no_permission"
ADMIN_ONLY = "admin_only"
DATA_OFF = "data_off"

_CAPABILITY_QUESTION = re.compile(
    r"^\s*(?:hallo|hoi|grüezi|salut|ciao|hi|hello)?[\s,!.]*(?:was\s+(?:kannst|chasch|weisst)\s+(?:du|de)(?:\s+(?:alles|eigentlich))?"
    r"|was\s+kann\s+(?:der\s+assistent|ich\s+dich\s+fragen)|wobei\s+(?:kannst|hilfst)\s+du|"
    r"what\s+can\s+you\s+do|what\s+can\s+i\s+ask(?:\s+you)?|"
    r"qu['’]est-ce\s+que\s+tu\s+(?:peux|sais)\s+faire|que\s+(?:peux|sais)-tu\s+faire|"
    r"cosa\s+(?:puoi|sai)\s+fare)\s*[?!.]*\s*$",
    re.IGNORECASE,
)


def is_capability_question(question: str) -> bool:
    """«Was kannst du (alles)?» in den vier Sprachen - fest beantwortet, ohne Modell und ohne Kontingent."""
    return len(question) <= 80 and bool(_CAPABILITY_QUESTION.match(question or ""))


def _row(db: Session, tenant_id: int):
    from app.assistant import settings_service

    return settings_service.tenant_row(db, tenant_id)


def overview(db: Session, user: CurrentUser, platform=None, access=None) -> dict[str, Any]:
    """Fähigkeiten der Person: ``help`` immer; ``data`` mit erreichbaren Themen oder dem Grund, warum Datenfragen
    aus sind; ``unavailable`` je Thema mit festem Grund."""
    from app.assistant import settings_service
    from app.claude_access.constants import AREA_PERMISSION

    access = access if access is not None else settings_service.data_access(db, user, platform)
    if access.reason is not None:
        return {"data": False, "data_reason": access.reason, "available": [],
                "unavailable": [{"topic": topic, "reason": DATA_OFF} for topic in DATA_TOPICS]
                + [{"topic": topic, "reason": NOT_YET} for topic in NO_TOOL_TOPICS]}
    row = _row(db, user.current_tenant_id)
    org_areas = set((row.data_areas or []) if row is not None else [])
    areas = set(access.areas)
    available: list[str] = []
    unavailable: list[dict[str, str]] = []

    def add(topic: str, ok: bool, reason: str) -> None:
        if ok:
            available.append(topic)
        else:
            unavailable.append({"topic": topic, "reason": reason})

    for topic in DATA_TOPICS:
        if topic in settings_service.DATA_AREAS:
            add(topic, topic in areas, NO_PERMISSION if topic in org_areas else ORG_OFF)
        elif topic == "lists":
            # Listen lesen wie in der App mit «Protokolle bearbeiten» (Lesenachweis), über den Bereich Protokolle
            add(topic, "protocols" in areas and user.can(P.MEETINGS_EDIT), ORG_OFF if "protocols" not in org_areas else NO_PERMISSION)
        elif topic == "stats":
            add(topic, bool(areas & {"protocols", "events"}), ORG_OFF if not org_areas & {"protocols", "events"} else NO_PERMISSION)
        elif topic == "finance":
            finance_org = bool(row is not None and row.data_finance and row.data_confidential)
            add(topic, "finance" in areas, NO_PERMISSION if finance_org else ORG_OFF)
        elif topic == "people":
            add(topic, "people" in areas, NO_PERMISSION)
        elif topic == "projects":
            # 1.19 (P9): nach den Rechten der Person (Projekte ansehen, Abo-Funktion), kein Org-Bereich
            add(topic, "projects" in areas, NO_PERMISSION)
        elif topic == "access":
            add(topic, "access" in areas, ADMIN_ONLY)
        elif topic == "submissions":
            add(topic, "submission_status" in areas, NO_PERMISSION)
        elif topic == "settings":
            add(topic, "account" in areas, NO_PERMISSION)
        else:  # pragma: no cover - feste Liste
            add(topic, topic in areas or user.can(AREA_PERMISSION.get(topic, P.MEETINGS_READ)), NO_PERMISSION)
    unavailable += [{"topic": topic, "reason": NOT_YET} for topic in NO_TOOL_TOPICS]
    return {"data": True, "data_reason": None, "available": available, "unavailable": unavailable}


def searched_topics(tools: list[str] | None) -> list[str]:
    """Gruppen der benutzten Werkzeuge (feste Codes), in Anzeige-Reihenfolge."""
    from app.claude_access.tools.registry import load_all

    specs = load_all()
    groups = {specs[name].group for name in (tools or []) if name in specs}
    return [topic for topic in DATA_TOPICS if topic in groups]


def explain(db: Session, user: CurrentUser, platform, access, tools: list[str] | None) -> dict[str, Any]:
    """Erklärung zu «nichts gefunden» (Datenpfad): gesucht in / nicht durchsucht mit Grund."""
    info = overview(db, user, platform, access)
    return {"searched": searched_topics(tools), "unavailable": info["unavailable"]}
