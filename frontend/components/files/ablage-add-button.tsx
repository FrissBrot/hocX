"use client";

import type { Route } from "next";
import { useRouter } from "next/navigation";
import { useEffect, useRef, useState } from "react";
import { useTranslations } from "next-intl";

import { ActionIcon } from "@/components/ui/action-icons";
import { Menu, MenuDivider, MenuItem, MenuSection, menuButtonKeyDown, Popover } from "@/components/ui/popover";
import { browserApiFetch } from "@/lib/api/client";
import type { CloudProvider, ImportSource } from "@/lib/files/file-import";

// Hauptknopf «Fotos hinzufügen» / «Dateien hinzufügen» mit Pfeil für alle anderen Wege
// (Design «hocX Ablage Aktionen», Artboard 53288f050355): vom Gerät, ganzer Ordner und
// Cloud-Import über denselben Assistenten (/files/import) - auf Fotos und Dateien gleich.

const PROVIDER_ORDER: readonly ImportSource[] = ["microsoft", "google_drive", "google_photos", "dropbox", "webdav"];

type Props = {
  area: "photos" | "files";
  /** Auswahl vom Gerät (Upload-Dialog der Seite). */
  onPickLocal: () => void;
  /** files.import: Ordner und Cloud-Import über den Import-Assistenten. */
  canImport: boolean;
  /** Verlauf des Bereichs (Uploads und Importe); ohne Recht nicht angeboten. */
  historyHref?: string;
};

export function importHref(source: ImportSource, area: "photos" | "files"): string {
  const params = new URLSearchParams({ source });
  if (area === "photos") params.set("from", "photos");
  return `/files/import?${params.toString()}`;
}

export function AblageAddButton({ area, onPickLocal, canImport, historyHref }: Props) {
  const t = useTranslations("files.add");
  const router = useRouter();
  const [open, setOpen] = useState(false);
  const [providers, setProviders] = useState<CloudProvider[] | null>(null);
  const moreRef = useRef<HTMLButtonElement | null>(null);

  // Eingerichtete Cloud-Dienste erst beim ersten Öffnen laden (nur mit Import-Recht).
  useEffect(() => {
    if (!open || !canImport || providers !== null) return;
    let cancelled = false;
    browserApiFetch<CloudProvider[]>("/api/cloud-import/providers")
      .then((list) => {
        if (!cancelled) setProviders(list ?? []);
      })
      .catch(() => {
        if (!cancelled) setProviders([]);
      });
    return () => {
      cancelled = true;
    };
  }, [open, canImport, providers]);

  const configured = new Set((providers ?? []).map((provider) => provider.key));
  const cloudSources: ImportSource[] = [...PROVIDER_ORDER.filter((key) => configured.has(key as CloudProvider["key"])), "zip"];

  function go(href: string) {
    setOpen(false);
    router.push(href as Route);
  }

  const mainLabel = t(area === "photos" ? "photosButton" : "filesButton");
  return (
    <span className="ablage-split">
      <button type="button" className="button-primary ablage-split-main" onClick={onPickLocal}>
        <ActionIcon name="add" />
        {mainLabel}
      </button>
      <button
        ref={moreRef}
        type="button"
        className="button-primary ablage-split-more"
        aria-haspopup="menu"
        aria-expanded={open}
        aria-label={t("moreLabel")}
        title={t("moreLabel")}
        onClick={() => setOpen((value) => !value)}
        onKeyDown={menuButtonKeyDown(open, setOpen)}
      >
        <ActionIcon name="chevronDown" />
      </button>
      <Popover open={open} onOpenChange={setOpen} anchorRef={moreRef} align="end" className="ablage-add-menu" label={t("menuLabel")}>
        <Menu>
          <MenuSection label={t("localSection")}>
            <MenuItem
              icon={<ActionIcon name="device" />}
              onSelect={() => {
                setOpen(false);
                onPickLocal();
              }}
            >
              <span className="ablage-add-item">
                <span>{t(area === "photos" ? "pickPhotos" : "pickFiles")}</span>
                <span className="ablage-add-sub">{t("pickHint")}</span>
              </span>
            </MenuItem>
            {canImport ? (
              <MenuItem icon={<ActionIcon name="folder" />} onSelect={() => go(importHref("folder", area))}>
                <span className="ablage-add-item">
                  <span>{t("folder")}</span>
                  <span className="ablage-add-sub">{t("folderHint")}</span>
                </span>
              </MenuItem>
            ) : null}
          </MenuSection>
          {canImport ? (
            <>
              <MenuDivider />
              <MenuSection label={t("cloudSection")}>
                {cloudSources.map((source) => (
                  <MenuItem key={source} icon={<span className="ablage-add-mark" aria-hidden="true">{t(`providers.${source}.mark`)}</span>} onSelect={() => go(importHref(source, area))}>
                    <span className="ablage-add-item">
                      <span>{t(`providers.${source}.title`)}</span>
                      <span className="ablage-add-sub">{t(`providers.${source}.hint`)}</span>
                    </span>
                  </MenuItem>
                ))}
              </MenuSection>
            </>
          ) : null}
          {historyHref ? (
            <>
              <MenuDivider />
              <MenuItem onSelect={() => go(historyHref)}>{t("history")}</MenuItem>
            </>
          ) : null}
        </Menu>
      </Popover>
    </span>
  );
}
