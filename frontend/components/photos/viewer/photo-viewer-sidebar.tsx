"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { FileKeywords } from "@/components/files/file-keywords";
import { SearchableMultiSelect } from "@/components/ui/searchable-select";
import { TagInput } from "@/components/ui/tag-input";
import { useConfirm } from "@/contexts/confirm-context";
import { useToast } from "@/contexts/toast-context";
import { browserApiBaseUrl, browserApiFetch } from "@/lib/api/client";
import { formatDateTime, formatFileSize } from "@/lib/utils/format";
import type { FileAlbumRef, FileOverviewItem, PhotoAlbum, StoredFileMetadata, UploadJobOfFile } from "@/types/api";
import { confirmAddToSharedAlbum } from "../album-share-release";
import { CaptureDateBox } from "./capture-date-box";
import { PhotoViewerActivityDetail } from "./photo-viewer-activities";
import { PhotoViewerPlaceBox, SearchPlaceHandler } from "./photo-viewer-place";
import { PhotoActionIcon } from "../photo-action-icon";
import { formatPlaceLabel, type PhotoPlace } from "@/lib/photos/places";
import { describeExposure, describeSharpness, sharpnessFraction, ViewerGroup } from "./viewer-logic";
import { RetryImage } from "@/components/ui/retry-image";
import { formatDuration, isVideoItem } from "@/lib/utils/video";

type Props = {
  item: FileOverviewItem;
  metadata: StoredFileMetadata | null;
  /** Null: Abschnitt ausgeblendet (ohne photos.manage lässt sich nichts aufräumen). */
  groups: ViewerGroup[] | null;
  canManage: boolean;
  albums: FileAlbumRef[];
  tagsValue: string;
  saving: boolean;
  onOpenGroup: (key: string) => void;
  onCaptureDateSaved: (metadata: StoredFileMetadata) => void;
  onAlbumsChange: (albums: FileAlbumRef[]) => void;
  onTagsChange: (value: string) => void;
  place?: PhotoPlace | null;
  onSearchPlace?: SearchPlaceHandler;
  onPlaceChanged?: () => void;
};

/** Rechte Seitenleiste der Foto-Ansicht (Design: 368 px, unter 900 px unter dem Bild). Folgt dem
 * App-Theme (Tokens --panel/--text …), damit Felder und Auswahllisten wie überall aussehen. */
