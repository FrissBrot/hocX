"use client";

import { useTranslations } from "next-intl";

import { Select } from "@/components/ui/select";
import { Switch } from "@/components/ui/switch";
import type { GoogleExportFormat, ImportSource, ImportTypeFilter } from "@/lib/files/file-import";

/** Grundeinstellungen eines Imports (im Schritt «Regeln & Vorschau», gehen mit jeder Vorschau mit). */
export type ImportBasicSettingsValue = {
  type_filter: ImportTypeFilter;
  include_gps: boolean;
  folder_tags: boolean;
  albums_enabled: boolean;
  /** Nur Google Drive: Google-Dokumente als Office-Datei oder PDF (geht nur dort an den Server). */
  google_export_format: GoogleExportFormat;
};

/** Startwerte eines neuen Auftrags (Schritt «Quelle» legt ihn damit an). */
export const DEFAULT_SETTINGS: ImportBasicSettingsValue = {
  type_filter: "all",
  include_gps: true,
  folder_tags: false,
  albums_enabled: false,
  google_export_format: "office",
};

/** Grundeinstellungen für den Request-Body: das Exportformat geht nur bei Google Drive mit. */
export function settingsBody(source: ImportSource, value: ImportBasicSettingsValue) {
  const { google_export_format, ...rest } = value;
  return source === "google_drive" ? { ...rest, google_export_format } : rest;
}

// Schalter in Anzeigereihenfolge. Eine neue Option = ein Eintrag hier, ein Feld im Typ oben und
// ein Übersetzungsschlüssel options.<key> (Rest der Karte bleibt gleich).
const SWITCHES = [
  { field: "include_gps", label: "options.includeGps" },
  { field: "folder_tags", label: "options.folderTags" },
  { field: "albums_enabled", label: "options.albumsEnabled" },
] as const satisfies readonly { field: keyof ImportBasicSettingsValue; label: string }[];

type Props = {
  source: ImportSource;
  value: ImportBasicSettingsValue;
  readOnly: boolean;
  onChange: (patch: Partial<ImportBasicSettingsValue>) => void;
};

export function ImportBasicSettings({ source, value, readOnly, onChange }: Props) {
  const t = useTranslations("fileImport");
  return (
    <section className="section-card file-import-card" aria-labelledby="file-import-settings-title">
      <h2 className="section-title file-import-card-title" id="file-import-settings-title">{t("options.title")}</h2>
      <div className="file-import-settings">
        <label className="field-stack">
          <span className="field-label">{t("options.typeFilter")}</span>
          <Select value={value.type_filter} disabled={readOnly} onChange={(event) => onChange({ type_filter: event.target.value as ImportTypeFilter })}>
            <option value="all">{t("options.types.all")}</option>
            <option value="media">{t("options.types.media")}</option>
            <option value="images">{t("options.types.images")}</option>
            <option value="videos">{t("options.types.videos")}</option>
            <option value="documents">{t("options.types.documents")}</option>
          </Select>
        </label>
        {source === "google_drive" ? (
          <label className="field-stack">
            <span className="field-label">{t("options.googleExportFormat")}</span>
            <Select
              value={value.google_export_format}
              disabled={readOnly}
              onChange={(event) => onChange({ google_export_format: event.target.value as GoogleExportFormat })}
            >
              <option value="office">{t("options.googleExport.office")}</option>
              <option value="pdf">{t("options.googleExport.pdf")}</option>
            </Select>
          </label>
        ) : null}
        {SWITCHES.map((entry) => (
          <Switch
            key={entry.field}
            className="file-import-setting"
            checked={value[entry.field]}
            disabled={readOnly}
            label={t(entry.label)}
            onChange={(checked) => onChange({ [entry.field]: checked })}
          />
        ))}
      </div>
      {source === "google_drive" ? <p className="field-help">{t("options.googleExportHint")}</p> : null}
      <p className="field-help">{t("options.albumsHint")}</p>
    </section>
  );
}
