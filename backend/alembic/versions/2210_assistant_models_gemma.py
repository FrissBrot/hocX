"""KI-Assistent: Standard-Modelltabelle Gemma 4 auf allen Stufen (1.19)

Entscheid 26.12.2026 nach dem Modellvergleich (Testset 259 Fragen): Stufen M (Daten) und L (gründlich) laufen
neu wie R/S auf ``google/gemma-4-31B-it``, Rückfall auf allen Stufen ``mistralai/Ministral-3-14B-Instruct-2512``
(Code: ``app/assistant/settings_service.DEFAULT_MODELS``). Tarife, Höchst-Tokens und Stufen bleiben.

Eine Instanz, deren Konsole die Tabelle einmal gespeichert hat (jedes «Speichern» schreibt die ganze Tabelle),
hält die bisherige Standardtabelle in ``assistant_platform.models`` fest - der neue Standard im Code käme dort nie an.
Dieser Schritt ersetzt die gespeicherte Tabelle deshalb durch die neue Standardtabelle, **aber nur, wenn sie
genau einer bisherigen Standardtabelle entspricht** (jsonb-Gleichheit: alle Stufen, Modelle, Rückfälle, Tokens,
Gewichte, Tarife und Preise). Eine bewusst angepasste Tabelle - auch nur ein geänderter Wert - bleibt unverändert;
eine leere Tabelle (``{}``) nutzt ohnehin den Standard aus dem Code. Idempotent: ein zweiter Lauf findet keine alte
Standardtabelle mehr. Kein Knopf zum Umstellen (Regel «keine Bereinigungs-Knöpfe»).

Bisherige Standardtabellen (1.17.0 bis 1.19-int):
- ``R`` mit ``max_tokens`` 200: so legen Migration 1170 (R/S) und 1600 (Tarif, Preise, M/L) die Tabelle an;
- ``R`` mit ``max_tokens`` 400: Standard im Code seit 15.12.2026 (gespeichert über die Konsole).

Beim Umstellen gilt ``updated_at`` = jetzt und ``updated_by_admin_id`` = NULL: die Konsole zeigt so ehrlich, dass
das Update (kein Admin) die Tabelle zuletzt geändert hat.

Rückbau: die neue Standardtabelle wird wieder zur bisherigen (Stand Code vor diesem Schritt, ``R`` 400); eine
angepasste Tabelle bleibt auch hier unverändert. Hat ein Admin nach dem Update genau die neue Standardtabelle
gespeichert, ist das nicht von der umgestellten zu unterscheiden; der Rückbau stellt auch sie zurück (bewusst).

Revision ID: 2210_assistant_models_gemma
Revises: 2200_assistant_projects
Create Date: 2026-12-26
"""

import json

import sqlalchemy as sa
from alembic import op

revision = "2210_assistant_models_gemma"
down_revision = "2200_assistant_projects"
branch_labels = None
depends_on = None

_GEMMA = "google/gemma-4-31B-it"
_MINISTRAL = "mistralai/Ministral-3-14B-Instruct-2512"
_MISTRAL_SMALL = "mistralai/Mistral-Small-4-119B-2603"


def _stage(model: str, fallback: str | None, max_tokens: int, weight_out: float, tariff: int, price_out: float) -> dict:
    return {"model": model, "fallback": fallback, "max_tokens": max_tokens, "weight_in": 0.16, "weight_out": weight_out,
            "tariff": tariff, "price_in": 0.20, "price_out": price_out}


def _old(r_max_tokens: int) -> dict:
    return {
        "R": _stage(_GEMMA, _MINISTRAL, r_max_tokens, 0.32, 0, 0.40),
        "S": _stage(_GEMMA, _MINISTRAL, 700, 0.32, 1, 0.40),
        "M": _stage(_MISTRAL_SMALL, _GEMMA, 900, 0.60, 5, 0.75),
        "L": _stage(_MISTRAL_SMALL, None, 2500, 0.60, 25, 0.75),
    }


# Fest in der Migration (nie aus dem App-Code lesen); der Test prüft die Gleichheit mit DEFAULT_MODELS
NEW_DEFAULT = {
    "R": _stage(_GEMMA, _MINISTRAL, 400, 0.32, 0, 0.40),
    "S": _stage(_GEMMA, _MINISTRAL, 700, 0.32, 1, 0.40),
    "M": _stage(_GEMMA, _MINISTRAL, 900, 0.32, 5, 0.40),
    "L": _stage(_GEMMA, _MINISTRAL, 2500, 0.32, 25, 0.40),
}
OLD_DEFAULTS = (_old(200), _old(400))
# Rückbau auf den Standard im Code vor diesem Schritt
PREVIOUS_DEFAULT = _old(400)

_SWITCH = sa.text(
    "UPDATE assistant_platform SET models = CAST(:new AS jsonb), updated_at = now(), updated_by_admin_id = NULL "
    "WHERE models = CAST(:old AS jsonb)"
)


def switch(bind, olds: tuple[dict, ...], new: dict) -> int:
    """Ersetzt eine gespeicherte Tabelle, die genau einer aus ``olds`` entspricht, durch ``new``. Gibt die Anzahl
    geänderter Zeilen zurück (0 oder 1, die Tabelle hat höchstens eine Zeile)."""
    changed = 0
    for old in olds:
        changed += bind.execute(_SWITCH, {"old": json.dumps(old), "new": json.dumps(new)}).rowcount or 0
    return changed


def upgrade() -> None:
    switch(op.get_bind(), OLD_DEFAULTS, NEW_DEFAULT)


def downgrade() -> None:
    switch(op.get_bind(), (NEW_DEFAULT,), PREVIOUS_DEFAULT)
