"use client";

import { FormEvent, useState } from "react";
import { useTranslations } from "next-intl";

import { CopyField } from "@/components/ui/copy-field";
import { DateInput } from "@/components/ui/date-input";
import { HelpPopover } from "@/components/ui/help-popover";
import { StatusBanner } from "@/components/ui/status-banner";
import { Modal, ModalSaveForm } from "@/components/ui/modal";
import { useToast } from "@/contexts/toast-context";
import { browserApiFetch } from "@/lib/api/client";
import { DEFAULT_LINK_VALIDITY_DAYS, defaultLinkExpiryDate } from "@/lib/public-links/default-expiry";
import { ShareLink } from "@/types/api";

type MetadataChoice = { share_location: boolean; share_capture_date: boolean; share_camera: boolean };
type MetadataKey = keyof MetadataChoice;

// Vorgabe wie im Backend (ShareLinkCreate): Datum ja, Standort und Kamera/Gerät nein.
const DEFAULT_METADATA: MetadataChoice = { share_location: false, share_capture_date: true, share_camera: false };
const METADATA_OPTIONS: { key: MetadataKey; label: "metadataLocation" | "metadataCaptureDate" | "metadataCamera"; help: "metadataLocationHelp" | "metadataCaptureDateHelp" | "metadataCameraHelp" }[] = [
  { key: "share_location", label: "metadataLocation", help: "metadataLocationHelp" },
  { key: "share_capture_date", label: "metadataCaptureDate", help: "metadataCaptureDateHelp" },
  { key: "share_camera", label: "metadataCamera", help: "metadataCameraHelp" },
];

type Props = {
  open: boolean;
  onClose: () => void;
  /** Genau eines von fileIds/albumId wird gesetzt - feste Auswahl vs. "live" Album-Link. */
  fileIds?: string[];
  albumId?: string;
  /** Vorschlag, falls kein Name eingegeben wird (Platzhalter im Feld). Der Name ist freiwillig. */
  defaultName?: string;
  /** Werden Bilder geteilt? Nur dann gibt es die Auswahl der Foto-Angaben (Datum, Standort, Kamera). */
  includesImages?: boolean;
  onCreated?: () => void;
};

export function ShareLinkModal({ open, onClose, fileIds, albumId, defaultName = "", includesImages = true, onCreated }: Props) {
  const t = useTranslations("sharedLinks");
  const tCommon = useTranslations("common");
  const toast = useToast();
  const [name, setName] = useState("");
  // Vorschlag: Standardfrist (PBD-003). Leer ohne «unbefristet» = der Server setzt dieselbe Frist.
  const [expiresAt, setExpiresAt] = useState(() => defaultLinkExpiryDate());
  const [unlimited, setUnlimited] = useState(false);
  const [metadata, setMetadata] = useState<MetadataChoice>(DEFAULT_METADATA);
  const [busy, setBusy] = useState(false);
  const [created, setCreated] = useState<ShareLink | null>(null);

  async function create(event: FormEvent) {
    event.preventDefault();
    if (busy) return;
    setBusy(true);
    try {
      const link = await browserApiFetch<ShareLink>("/api/share-links", {
        method: "POST",
        body: JSON.stringify({
          // Ohne Eingabe gilt der Vorschlag; ohne Vorschlag vergibt das Backend einen Namen
          name: name.trim() || defaultName.trim() || null,
          expires_at: unlimited ? null : expiresAt || null,
          unlimited,
          file_ids: albumId ? null : fileIds,
          album_id: albumId ?? null,
          ...(includesImages ? metadata : DEFAULT_METADATA),
        }),
      });
      if (link) {
        setCreated(link);
        onCreated?.();
      }
    } catch (error) {
      toast(error instanceof Error ? error.message : t("createModal.createFailed"), "error");
    } finally {
      setBusy(false);
    }
  }

  function handleClose() {
    setName("");
    setExpiresAt(defaultLinkExpiryDate());
    setUnlimited(false);
    setMetadata(DEFAULT_METADATA);
    setCreated(null);
    onClose();
  }

  return (
    <Modal open={open} title={t("createModal.title")} onClose={handleClose}>
      {created ? (
        <div className="grid">
          <p className="muted">{t("createModal.createdIntro")}</p>
          {albumId && <p className="muted">{t("createModal.albumLiveNotice")}</p>}
          <label className="field-stack">
            <span className="field-label">{t("createModal.shareLinkLabel")}</span>
            <CopyField label={t("createModal.shareLinkLabel")} value={`${window.location.origin}${created.url}`} />
          </label>
          <div className="modal-actions">
            <button type="button" className="button-primary" onClick={handleClose}>{t("createModal.doneButton")}</button>
          </div>
        </div>
      ) : (
        <ModalSaveForm className="grid" onSubmit={create}>
          {albumId && <StatusBanner tone="neutral" message={t("createModal.albumLiveNotice")} />}
          <label className="field-stack">
            <span className="field-label">{t("createModal.nameLabel")}</span>
            <input autoFocus maxLength={120} value={name} placeholder={defaultName || undefined} onChange={(event) => setName(event.target.value)} />
            <span className="field-help">{t("createModal.nameHelp")}</span>
          </label>
          <label className="field-stack">
            <span className="field-label">{t("createModal.expiryLabel")}</span>
            <DateInput value={unlimited ? "" : expiresAt} onChange={setExpiresAt} disabled={unlimited} />
            <span className="field-help">{t("createModal.expiryHelp", { days: DEFAULT_LINK_VALIDITY_DAYS })}</span>
          </label>
          <label className="share-metadata-option">
            <input type="checkbox" role="switch" checked={unlimited} onChange={(event) => setUnlimited(event.target.checked)} />
            <span className="album-picker-switch-track" aria-hidden="true" />
            <span className="share-metadata-text">
              <span>{t("createModal.unlimitedLabel")}</span>
              <span className="field-help">{t("createModal.unlimitedHelp")}</span>
            </span>
          </label>
          {includesImages && (
          <fieldset className="share-metadata-fieldset">
            <legend className="field-label">
              {t("createModal.metadataLegend")}{" "}
              <HelpPopover topic={t("createModal.metadataLegend")} docs={{ page: "fotos", anchor: "freigabe-links" }}>
                {t("createModal.linkHelp")}
              </HelpPopover>
            </legend>
            {METADATA_OPTIONS.map((option) => (
              <label key={option.key} className="share-metadata-option">
                <input
                  type="checkbox"
                  role="switch"
                  checked={metadata[option.key]}
                  onChange={(event) => setMetadata((current) => ({ ...current, [option.key]: event.target.checked }))}
                />
                <span className="album-picker-switch-track" aria-hidden="true" />
                <span className="share-metadata-text">
                  <span>{t(`createModal.${option.label}`)}</span>
                  <span className="field-help">{t(`createModal.${option.help}`)}</span>
                </span>
              </label>
            ))}
            <span className="field-help">{t("createModal.metadataHelp")}</span>
          </fieldset>
          )}
          <div className="modal-actions">
            <button type="button" className="button-ghost" onClick={handleClose}>{tCommon("cancel")}</button>
            <button className="button-primary" data-modal-save type="submit" disabled={busy}>
              {busy ? t("createModal.creatingEllipsis") : t("createModal.createButton")}
            </button>
          </div>
        </ModalSaveForm>
      )}
    </Modal>
  );
}
