"""Cheap, model-free technical quality signals for the photo-culling feature (Phase 1 of
the "beste Bilder vorschlagen" pipeline - see project notes). Deliberately OpenCV-free:
uses only Pillow/numpy/scipy (in the parser service since 1.14, C-06) - no model weights to ship.

Scores are for RELATIVE ranking within one tenant's batch/gallery, not an absolute,
universally calibrated quality bar - "sharper than the other 999 photos in this upload"
is the question this answers, not "is this professionally sharp". Downstream phases
(similarity clustering, aesthetic/CLIP scoring, face-region quality) build on top of
these same two numbers rather than replacing them.
"""

from __future__ import annotations

import math

# Berechnet werden beide Werte im Parser-Dienst (app/parser/ops/images.py, Operation «quality»:
# Graustufen, auf 512 px verkleinert, Laplace-Varianz je 64-px-Kachel als 90. Perzentil bzw. Anteil
# nicht abgeschnittener Pixel) - dekodiert wird nie im Backend selbst (C-06).

# Gute Gesichter erhalten Vorrang; ein unscharfes Gesicht bleibt niedrig bewertet.
_FACE_QUALITY_WEIGHT = 2.0


def compute_quality_scores(content: bytes, *, strict: bool = False, tenant_id: int | None = None) -> tuple[float | None, float | None]:
    """(sharpness, exposure) aus einer Dekodierung im Parser-Dienst. Schärfe: Laplace-Varianz je
    Kachel (90. Perzentil, ein scharfes Motiv vor unscharfem Hintergrund zählt als scharf),
    unbeschränkt, höher ist schärfer. Belichtung: 1.0 = nichts abgeschnitten, 0.0 = alles schwarz
    oder weiss. (None, None) für nicht dekodierbare Inhalte; ist der Dienst nicht erreichbar,
    ebenfalls (None, None) (protokolliert) bzw. mit ``strict`` ParserUnavailable."""
    from app.parser import client as parser_client

    try:
        reply = parser_client.call("quality", content, optional=True)
    except parser_client.ParserRejected:
        return None, None
    except parser_client.ParserError as exc:
        if strict and isinstance(exc, parser_client.ParserUnavailable):
            raise
        parser_client.report_unavailable(exc, tenant_id=tenant_id)
        return None, None
    return reply.result["sharpness"], reply.result["exposure"]


def compute_sharpness_score(content: bytes) -> float | None:
    """Nur die Schärfe (siehe compute_quality_scores)."""
    return compute_quality_scores(content)[0]


def compute_exposure_score(content: bytes) -> float | None:
    """Nur die Belichtung (siehe compute_quality_scores)."""
    return compute_quality_scores(content)[1]


def composite_quality_score(
    sharpness: float | None, exposure: float | None, face_quality: float | None
) -> float | None:
    """The one "how good is this photo" ranking used everywhere a single number is
    needed to pick a best image - album best-of/Stern selection (photo_album_service.py)
    and near-duplicate-series best-pick (photo_similarity.py) both call this, rather than
    each keeping its own formula (audit fix, 2026-09-17: they used to disagree - the
    duplicate-series picker ignored face_quality_score entirely, so it could pick a
    different "best" frame than the album picker for the same photos, and that picker's
    choice drives a destructive delete).

    Die Quadratwurzel reduziert den Einfluss extremer Detail-/Schaerfewerte auf die
    relative Best-of-Schwelle. Gesichtsqualitaet wird doppelt gewichtet: Ein scharfes,
    gut belichtetes Gesicht darf vor einem detailreicheren Gesamtbild liegen.
    Hintergrundschaerfe kann ein unscharfes Gesicht nicht ausgleichen. Die vorhandenen
    Rohwerte bleiben unveraendert; die Gewichtung gilt auch fuer bereits analysierte
    Fotos, sobald die Auswahl neu berechnet wird."""
    if face_quality is not None:
        return _FACE_QUALITY_WEIGHT * math.sqrt(max(0.0, face_quality))
    if sharpness is not None and exposure is not None:
        return math.sqrt(max(0.0, sharpness * (0.5 + 0.5 * exposure)))
    return None