export function PhotoViewerSidebar(props: Props) {
  const t = useTranslations("photos.viewer");
  const tKeywords = useTranslations("files.keywords");
  const { item, metadata } = props;
  return (
    <aside className="photo-viewer-sidebar" aria-label={t("sidebarLabel")}>
      {props.groups ? (
        <section className="photo-viewer-section" aria-labelledby="pv-groups-title">
          <h2 className="photo-viewer-section-title" id="pv-groups-title">{t("groups.title")}</h2>
          {props.groups.length === 0 ? (
            <p className="photo-viewer-empty">{t("groups.empty")}</p>
          ) : (
            props.groups.map((entry) => <GroupCard key={entry.key} entry={entry} currentId={item.id} onOpen={() => props.onOpenGroup(entry.key)} />)
          )}
        </section>
      ) : null}

      {/* Aufnahmedatum und Ort: zwei Karten mit gleicher Anatomie (Herkunft · Wert · Aktion · Notiz) */}
      <section className="photo-viewer-section" aria-labelledby="pv-when-title">
        <h2 className="photo-viewer-section-title" id="pv-when-title">{t("whenWhereSection")}</h2>
        <CaptureDateBox key={item.id} fileId={item.id} metadataUrl={item.metadata_url} metadata={metadata} onSaved={props.onCaptureDateSaved} />
        {/* Videos: die Korrektur wird nicht in die Datei geschrieben (anders als bei JPEG/HEIC). */}
        {isVideoItem(item) ? <p className="photo-viewer-field-hint">{t("video.captureDateHint")}</p> : null}
        <PhotoViewerPlaceBox
          key={`place-${item.id}`}
          fileId={item.id}
          place={props.place}
          hasGps={Boolean(metadata?.gps)}
          canManage={props.canManage}
          onSearchPlace={props.onSearchPlace}
          onChanged={() => props.onPlaceChanged?.()}
        />
      </section>

      <AlbumSection item={item} albums={props.albums} canManage={props.canManage} onChange={props.onAlbumsChange} />

      {/* Tags (sichtbar, zum Filtern) und Keywords (nur für die Suche) in einem Abschnitt */}
      <section className="photo-viewer-section photo-viewer-section-loose" aria-labelledby="pv-tags-title">
        <div className="photo-viewer-field">
          <div className="photo-viewer-section-head photo-viewer-section-head-status">
            <h2 className="photo-viewer-section-title" id="pv-tags-title">{t("tagsSection")}</h2>
            <span className="photo-viewer-section-status">{props.saving ? t("savingStatus") : t("tagsCount", { count: countTags(props.tagsValue) })}</span>
          </div>
          <TagInput value={props.tagsValue} onChange={props.onTagsChange} placeholder={t("tagPlaceholder")} alwaysShowPlaceholder readOnly={!props.canManage} />
          <p className="photo-viewer-field-hint">{t("tagsHint")}</p>
        </div>
        {/* Keywords: eigenständiger Baustein (lädt/speichert selbst, Schreibrecht aus der API), nur für die Suche */}
        <FileKeywords
          fileId={item.id}
          as="div"
          className="photo-viewer-field"
          renderHead={(saving) => (
            <div className="photo-viewer-section-head photo-viewer-section-head-status">
              <h2 className="photo-viewer-section-title photo-viewer-keywords-title">
                {tKeywords("title")}
                <PhotoActionIcon name="search" />
              </h2>
              <span className="photo-viewer-section-status">{saving ? t("savingStatus") : t("keywordsStatus")}</span>
            </div>
          )}
        />
      </section>

      {/* Schärfe, Belichtung und Gesichter gibt es nur für Fotos. */}
      {isVideoItem(item) ? null : <AnalysisSection item={item} />}
      <DetailsSection item={item} metadata={metadata} albums={props.albums} place={props.place} />
    </aside>
  );
}

function countTags(value: string): number {
  return value.split(",").filter((tag) => tag.trim()).length;
}

function GroupCard({ entry, currentId, onOpen }: { entry: ViewerGroup; currentId: string; onOpen: () => void }) {
  const t = useTranslations("photos.viewer.groups");
  const others = entry.group.images.length - 1;
  const best = entry.group.images.find((image) => image.id === entry.group.best_id);
  return (
    <button type="button" className={`photo-viewer-group-card photo-viewer-group-card-${entry.kind}`} onClick={onOpen}>
      <span className="photo-viewer-group-thumbs" aria-hidden="true">
        {entry.group.images.slice(0, 4).map((image) => (
          <RetryImage key={image.id} src={`${browserApiBaseUrl}${image.thumbnail_url ?? image.content_url}`} alt="" loading="lazy" decoding="async" />
        ))}
      </span>
      <span className="photo-viewer-group-text">
        <strong>{entry.kind === "duplicate" ? t("duplicates", { count: others }) : t("similar", { count: others })}</strong>
        <span>{entry.group.best_id === currentId ? t("thisIsBest") : t("bestIs", { name: best?.original_name ?? "" })}</span>
      </span>
      <span className="photo-viewer-group-cta">{t("compare")}</span>
    </button>
  );
}

