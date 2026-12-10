"use client";

// Bild aus den Document-Assets des Mandanten wählen (Logo, Briefkopf, Grafiken …); wer das
// Corporate Design verwalten darf, kann hier direkt hochladen. Reine Auswahl: ein Klick
// übernimmt das Bild und schliesst den Dialog. Suche nach Name bzw. Schriftfamilie (Studio P2).

import { ChangeEvent, useRef, useState } from "react";
import { useTranslations } from "next-intl";

import { EmptyState } from "@/components/ui/empty-state";
import { FilterTabs } from "@/components/ui/filter-tabs";
import { Modal } from "@/components/ui/modal";
import { SearchInput } from "@/components/ui/search-input";
import { useToast } from "@/contexts/toast-context";
import { apiErrorMessage, DocumentAsset, studioApi } from "@/lib/documents/api";

type Props = {
  open: boolean;
  onClose: () => void;
  assets: DocumentAsset[];
  onAssetsChange: (assets: DocumentAsset[]) => void;
  onPick: (asset: DocumentAsset) => void;
  canUpload: boolean;
  kind?: "image" | "font";
  defaultCategory?: string;
};

const IMAGE_CATEGORIES = ["logo", "letterhead", "background", "watermark", "graphic", "image"];

export function AssetPicker({ open, onClose, assets, onAssetsChange, onPick, canUpload, kind = "image", defaultCategory = "image" }: Props) {
  const t = useTranslations("documentStudio");
  const toast = useToast();
  const [category, setCategory] = useState("all");
  const [query, setQuery] = useState("");
  const [uploading, setUploading] = useState(false);
  // Eigene Schriften nur mit Lizenzbestätigung (Backend prüft)
  const [license, setLicense] = useState(false);
  const input = useRef<HTMLInputElement>(null);
  const needle = query.trim().toLocaleLowerCase();
  const inCategory = assets.filter((asset) => asset.kind === kind && (category === "all" || asset.category === category));
  const visible = needle ? inCategory.filter((asset) => `${asset.name} ${asset.font_family ?? ""}`.toLocaleLowerCase().includes(needle)) : inCategory;

  async function upload(event: ChangeEvent<HTMLInputElement>) {
    const file = event.target.files?.[0];
    event.target.value = "";
    if (!file) return;
    setUploading(true);
    try {
      const asset = await studioApi.uploadAsset(file, kind, kind === "image" ? (category === "all" ? defaultCategory : category) : "font", null, { licenseConfirmed: kind === "font" && license });
      onAssetsChange([asset, ...assets]);
      toast(t("assets.uploaded"), "success");
    } catch (error) {
      toast(apiErrorMessage(error, t("assets.uploadFailed")), "error");
    } finally {
      setUploading(false);
    }
  }

  return (
    <Modal className="studio-modal" open={open} onClose={onClose} title={kind === "image" ? t("assets.pickImage") : t("assets.pickFont")} size="wide">
      <SearchInput value={query} onChange={setQuery} placeholder={kind === "image" ? t("dialogs.assets.searchImages") : t("dialogs.assets.searchFonts")} />
      {kind === "image" && (
        <FilterTabs variant="chips" options={[{ value: "all", label: t("assets.categoryAll") }, ...IMAGE_CATEGORIES.map((value) => ({ value, label: t(`assets.category.${value}`) }))]} value={category} onChange={setCategory} />
      )}
      {visible.length === 0 && needle && inCategory.length > 0 ? (
        <p className="muted">{t("dialogs.assets.noResults", { query: query.trim() })}</p>
      ) : visible.length === 0 ? (
        <EmptyState title={t("assets.emptyTitle")} description={canUpload ? t("assets.emptyUpload") : t("assets.emptyNoUpload")} icon="image" />
      ) : (
        <div className="studio-asset-grid">
          {visible.map((asset) => (
            <button key={asset.id} type="button" className="studio-asset" onClick={() => { onPick(asset); onClose(); }}>
              {asset.kind === "image" ? (
                // eslint-disable-next-line @next/next/no-img-element
                <img src={asset.content_url} alt="" loading="lazy" />
              ) : (
                <span className="studio-asset-font">Aa{/* i18n-ok: Schriftmuster, kein Text */}</span>
              )}
              <span className="studio-asset-name">{asset.font_family ?? asset.name}</span>
            </button>
          ))}
        </div>
      )}
      {canUpload && (
        <div className="modal-actions">
          {kind === "font" ? (
            <label className="studio-inline-check">
              <input type="checkbox" checked={license} onChange={(event) => setLicense(event.target.checked)} />
              <span>{t("identity.font.license")}</span>
            </label>
          ) : null}
          <input ref={input} type="file" hidden accept={kind === "image" ? "image/png,image/jpeg,image/webp" : ".ttf,.otf,.woff,.woff2"} onChange={(event) => void upload(event)} />
          <button type="button" className="button-secondary" disabled={uploading || (kind === "font" && !license)} onClick={() => input.current?.click()}>
            {uploading ? t("assets.uploading") : t("assets.upload")}
          </button>
        </div>
      )}
    </Modal>
  );
}
