import uuid
from datetime import datetime

from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints


class AssignmentPublic(BaseModel):
    public_slug: str
    title: str
    description: str | None = None


class AssignmentDetailPublic(BaseModel):
    public_slug: str
    title: str
    description: str | None = None
    allowed_file_types: list[str]
    max_files_per_element: int | None
    max_file_size_mb: int
    # Grenze je Video (.mp4/.m4v/.mov), Backend-Migration 0410; 0 = Videos abgeschaltet (Betrieb)
    max_video_size_mb: int = 0
    # Hinweis vor dem Upload (Datenschutz-Audit E2): wer verantwortlich ist und wo die
    # Datenschutzhinweise stehen
    tenant_name: str | None = None
    privacy_notice_url: str | None = None


class ElementPublic(BaseModel):
    element_ref: str
    label: str
    window_start: str | None = None
    window_end: str | None = None
    uploaded_count: int = 0


class UploadResult(BaseModel):
    ok: bool
    files_received: int
    # Dateinamen, die einem bereits in dieser Abgabe hochgeladenen Bild ähneln. Nur die Namen,
    # der Hinweistext entsteht im Frontend in der gewählten Sprache.
    image_duplicate_files: list[str] = []
    # Element nach dieser Abgabe automatisch geschlossen (auto_close): die Erfolgsseite bietet
    # dann keinen weiteren Upload an, der nur an «Element ist nicht (mehr) offen» scheitern würde.
    element_closed: bool = False


class CaptchaVerifyResult(BaseModel):
    session_token: str
    expires_in_seconds: int


class VerifyRequest(BaseModel):
    """Body von POST /api/public/verify: nur der im Browser berechnete Hash, optional die
    Dokument-ID aus dem QR-Code. Die Datei selbst verlässt den Browser nie."""

    model_config = ConfigDict(extra="forbid")

    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    document_id: uuid.UUID | None = None
    # Nur zweiter Schritt, wenn der Hash unbekannt war: je Seite der im Browser berechnete
    # Fingerabdruck des Seitentexts (backend/app/documents/page_fingerprints.py), dazu die aus der
    # Datei gelesene Dokument-ID. Höchstens 150 Seiten (Body-Limit der Prüfseite).
    page_fingerprints: list[Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{16}$")]] | None = Field(None, max_length=150)


class VerifyResult(BaseModel):
    """found=false trägt bewusst keine weiteren Felder - auch keinen Hinweis darauf, ob eine
    mitgeschickte Dokument-ID existiert (keine Aufzählung möglich)."""

    found: bool
    document_id: uuid.UUID | None = None
    document_id_matches: bool | None = None
    document_type: str | None = None
    title: str | None = None
    status_code: str | None = None
    version_label: str | None = None
    created_at: datetime | None = None
    is_superseded: bool | None = None
    latest_version_label: str | None = None
    tenant_name: str | None = None
    tenant_public_id: uuid.UUID | None = None
    tenant_has_logo: bool | None = None
    organization_verified: bool | None = None
    # TYPST-007: Eintrag stammt aus einem Archiv-Import ohne belegende PDF
    import_unverified: bool | None = None
    # STUDIO-007: Titel beim Export abweichend vom Protokoll gesetzt
    title_overridden: bool | None = None
    # Prüf-Domain des ausstellenden Mandanten (z. B. verify.verein.ch): die Prüfseite leitet
    # dorthin weiter. Nur gesetzt, wenn der Mandant Name und Logo freigegeben hat (View 0126).
    verify_domain: str | None = None
    # Vertrauliches Dokument (Migration 1240, K8): nur «echt», ohne Titel, Status, Version und Datum
    confidential: bool | None = None
    # Veränderte Datei (found=false), über die Dokument-ID zugeordnet (Migration 0185). Dann sind
    # die Angaben oben gesetzt (Titel nur mit freigegebener Anzeige), dazu der Seitenvergleich:
    # page_count = Seiten des Originals, changed_pages = abweichende Seiten (ab 1). Beide fehlen
    # bei PDFs ohne gespeicherte Fingerabdrücke (vor dem Update erzeugt).
    modified: bool | None = None
    page_count: int | None = None
    changed_pages: list[int] | None = None


class VerifySiteRead(BaseModel):
    """Kopf der Prüfseite unter einer Mandanten-Prüf-Domain (GET /api/public/verify/site).
    tenant_* nur, wenn die Domain eine aktive Prüf-Domain mit freigegebener Anzeige ist."""

    domain: str | None = None
    tenant_name: str | None = None
    tenant_public_id: uuid.UUID | None = None
    tenant_has_logo: bool | None = None
    organization_verified: bool | None = None
    # Zentrale Prüfseite von hocX: Ziel, wenn hier ein Dokument eines anderen Mandanten ohne
    # eigene Prüf-Domain geprüft wird
    central_verify_url: str
