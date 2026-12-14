"use client";

import { useEffect, useState } from "react";
import { useTranslations } from "next-intl";

import { AlbumPhotoPicker } from "./album-photo-picker";
import { AlbumReleaseNotice } from "./album-share-release";
import { AlbumShareModal } from "./album-share-modal";
import { PhotosView } from "./photos-view";
import type { ViewerPermissions } from "./photo-viewer";
import { ActionMenu, ActionMenuItem } from "@/components/ui/action-menu";
import { Badge } from "@/components/ui/badge";
import { ClassificationBadge } from "@/components/ui/classification-badge";
import { ClassificationDialog } from "@/components/classification/classification-dialog";
import { HelpPopover } from "@/components/ui/help-popover";
import { Modal, ModalSaveForm } from "@/components/ui/modal";
import { ShareLinkModal } from "@/components/ui/share-link-modal";
import { useConfirm } from "@/contexts/confirm-context";
import { useToast } from "@/contexts/toast-context";
import { browserApiFetch } from "@/lib/api/client";
import { AlbumShareRequest, PhotoAlbum as Album, PhotoAlbumKind } from "@/types/api";
import { RetryImage } from "@/components/ui/retry-image";

type TFunc = (key: string, values?: Record<string, string | number | Date>) => string;

function albumKindLabel(t: TFunc): Record<PhotoAlbumKind, string> {
  return {
    manual: t("kindLabel.manual"),
    cycle: t("kindLabel.cycle"),
    submission: t("kindLabel.submission"),
    submission_element: t("kindLabel.submissionElement"),
  };
}

/** canManage: photos.manage (Ablehnen); canAccept: zusätzlich Abo «Fotos teilen» (Annehmen). Ohne
 * Recht nur der Hinweis - das Backend lehnte die Antwort mit 403 ab (Nachtlauf 2026-11-22). */
function PendingAlbumShareRequests({ requests, onDone, canManage, canAccept }: { requests: AlbumShareRequest[]; onDone: () => void; canManage: boolean; canAccept: boolean }) {
  const t = useTranslations("photos.albums");
  const toast = useToast();
  const [busyAlbumId, setBusyAlbumId] = useState<string | null>(null);

  async function respond(albumId: string, accept: boolean) {
    if (busyAlbumId) return;
    setBusyAlbumId(albumId);
    try {
      await browserApiFetch(`/api/files/albums/${albumId}/respond`, { method: "POST", body: JSON.stringify({ accept }) });
      toast(accept ? t("pendingRequests.acceptedToast") : t("pendingRequests.rejectedToast"), "success");
      onDone();
    } catch {
      toast(t("pendingRequests.respondError"), "error");
    } finally {
      setBusyAlbumId(null);
    }
  }

  if (requests.length === 0) return null;

  return (
    <div className="card album-share-requests">
      <div className="eyebrow">{t("pendingRequests.eyebrow")}</div>
      {requests.map((request) => (
        <div key={request.album_id} className="record-list-row album-share-row">
          <span className="album-share-row-name">
            <strong>{request.owner_tenant_name}</strong> {t("pendingRequests.requestText", { name: request.album_name })}
          </span>
          {canAccept ? (
            <button type="button" className="button-primary" disabled={busyAlbumId === request.album_id} onClick={() => void respond(request.album_id, true)}>
              {t("pendingRequests.accept")}
            </button>
          ) : null}
          {canManage ? (
            <button type="button" className="button-ghost" disabled={busyAlbumId === request.album_id} onClick={() => void respond(request.album_id, false)}>
              {t("pendingRequests.reject")}
            </button>
          ) : null}
        </div>
      ))}
    </div>
  );
}

