"""Vorschlagsformat des Abschluss-Checks (ein Format für Daten-, Text- und später KI-Hinweise)."""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from typing import Any

from app.services.close_check.rules import INCOMPLETE_TEXT_RULES, RULES
from app.services.close_check.text_rules import fold

_KEY_PART = re.compile(r"[^0-9a-z-]")


def content_hash(*parts: Any) -> str:
    """Hash über den normalisierten betroffenen Inhalt (Leerraum und Gross/klein egal, §11)."""
    normalized = "␟".join(re.sub(r"\s+", " ", fold(str(part if part is not None else ""))).strip() for part in parts)
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:32]


def finding_key(rule: str, *refs: Any) -> str:
    """Stabiler Schlüssel ``<regel>:<ref>[:<ref>]`` aus Regel und Block/Objekt (nur a-z, 0-9, «-», «:»)."""
    cleaned = [_KEY_PART.sub("", str(ref).lower())[:64] for ref in refs if ref is not None and str(ref) != ""]
    return f"{rule}:" + ":".join(cleaned or ["protocol"])


@dataclass
class Finding:
    rule: str
    key: str
    content_hash: str
    excerpt: str
    confidence: float
    action: str
    block_id: str | None = None
    element_id: str | None = None
    object_ref: dict[str, str] | None = None
    reason_params: dict[str, Any] = field(default_factory=dict)
    prefill: dict[str, Any] = field(default_factory=dict)
    source: str = "local"

    @property
    def group(self) -> str:
        return RULES[self.rule].group

    @property
    def level(self) -> str:
        return RULES[self.rule].level

    def as_dict(self, *, presentation: str) -> dict[str, Any]:
        return {
            "key": self.key,
            "rule": self.rule,
            # Gruppe im Dialog: «Unvollständig» (Daten, Kontaktdaten im Text) bzw. «Vorschläge» (Text)
            "group": "incomplete" if self.group == "data" or self.rule in INCOMPLETE_TEXT_RULES else "suggestion",
            "level": self.level,
            "presentation": presentation,
            "block_id": self.block_id,
            "element_id": self.element_id,
            "object_ref": self.object_ref,
            "excerpt": self.excerpt,
            "reason": {"code": self.rule, "params": self.reason_params},
            "action": {"type": self.action, "prefill": self.prefill},
            "confidence": round(self.confidence, 2),
            "source": self.source,
            "content_hash": self.content_hash,
        }