function AlbumSection({ item, albums, canManage, onChange }: { item: FileOverviewItem; albums: FileAlbumRef[]; canManage: boolean; onChange: (albums: FileAlbumRef[]) => void }) {
  const t = useTranslations("photos.viewer.albums");
  const tShareRelease = useTranslations("photos.shareRelease");
  const confirm = useConfirm();
  const showToast = useToast();
  const [options, setOptions] = useState<PhotoAlbum[] | null>(null);
  const [busy, setBusy] = useState(false);

  // Einmal je geöffneter Ansicht (die Sektion bleibt beim Blättern bestehen).
  useEffect(() => {
    if (!canManage) return;
    let cancelled = false;
    browserApiFetch<PhotoAlbum[]>("/api/files/albums")
      .then((data) => { if (!cancelled) setOptions(data ?? []); })
      .catch(() => { if (!cancelled) setOptions([]); });
    return () => {
      cancelled = true;
    };
  }, [canManage]);

  async function add(album: PhotoAlbum) {
    if (!(await confirmAddToSharedAlbum(confirm, tShareRelease, album, 1))) return;
    await browserApiFetch(`/api/files/albums/${album.id}/items`, { method: "POST", body: JSON.stringify({ file_ids: [item.id] }) });
    onChange([...albums, { id: album.id, name: album.name, kind: album.kind, is_best: false }]);
    showToast(t("added", { album: album.name }), "success");
  }

  async function remove(album: FileAlbumRef) {
    await browserApiFetch(`/api/files/albums/${album.id}/items/remove`, { method: "POST", body: JSON.stringify({ file_ids: [item.id] }) });
    onChange(albums.filter((entry) => entry.id !== album.id));
    showToast(t("removed", { album: album.name }), "success");
  }

  async function run(action: () => Promise<void>) {
    if (busy) return;
    setBusy(true);
    try {
      await action();
    } catch (error) {
      showToast(error instanceof Error && error.message ? error.message : t("error"), "error");
    } finally {
      setBusy(false);
    }
  }

  function handleSelection(ids: string[]) {
    const current = new Set(albums.map((album) => album.id));
    const added = (options ?? []).find((album) => ids.includes(album.id) && !current.has(album.id));
    const removed = albums.find((album) => !ids.includes(album.id));
    if (added) void run(() => add(added));
    else if (removed) void run(() => remove(removed));
  }

  return (
    <section className="photo-viewer-section" aria-labelledby="pv-albums-title">
      <div className="photo-viewer-section-head">
        <h2 className="photo-viewer-section-title" id="pv-albums-title">{t("title")}</h2>
        {canManage ? (
          <SearchableMultiSelect<PhotoAlbum, string>
              className="photo-viewer-album-select"
              options={options ?? []}
              getId={(album) => album.id}
              getLabel={(album) => (album.is_shared ? t("sharedOption", { name: album.name }) : album.name)}
              values={albums.map((album) => album.id)}
              onChange={handleSelection}
              triggerLabel={t("add")}
              emptyLabel={options === null ? t("loading") : t("none")}
              disabled={busy}
            />
        ) : null}
      </div>
      {albums.length === 0 ? (
        <p className="photo-viewer-empty">{t("empty")}</p>
      ) : (
        <ul className="photo-viewer-chips">
          {albums.map((album) => (
            <li key={album.id} className="photo-viewer-chip">
              {album.name}
              {canManage ? (
                <button type="button" className="photo-viewer-chip-remove" aria-label={t("removeLabel", { album: album.name })} onClick={() => void run(() => remove(album))} disabled={busy}>
                  ×
                </button>
              ) : null}
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

function AnalysisSection({ item }: { item: FileOverviewItem }) {
  const t = useTranslations("photos.viewer");
  const hasFace = item.face_quality_score !== null;
  const face = (
    <PhotoMeter
      key="face"
      label={t("faceQualityLabel")}
      tone="face"
      value={item.face_analyzed_at === null ? null : item.face_quality_score !== null ? describeSharpness(item.face_quality_score, t) : t("noFaceDetected")}
      fraction={item.face_quality_score !== null ? sharpnessFraction(item.face_quality_score) : null}
      title={item.face_quality_score !== null ? t("faceRawTitle", { score: item.face_quality_score.toFixed(1) }) : undefined}
    />
  );
  return (
    <section className="photo-viewer-section" aria-labelledby="pv-analysis-title">
      <div className="photo-viewer-section-head photo-viewer-section-head-status">
        <h2 className="photo-viewer-section-title" id="pv-analysis-title">{t("analysisSection")}</h2>
        {item.face_analyzed_at !== null ? <span className="photo-viewer-section-status">{hasFace ? t("faceDetectedHint") : t("noFaceHint")}</span> : null}
      </div>
      {hasFace ? face : null}
      <PhotoMeter
        label={hasFace ? t("sharpnessFullLabel") : t("sharpnessLabel")}
        tone="sharpness"
        value={item.sharpness_score !== null ? describeSharpness(item.sharpness_score, t) : null}
        fraction={item.sharpness_score !== null ? sharpnessFraction(item.sharpness_score) : null}
        title={item.sharpness_score !== null ? t("sharpnessRawTitle", { score: item.sharpness_score.toFixed(1) }) : undefined}
      />
      <PhotoMeter
        label={t("exposureLabel")}
        tone="exposure"
        value={item.exposure_score !== null ? describeExposure(item.exposure_score, t) : null}
        fraction={item.exposure_score}
        title={item.exposure_score !== null ? t("exposureRawTitle", { percent: Math.round((1 - item.exposure_score) * 100) }) : undefined}
      />
      {hasFace ? null : face}
    </section>
  );
}

function PhotoMeter({ label, value, fraction, tone, title }: { label: string; value: string | null; fraction: number | null; tone: "sharpness" | "exposure" | "face"; title?: string }) {
  const t = useTranslations("photos.viewer");
  return (
    <div className={`photo-meter-row${value === null ? " photo-meter-row-pending" : ""}`} title={title}>
      <div className="photo-meter-label-row">
        <span className="photo-meter-label">
          <span className={`photo-meter-swatch photo-meter-fill-${tone}`} aria-hidden="true" />
          {label}
        </span>
        <span className="photo-meter-value">{value ?? t("analysisPending")}</span>
      </div>
      <div className="photo-meter-bar">
        <div className={`photo-meter-fill photo-meter-fill-${tone}`} style={{ width: `${fraction !== null ? Math.round(fraction * 100) : 0}%` }} />
      </div>
    </div>
  );
}

/** Herkunftsvorgang in den Details: «über Upload mit N Dateien» bzw. bei einem Datei-Import
 *  «über Datei-Import aus Dropbox (N Dateien)»; ``provider`` nur bei Cloud-Anbietern (nicht ZIP/Ordner),
 *  dann zeigt «Herkunft» «Cloud-Import (…)» statt «Direkt hochgeladen» (1.10.2). */
export function useUploadJobTexts(job: UploadJobOfFile | null): { linkText: string | null; provider: string | null } {
  const t = useTranslations("photos.viewer");
  const tProvider = useTranslations("fileImport.source.providerShort");
  if (!job) return { linkText: null, provider: null };
  if (job.channel !== "cloud_import") {
    return { linkText: t(job.reconstructed ? "uploadJobLinkReconstructed" : "uploadJobLink", { count: job.uploaded_count }), provider: null };
  }
  const source = job.import_source ?? null;
  const provider = source && tProvider.has(source) ? tProvider(source) : null;
  return {
    linkText: provider ? t("importJobLink", { provider, count: job.uploaded_count }) : t("importJobLinkNoProvider", { count: job.uploaded_count }),
    provider,
  };
}

function DetailsSection({ item, metadata, albums, place }: { item: FileOverviewItem; metadata: StoredFileMetadata | null; albums: FileAlbumRef[]; place?: PhotoPlace | null }) {
  const t = useTranslations("photos.viewer");
  const tPlaces = useTranslations("photos.places");
  const locale = useLocale();
  const { linkText: jobLinkText, provider } = useUploadJobTexts(metadata?.upload_job ?? null);
  const width = metadata?.width ?? metadata?.video?.width ?? null;
  const height = metadata?.height ?? metadata?.video?.height ?? null;
  const dimensions = width && height ? t("dimensionsValue", { width, height }) : null;
  const refParts = [albums[0]?.name, item.context_label].filter(Boolean);
  const uploaded = [formatDateTime(item.created_at, locale), metadata?.uploaded_by_name].filter(Boolean).join(" · ");
  return (
    <section className="photo-viewer-section" aria-labelledby="pv-details-title">
      <h2 className="photo-viewer-section-title" id="pv-details-title">{t("detailsSection")}</h2>
      <dl className="photo-viewer-details">
        {refParts.length > 0 ? (
          <div className="photo-viewer-details-wide">
            <dt>{t("refLabel")}</dt>
            <dd>{refParts.join(" · ")}</dd>
          </div>
        ) : null}
        {/* Aktivität (Zeitmarker): gleich wie der Termin in «Bezug», automatisch, ohne Knöpfe */}
        {isVideoItem(item) ? null : (
          <PhotoViewerActivityDetail
            fileId={item.id}
            refreshKey={metadata ? `${metadata.capture_corrected_at ?? ""}|${metadata.exif_taken_at ?? ""}` : null}
          />
        )}
        <div className="photo-viewer-details-wide">
          <dt>{t("uploadedLabel")}</dt>
          <dd>
            {uploaded}
            {metadata?.upload_job ? (
              <>
                {" · "}
                <Link className="photo-viewer-upload-job" href={`/photos/uploads/${metadata.upload_job.id}`}>
                  {jobLinkText}
                </Link>
              </>
            ) : null}
          </dd>
        </div>
        <div className="photo-viewer-details-wide">
          <dt>{t("locationLabel")}</dt>
          <dd>
            {metadata?.gps ? (
              <>
                {t("locationValue", { latitude: metadata.gps.latitude.toFixed(5), longitude: metadata.gps.longitude.toFixed(5) })}
                {metadata.gps.altitude_m !== null && metadata.gps.altitude_m !== undefined ? ` · ${t("altitudeValue", { meters: Math.round(metadata.gps.altitude_m) })}` : ""}
              </>
            ) : "—"}
          </dd>
        </div>
        <div>
          <dt>{t("dimensionsLabel")}</dt>
          <dd>{dimensions || "—"}</dd>
        </div>
        {isVideoItem(item) ? <VideoDetails item={item} metadata={metadata} /> : null}
        <div>
          <dt>{t("sizeLabel")}</dt>
          <dd>{item.file_size_bytes !== null && item.file_size_bytes !== undefined ? formatFileSize(item.file_size_bytes) : "—"}</dd>
        </div>
        <div>
          <dt>{t("cameraLabel")}</dt>
          <dd>{metadata?.exif_camera || "—"}</dd>
        </div>
        <div>
          <dt>{t("originLabel")}</dt>
          <dd>{provider ? t("originCloudImport", { provider }) : item.origin_tag}</dd>
        </div>
      </dl>
      {/* Quellenangabe der Ortsdaten (CC BY), sobald ein Ortsname angezeigt wird */}
      {formatPlaceLabel(place, tPlaces, locale) ? <p className="photo-viewer-attribution">{tPlaces("attribution")}</p> : null}
    </section>
  );
}

/** Dauer und Codecs eines Videos (GET …/metadata → video). Fragmente innerhalb von DetailsSection. */
function VideoDetails({ item, metadata }: { item: FileOverviewItem; metadata: StoredFileMetadata | null }) {
  const t = useTranslations("photos.viewer.video");
  const info = metadata?.id === item.id ? metadata.video ?? null : null;
  const duration = formatDuration(info?.duration_ms ?? item.duration_ms);
  const codecs = [info?.video_codec, info?.audio_codec].filter(Boolean).join(" / ");
  const format = [info?.container, codecs || null].filter(Boolean).join(" · ");
  return (
    <>
      <div>
        <dt>{t("durationLabel")}</dt>
        <dd>{duration ?? "—"}</dd>
      </div>
      <div>
        <dt>{t("codecLabel")}</dt>
        <dd>
          {format || "—"}
          {info?.frame_rate ? ` · ${t("frameRateValue", { fps: Math.round(info.frame_rate * 100) / 100 })}` : ""}
        </dd>
      </div>
    </>
  );
}