export function PhotoAlbums({
  openAlbumId,
  onOpenedAlbum,
  onReleaseChanged,
  viewerPermissions,
  canShareWithTenants = false,
}: {
  // Von aussen (Hinweis auf der Fotos-Seite) direkt zu öffnendes Album.
  openAlbumId?: string | null;
  onOpenedAlbum?: () => void;
  // Freigaben haben sich geändert - der Hinweis auf der Fotos-Seite lädt neu.
  onReleaseChanged?: () => void;
  // Rechte der Foto-Ansicht im geöffneten Album (Löschen, Teilen, Best-of); canManage (photos.manage)
  // und canShare (sharing.public + Abo) gelten auch für die Album-Aktionen selbst.
  viewerPermissions?: ViewerPermissions;
  // photos.manage + Abo «Fotos teilen»: mit anderen Vereinen teilen, Einladungen annehmen.
  canShareWithTenants?: boolean;
} = {}) {
  const canManage = viewerPermissions?.canManage ?? false;
  const canShare = viewerPermissions?.canShare ?? false;
  const t = useTranslations("photos.albums");
  const toast = useToast();
  const confirm = useConfirm();
  const [albums, setAlbums] = useState<Album[]>([]);
  const [renaming, setRenaming] = useState(false);
  const [renameValue, setRenameValue] = useState("");
  const [active, setActive] = useState<Album | null>(null);
  const [myShareBusy, setMyShareBusy] = useState(false);
  const [pendingRequests, setPendingRequests] = useState<AlbumShareRequest[]>([]);
  const [creating, setCreating] = useState(false);
  const [picking, setPicking] = useState(false);
  const [sharingLink, setSharingLink] = useState(false);
  const [sharingTenant, setSharingTenant] = useState(false);
  const [name, setName] = useState("");
  const [busy, setBusy] = useState(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [revision, setRevision] = useState(0);
  const [pendingOnly, setPendingOnly] = useState(false);
  const [releasing, setReleasing] = useState(false);
  // Stufe des Albums = Album-Standard (1.16, K5)
  const [classifying, setClassifying] = useState(false);
  const [applyToItems, setApplyToItems] = useState(true);
  const tClass = useTranslations("files.classification");

  /** Stufe des eigenen Albums (Album-Standard); beim Hochstufen wahlweise auch vorhandene Bilder. */
  async function saveAlbumClassification(album: Album, level: number, reason: string | null) {
    const current = album.classification ?? 1;
    const result = await browserApiFetch<{ classification: number; raised_items: number }>(`/api/files/albums/${album.id}/classification`, {
      method: "PUT",
      body: JSON.stringify({ classification: level, reason, apply_to_items: applyToItems && level > current }),
      stepUpDescription: tClass("stepUpDescription"),
    });
    toast(result && result.raised_items > 0 ? tClass("albumSavedItemsToast", { count: result.raised_items }) : tClass("albumSavedToast"), "success");
    const saved = result?.classification ?? level;
    setActive((value) => (value && value.id === album.id ? { ...value, classification: saved } : value));
    setAlbums((list) => list.map((entry) => (entry.id === album.id ? { ...entry, classification: saved } : entry)));
    setRevision((value) => value + 1);
  }

  useEffect(() => {
    browserApiFetch<Album[]>("/api/files/albums")
      .then((data) => {
        setAlbums(data ?? []);
        setActive((current) => (current ? data?.find((album) => album.id === current.id) ?? current : current));
      })
      .catch(() => setError(t("loadError")))
      .finally(() => setLoading(false));
    browserApiFetch<AlbumShareRequest[]>("/api/files/album-share-requests")
      .then((data) => setPendingRequests(data ?? []))
      .catch(() => {});
  }, [revision]);

  // Album aus dem Hinweis auf der Fotos-Seite öffnen, direkt in der Prüfansicht.
  useEffect(() => {
    if (!openAlbumId || loading) return;
    const album = albums.find((candidate) => candidate.id === openAlbumId);
    if (album) {
      setActive(album);
      setPendingOnly(album.pending_share_count > 0);
    }
    onOpenedAlbum?.();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [openAlbumId, loading, albums]);

  function openAlbum(album: Album) {
    setActive(album);
    setPendingOnly(false);
  }

  function handleReleased() {
    setRevision((value) => value + 1);
    onReleaseChanged?.();
  }

  async function releaseAll(album: Album) {
    if (releasing) return;
    setReleasing(true);
    try {
      const result = await browserApiFetch<{ released: number }>(`/api/files/albums/${album.id}/release`, {
        method: "POST",
        body: JSON.stringify({}),
      });
      toast(t("releasedToast", { count: result?.released ?? 0 }), "success");
      setPendingOnly(false);
      handleReleased();
    } catch {
      toast(t("releaseError"), "error");
    } finally {
      setReleasing(false);
    }
  }

  async function createAlbum(event: React.FormEvent) {
    event.preventDefault();
    if (busy || !name.trim()) return;
    setBusy(true);
    setError("");
    try {
      const album = await browserApiFetch<Album>("/api/files/albums", {
        method: "POST", body: JSON.stringify({ name: name.trim() }),
      });
      if (album) {
        setAlbums((current) => [album, ...current]);
        setActive(album);
        setCreating(false);
        setName("");
      }
    } catch {
      setError(t("createError"));
    } finally { setBusy(false); }
  }

  async function renameAlbum(event: React.FormEvent) {
    event.preventDefault();
    if (!active || busy || !renameValue.trim()) return;
    setBusy(true);
    try {
      const updated = await browserApiFetch<Album>(`/api/files/albums/${active.id}`, {
        method: "PATCH", body: JSON.stringify({ name: renameValue.trim() }),
      });
      const nextName = updated?.name ?? renameValue.trim();
      setActive((current) => (current ? { ...current, name: nextName } : current));
      setAlbums((current) => current.map((album) => (album.id === active.id ? { ...album, name: nextName } : album)));
      setRenaming(false);
      toast(t("renamedToast"), "success");
    } catch {
      toast(t("renameError"), "error");
    } finally { setBusy(false); }
  }

  async function deleteAlbum(album: Album) {
    const shared = album.shared_with.some((share) => share.status === "accepted");
    const ok = await confirm({
      tone: "danger",
      message: shared ? t("deleteConfirmShared", { name: album.name }) : t("deleteConfirm", { name: album.name }),
      confirmLabel: t("deleteConfirmLabel"),
    });
    if (!ok) return;
    try {
      await browserApiFetch(`/api/files/albums/${album.id}`, { method: "DELETE" });
      setAlbums((current) => current.filter((candidate) => candidate.id !== album.id));
      setActive(null);
      setPendingOnly(false);
      toast(t("deletedToast"), "success");
      onReleaseChanged?.();
    } catch {
      toast(t("deleteError"), "error");
    }
  }

  async function setMyPhotosPublic(album: Album, value: boolean) {
    setMyShareBusy(true);
    try {
      await browserApiFetch(`/api/files/albums/${album.id}/my-share`, {
        method: "PATCH",
        body: JSON.stringify({ my_photos_public: value }),
      });
      setActive((current) => (current && current.my_share ? { ...current, my_share: { ...current.my_share, my_photos_public: value } } : current));
    } catch {
      toast(t("myShareError"), "error");
    } finally {
      setMyShareBusy(false);
    }
  }

  if (active) {
    const publicLinksBlocked = Boolean(active.my_share && !active.my_share.public_links_allowed);
    const isOwner = !active.owner_tenant_name;
    const manageItems: ActionMenuItem[] = isOwner && canManage
      ? [
          { label: t("renameAction"), onClick: () => { setRenameValue(active.name); setRenaming(true); } },
          // Alben eines Abgabe-Auftrags folgen dessen Stufe (Einstellung am Auftrag)
          ...(active.kind === "submission" || active.kind === "submission_element"
            ? []
            : [{ label: tClass("albumAction"), onClick: () => setClassifying(true) }]),
          ...(active.kind === "manual" ? [{ label: t("deleteAction"), onClick: () => void deleteAlbum(active), danger: true }] : []),
        ]
      : [];
    return (
      <div className="grid">
        <div className="page-header">
          <div>
            <button type="button" className="button-ghost" onClick={() => { setActive(null); setPendingOnly(false); setRevision((value) => value + 1); }}>{t("backToAlbums")}</button>
            <h2>{active.name}</h2>
            <p className="muted">
              {albumKindLabel(t)[active.kind]}{active.kind !== "manual" ? t("autoManagedSuffix") : ""}
              {active.owner_tenant_name ? t("sharedBySuffix", { name: active.owner_tenant_name }) : ""}
            </p>
            {active.classification !== undefined && active.classification !== 1 ? (
              <p className="muted"><ClassificationBadge level={active.classification} /> {tClass("albumStandardHint")}</p>
            ) : null}
            {active.shared_with.length > 0 && (
              <p className="muted">
                {t("sharedWithPrefix")}{active.shared_with.map((share) => `${share.tenant_name ?? t("unknownTenant", { id: `${share.tenant_public_id.slice(0, 8)}…` })} (${share.status === "accepted" ? t("statusActive") : share.status === "pending" ? t("statusPending") : t("statusDeclined")})`).join(", ")}
              </p>
            )}
            {active.my_share && canManage && (
              <label className="album-picker-switch album-share-location-switch">
                <input
                  type="checkbox"
                  role="switch"
                  checked={active.my_share.my_photos_public}
                  disabled={myShareBusy}
                  onChange={(event) => void setMyPhotosPublic(active, event.target.checked)}
                />
                <span className="album-picker-switch-track" aria-hidden="true" />
                <span>{t("myPhotosPublicLabel")}</span>
              </label>
            )}
            {publicLinksBlocked && <p className="muted">{t("publicLinksNotAllowed")}</p>}
          </div>
          <div className="table-toolbar-actions">
            {canManage && (
              <button type="button" className="button-secondary" onClick={() => setPicking(true)}>{t("addExistingPhotos")}</button>
            )}
            {canShare && !publicLinksBlocked && (
              <button type="button" className="button-secondary" onClick={() => setSharingLink(true)}>{t("shareLink")}</button>
            )}
            {canShareWithTenants && !active.owner_tenant_name && (
              <button type="button" className="button-secondary" onClick={() => setSharingTenant(true)}>{t("shareWithTenant")}</button>
            )}
            <HelpPopover topic={t("helpTopic")} docs={{ page: "fotos", anchor: "alben" }}>
              {isOwner ? t("helpOwner") : t("helpPartner")}
            </HelpPopover>
            {manageItems.length > 0 && <ActionMenu items={manageItems} ariaLabel={t("manageAlbum")} />}
          </div>
        </div>
        {active.pending_share_count > 0 && (
          <AlbumReleaseNotice
            message={t("pendingNotice", { count: active.pending_share_count })}
          >
            <HelpPopover topic={t("pendingHelpTopic")} docs={{ page: "fotos", anchor: "geteilte-alben" }}>
              {t("pendingHelp")}
            </HelpPopover>
            <button type="button" className="button-ghost" onClick={() => setPendingOnly((current) => !current)}>
              {pendingOnly ? t("showAll") : t("showPendingOnly")}
            </button>
            {canManage && (
              <button type="button" className="button-secondary" disabled={releasing} onClick={() => void releaseAll(active)}>
                {releasing ? t("releasing") : t("releaseAll")}
              </button>
            )}
          </AlbumReleaseNotice>
        )}
        <PhotosView
          key={active.id + revision}
          albumId={active.id}
          sharePendingOnly={pendingOnly && active.pending_share_count > 0}
          onReleased={handleReleased}
          {...viewerPermissions}
        />
        {picking && (
          <AlbumPhotoPicker album={active} onClose={() => setPicking(false)} onAdded={() => setRevision((value) => value + 1)} />
        )}
        <ShareLinkModal open={sharingLink} onClose={() => setSharingLink(false)} albumId={active.id} defaultName={active.name} />
        {classifying && (
          <ClassificationDialog
            open
            onClose={() => setClassifying(false)}
            title={tClass("albumTitle")}
            description={tClass("albumDescription")}
            current={active.classification ?? 1}
            onSubmit={(level, reason) => saveAlbumClassification(active, level, reason)}
          >
            <label className="checkbox-row">
              <input type="checkbox" checked={applyToItems} onChange={(event) => setApplyToItems(event.target.checked)} />
              <span>{tClass("albumApplyToItems")}</span>
            </label>
          </ClassificationDialog>
        )}
        {renaming && (
          <Modal open title={t("renameModalTitle")} onClose={() => { if (!busy) setRenaming(false); }}>
            <ModalSaveForm className="grid" onSubmit={renameAlbum}>
              <label className="field-stack">
                <span className="field-label">{t("nameLabel")}</span>
                <input autoFocus required maxLength={120} value={renameValue} onChange={(event) => setRenameValue(event.target.value)} />
              </label>
              <button className="button-secondary" data-modal-save type="submit" disabled={busy || !renameValue.trim()}>{busy ? t("renaming") : t("renameSubmit")}</button>
            </ModalSaveForm>
          </Modal>
        )}
        {sharingTenant && (
          <AlbumShareModal
            open={sharingTenant}
            album={active}
            onClose={() => setSharingTenant(false)}
            onChanged={() => setRevision((value) => value + 1)}
          />
        )}
      </div>
    );
  }

  return (
    <div className="grid">
      {error && <p role="alert" className="form-error-banner">{error}</p>}
      <PendingAlbumShareRequests
        requests={pendingRequests}
        onDone={() => setRevision((value) => value + 1)}
        canManage={canManage}
        canAccept={canShareWithTenants}
      />
      {canManage && (
        <div><button type="button" className="button-secondary" onClick={() => { setError(""); setCreating(true); }}>{t("createButton")}</button></div>
      )}
      {loading ? (
        <p className="muted">{t("loadingAlbums")}</p>
      ) : albums.length === 0 ? (
        <p className="muted">{t("emptyAlbums")}</p>
      ) : (
        <div className="album-grid">
          {albums.map((album) => (
            <button type="button" className="album-card" key={album.id} onClick={() => openAlbum(album)}>
              <div className="album-cover">
                {Array.from({ length: 4 }).map((_, index) => {
                  const url = album.cover_thumbnail_urls[index];
                  return url ? (
                    <RetryImage key={index} src={url} alt="" className="album-cover-cell" draggable={false} fallback={<div className="album-cover-cell album-cover-empty" />} />
                  ) : (
                    <div key={index} className="album-cover-cell album-cover-empty" />
                  );
                })}
              </div>
              <div className="album-card-body">
                <span className="album-card-name">{album.name}</span>
                <span className="album-card-stats muted">
                  {t("photoCount", { count: album.photo_count })}
                  {album.kind !== "manual" && album.best_of_count > 0 ? t("bestOfSuffix", { count: album.best_of_count }) : ""}
                </span>
                <span className="album-card-kind muted">
                  {albumKindLabel(t)[album.kind]}{album.kind !== "manual" ? t("autoManagedInline") : ""}
                </span>
                {album.owner_tenant_name ? (
                  <Badge variant="info" className="album-card-badge">{t("sharedByBadge", { name: album.owner_tenant_name })}</Badge>
                ) : album.shared_by_link || album.shared_with.some((share) => share.status === "accepted") ? (
                  <Badge variant="neutral" className="album-card-badge">{t("sharedBadge")}</Badge>
                ) : null}
                {album.classification !== undefined && album.classification !== 1 ? (
                  <ClassificationBadge level={album.classification} className="album-card-badge" />
                ) : null}
                {album.pending_share_count > 0 && (
                  <Badge variant="warning" dot className="album-card-badge">
                    {t("pendingBadge", { count: album.pending_share_count })}
                  </Badge>
                )}
              </div>
            </button>
          ))}
        </div>
      )}
      {creating && (
        <Modal open title={t("createModalTitle")} onClose={() => { if (!busy) setCreating(false); }}>
          <ModalSaveForm className="grid" onSubmit={createAlbum}>
            <label>{t("nameLabel")}<input autoFocus required maxLength={120} value={name} onChange={(event) => setName(event.target.value)} /></label>
            <button className="button-secondary" data-modal-save type="submit" disabled={busy || !name.trim()}>{busy ? t("creating") : t("createSubmit")}</button>
          </ModalSaveForm>
        </Modal>
      )}
    </div>
  );
}
