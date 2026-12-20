"use client";

import { useMemo, useState } from "react";
import { useTranslations } from "next-intl";

import { Modal } from "@/components/ui/modal";
import { ProtectedExportForm } from "@/components/ui/protected-export-modal";
import { SegmentedControl } from "@/components/ui/segmented-control";
import { StatusBanner } from "@/components/ui/status-banner";
import type { TableColumnInfo, TableFilterSpec } from "@/types/api";
import { columnLabel } from "@/lib/participants/table-columns";

/**
 * Mitgliederliste exportieren (1.18, P8): gewählte und sichtbare Spalten als XLSX/CSV im
 * passwortgeschützten ZIP (POST /participants/export). Spalten und Format wählen, danach das
 * Passwort über den gemeinsamen Baustein (ProtectedExportForm, Step-up inklusive).
 */
export function ParticipantExportDialog({
  open,
  onClose,
  available,
  preselected,
  filters,
  groupBy,
  status,
  at,
}: {
  open: boolean;
  onClose: () => void;
  available: TableColumnInfo[];
  preselected: string[];
  filters: TableFilterSpec[];
  groupBy: string | null;
  status: string;
  at: string | null;
}) {
  const t = useTranslations("participants");
  const [selected, setSelected] = useState<string[]>(preselected);
  const [format, setFormat] = useState<"xlsx" | "csv">("xlsx");

  // Beim Öffnen die aktuelle Spaltenwahl übernehmen
  useMemo(() => {
    if (open) setSelected(preselected.length ? preselected : available.map((column) => column.key));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open]);

  function toggle(key: string, checked: boolean) {
    setSelected((current) => (checked ? [...new Set([...current, key])] : current.filter((entry) => entry !== key)));
  }

  const extraBody = {
    columns: selected,
    filters,
    group_by: groupBy,
    status,
    at,
    format,
  };

  return (
    <Modal open={open} onClose={onClose} title={t("export.title")} description={t("export.description")}>
      <div className="grid">
        <fieldset className="field-stack">
          <legend className="field-label">{t("export.columns")}</legend>
          <div className="participant-check-grid">
            {available.map((column) => (
              <label key={column.key} className="checkbox-line">
                <input
                  type="checkbox"
                  checked={selected.includes(column.key)}
                  onChange={(event) => toggle(column.key, event.target.checked)}
                />
                <span>{columnLabel(column, t)}</span>
              </label>
            ))}
          </div>
        </fieldset>
        <div className="field-stack">
          <span className="field-label" id="participant-export-format">{t("export.format")}</span>
          <SegmentedControl<"xlsx" | "csv">
            aria-labelledby="participant-export-format"
            value={format}
            onChange={setFormat}
            options={[
              { value: "xlsx", label: t("export.formatXlsx") },
              { value: "csv", label: t("export.formatCsv") },
            ]}
          />
        </div>
        <StatusBanner tone="info" message={t("export.encryptedHint")} />
        <ProtectedExportForm
          path="/api/participants/export"
          fallbackFilename="mitglieder-export.zip"
          extraBody={extraBody}
          submitLabel={t("export.download")}
          onCancel={onClose}
          onDone={onClose}
        />
      </div>
    </Modal>
  );
}
