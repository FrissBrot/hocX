"""Videos in der Galerie (Migration 0337_video_assets, services/video_*.py, workers/media_worker.py).

Ein Galerie-Video ist eine ``stored_file`` mit ``mime_type LIKE 'video/%'`` und einer
``gallery_image``-Zeile (siehe services/media_kind.py). ``video_asset`` hängt 1:1 an dieser
Originaldatei und ist zugleich die Warteschlange des Media-Workers:

- Verarbeitung: ``state`` pending → processing → ready | failed | blocked (Virenprüfung), mit
  Lease, Versuchen und Backoff wie ``document_job``.
- Medium: Dauer, Container, Codecs, Bildrate, Drehung (Breite/Höhe stehen in stored_file).
- Wiedergabe: ``playback_mode`` original | remux | transcode | none, die Abspielkopie als eigene
  ``stored_file`` (video/mp4, ohne gallery_image) über ``playback_stored_file_id``.
- Vorschau: ``preview_stored_file_id`` (stumme Hover-Vorschau, zählt wie die Kopie zum Kontingent);
  Standbilder liegen als regenerierbarer Cache in thumbnail_root (``<id>.jpg``, ``<id>-poster.jpg``).
- Datenschutz: ``meta_regions`` hält die Byte-Bereiche der Standort-Atome und ihre ursprünglichen
  Bytes (base64). Beim Speichern wird der Standort in place entfernt; beim Download für
  Standortberechtigte werden die Bytes wieder eingesetzt (services/video_location.py).
- Bereinigte Fassung (``clean_*``): bei Telemetriespuren (GoPro gpmd, Sony rtmd, Untertitel) bekommt
  eine Person ohne Standortrecht eine Kopie ohne Daten- und Untertitelspuren. Sie wird bei Bedarf
  erzeugt, liegt als lokaler Cache (kein Kontingent, kein Backup) und wird 14 Tage nach dem
  letzten Abruf gelöscht.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import BigInteger, Boolean, CheckConstraint, DateTime, Float, ForeignKey, Index, Integer, Text, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base

VIDEO_STATES = ("pending", "processing", "ready", "failed", "blocked")
PLAYBACK_MODES = ("original", "remux", "transcode", "none")
POSTER_STATES = ("pending", "ready", "failed")
CLEAN_STATES = ("none", "requested", "processing", "ready", "failed")


class VideoAsset(Base):
    __tablename__ = "video_asset"
    __table_args__ = (
        CheckConstraint("state IN ('pending', 'processing', 'ready', 'failed', 'blocked')", name="ck_video_asset_state"),
        CheckConstraint(
            "playback_mode IS NULL OR playback_mode IN ('original', 'remux', 'transcode', 'none')", name="ck_video_asset_playback_mode"
        ),
        CheckConstraint("poster_state IN ('pending', 'ready', 'failed')", name="ck_video_asset_poster_state"),
        CheckConstraint("clean_state IN ('none', 'requested', 'processing', 'ready', 'failed')", name="ck_video_asset_clean_state"),
        Index("idx_video_asset_tenant", "tenant_id"),
        Index("idx_video_asset_queue", "next_attempt_at", postgresql_where=text("state IN ('pending', 'processing')")),
        Index("idx_video_asset_clean_queue", "clean_requested_at", postgresql_where=text("clean_state IN ('requested', 'processing')")),
        Index("idx_video_asset_playback", "playback_stored_file_id"),
        Index("idx_video_asset_preview", "preview_stored_file_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    stored_file_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("stored_file.id", ondelete="CASCADE"), nullable=False, unique=True)

    state: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'pending'"), default="pending")
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"), default=0)
    lease_owner: Mapped[str | None] = mapped_column(Text)
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    next_attempt_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("NOW()"))
    error_code: Mapped[str | None] = mapped_column(Text)
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    duration_ms: Mapped[int | None] = mapped_column(BigInteger)
    container: Mapped[str | None] = mapped_column(Text)
    video_codec: Mapped[str | None] = mapped_column(Text)
    video_profile: Mapped[str | None] = mapped_column(Text)
    pix_fmt: Mapped[str | None] = mapped_column(Text)
    audio_codec: Mapped[str | None] = mapped_column(Text)
    has_audio: Mapped[bool | None] = mapped_column(Boolean)
    rotation: Mapped[int | None] = mapped_column(Integer)
    frame_rate: Mapped[float | None] = mapped_column(Float)
    has_telemetry: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"), default=False)

    # Mandanten-Einstellung «Abspielkopien speichern» beim Upload (tenant.video_playback_copies)
    copies_allowed: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"), default=True)
    playback_mode: Mapped[str | None] = mapped_column(Text)
    playback_stored_file_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("stored_file.id", ondelete="SET NULL"))
    preview_stored_file_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("stored_file.id", ondelete="SET NULL"))
    poster_state: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'pending'"), default="pending")

    meta_regions: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"), default=dict)

    clean_state: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'none'"), default="none")
    clean_requested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    clean_lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    clean_attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"), default=0)
    clean_size_bytes: Mapped[int | None] = mapped_column(BigInteger)
    clean_last_access_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("NOW()"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("NOW()"))


LIVE_CLIP_MODES = ("transcode", "sanitize")
LIVE_CLIP_STATES = ("pending", "processing", "failed")


class LiveClipJob(Base):
    """Live-Photo-Clip in der Warteschlange des media-workers (Migration 0400, 1.10). ``transcode``:
    roh gespeicherter neuer Clip → H.264-MP4 ohne Metadaten; ``sanitize``: Clip von vor 1.10 bzw.
    aus einem Mandanten-Import ohne Metadaten neu verpacken. Solange eine Zeile existiert, wird ein
    roher Clip nie ausgeliefert (services/live_clip_service.py); nach Erfolg wird sie gelöscht."""

    __tablename__ = "live_clip_job"
    __table_args__ = (
        CheckConstraint("mode IN ('transcode', 'sanitize')", name="ck_live_clip_job_mode"),
        CheckConstraint("state IN ('pending', 'processing', 'failed')", name="ck_live_clip_job_state"),
        Index("idx_live_clip_job_tenant", "tenant_id"),
        Index("idx_live_clip_job_image", "gallery_image_id"),
        Index("idx_live_clip_job_queue", "mode", "next_attempt_at", postgresql_where=text("state IN ('pending', 'processing')")),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    gallery_image_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("gallery_image.id", ondelete="CASCADE"), nullable=False)
    source_stored_file_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("stored_file.id", ondelete="CASCADE"), nullable=False, unique=True
    )
    mode: Mapped[str] = mapped_column(Text, nullable=False)
    state: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'pending'"), default="pending")
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"), default=0)
    lease_owner: Mapped[str | None] = mapped_column(Text)
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    next_attempt_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("NOW()"))
    error_code: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("NOW()"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("NOW()"))


LIVE_PAIR_CHECK_STATES = ("pending", "processing", "done")


class LivePairCheck(Base):
    """Einmalige Nachprüfung eines bestehenden Live-Photo-Paars (Migration 0670, 1.12): Warteschlange
    des media-workers (services/live_pair_check.py). ``verdict`` nach der Prüfung: ok, detached
    (Clip gelöst, bleibt als eigener Galerie-Eintrag), trashed (Clip gelöst, als Galerie-Video im Papierkorb), skipped,
    gone. Ist ein Mandant fertig, werden seine Zeilen nach dem Zähler-Eintrag im Audit gelöscht."""

    __tablename__ = "live_pair_check"
    __table_args__ = (
        CheckConstraint("state IN ('pending', 'processing', 'done')", name="ck_live_pair_check_state"),
        Index("idx_live_pair_check_tenant", "tenant_id"),
        Index("idx_live_pair_check_queue", "next_attempt_at", postgresql_where=text("state IN ('pending', 'processing')")),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    gallery_image_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("gallery_image.id", ondelete="CASCADE"), nullable=False, unique=True
    )
    state: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'pending'"), default="pending")
    verdict: Mapped[str | None] = mapped_column(Text)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"), default=0)
    lease_owner: Mapped[str | None] = mapped_column(Text)
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    next_attempt_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("NOW()"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("NOW()"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("NOW()"))
