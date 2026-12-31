"use client";

import { useMemo } from "react";
import { useTranslations } from "next-intl";

import { ColumnMap, ColumnMappingModal, MappingTarget } from "@/components/import/column-mapping-modal";
import { Badge } from "@/components/ui/badge";
import { HelpPopover } from "@/components/ui/help-popover";
import { useToast } from "@/contexts/toast-context";
import { browserApiFetch, LONG_RUNNING_TIMEOUT_MS } from "@/lib/api/client";
import { apiErrorMessage } from "@/lib/api/error-message";
import type { ParticipantUpdatePreview, ParticipantUpdateResult } from "@/types/api";

/** Import «Bestehende aktualisieren» (1.18, P8): Abgleich über E-Mail und Name, Kontaktfelder mit
 * Recht, hitobito-geführte Felder übersprungen. Reiht sich in den gemeinsamen Spaltenzuordnungs-
 * Dialog ein, nutzt aber die Update-Endpunkte und eine erweiterte Vorschau. */

type UpdateField =
  | "display_name" | "first_name" | "last_name" | "nickname" | "email" | "joined_at"
  | "birthdate" | "phone_mobile" | "street" | "zip" | "town" | "address_extra";

type TFunc = (key: string, values?: Record<string, string | number | Date>) => string;

function updateTargets(t: TFunc, canContact: boolean): MappingTarget<UpdateField>[] {
  const base: MappingTarget<UpdateField>[] = [
    { field: "display_name", label: t("csvPreview.displayName") },
    { field: "first_name", label: t("columns.firstName") },
    { field: "last_name", label: t("columns.lastName") },
    { field: "nickname", label: t("importModal.fields.nickname") },
    { field: "email", label: t("columns.email") },
    { field: "joined_at", label: t("importModal.fields.joinedAt") },
  ];
  if (!canContact) return base;
  return [
    ...base,
    { field: "birthdate", label: t("table.columns.birthdate") },
    { field: "phone_mobile", label: t("table.columns.phone") },
    { field: "street", label: t("updateImport.fields.street") },
    { field: "zip", label: t("updateImport.fields.zip") },
    { field: "town", label: t("updateImport.fields.town") },
    { field: "address_extra", label: t("updateImport.fields.addressExtra") },
  ];
}

const STATUS_BADGE: Record<ParticipantUpdatePreview["rows"][number]["status"], "success" | "info" | "neutral" | "warning" | "danger"> = {
  new: "success",
  updated: "info",
  unchanged: "neutral",
  unclear: "warning",
  error: "danger",
};

function body(file: File, columnMap: ColumnMap<UpdateField> | null): FormData {
  const form = new FormData();
  form.append("file", file);
  if (columnMap) form.append("column_map", JSON.stringify(columnMap));
  return form;
}

export function ParticipantUpdateImportDialog({
  open,
  onClose,
  canContact,
  onApplied,
}: {
  open: boolean;
  onClose: () => void;
  canContact: boolean;
  onApplied: (result: ParticipantUpdateResult) => void | Promise<void>;
}) {
  const t = useTranslations("participants");
  const tCommon = useTranslations("common");
  const showToast = useToast();
  const targets = useMemo(() => updateTargets(t, canContact), [t, canContact]);
  // Beschriftung für die Änderungsliste: auch Felder, die ohne Recht nicht zuordenbar sind, bleiben lesbar
  const fieldLabels = useMemo(
    () => new Map(updateTargets(t, true).map((target) => [target.field as string, target.label])),
    [t],
  );

  async function loadPreview(file: File, columnMap: ColumnMap<UpdateField> | null) {
    return browserApiFetch<ParticipantUpdatePreview>("/api/participants/import/preview-update", {
      method: "POST",
      body: body(file, columnMap),
      timeoutMs: LONG_RUNNING_TIMEOUT_MS,
    });
  }

  async function runImport(file: File, columnMap: ColumnMap<UpdateField>) {
    try {
      const result = await browserApiFetch<ParticipantUpdateResult>("/api/participants/import/update", {
        method: "POST",
        body: body(file, columnMap),
        timeoutMs: LONG_RUNNING_TIMEOUT_MS,
      });
      await onApplied(result);
    } catch (error) {
      showToast(apiErrorMessage(error, tCommon, "csvImportErrors", t("toasts.csvImportFailed")), "error");
      throw error;
    }
  }

  function rowStatus(row: ParticipantUpdatePreview["rows"][number]): string {
    if (row.status === "error") {
      const key = `importModal.rowErrors.${row.error_code ?? "unknown"}`;
      return t.has(key) ? t(key) : t("importModal.rowErrors.unknown");
    }
    return t(`updateImport.status.${row.status}`);
  }

  return (
    <ColumnMappingModal<UpdateField, ParticipantUpdatePreview>
      open={open}
      onClose={onClose}
      title={t("updateImport.title")}
      description={t("updateImport.description")}
      targets={targets}
      loadPreview={loadPreview}
      onImport={runImport}
      errorMessage={(error) => apiErrorMessage(error, tCommon, "csvImportErrors", t("toasts.csvImportFailed"))}
      help={
        <p className="field-help">
          {t("updateImport.help")}{" "}
          <HelpPopover topic={t("updateImport.title")} docs={{ page: "mitglieder", anchor: "import" }}>{t("csvPreview.help")}</HelpPopover>
        </p>
      }
      previewColumns={[
        t("importModal.columns.row"),
        t("csvPreview.displayName"),
        t("columns.email"),
        t("columns.status"),
        t("updateImport.changesColumn"),
      ]}
      renderSummary={(preview) => (
        <>
          <Badge variant="success">{t("updateImport.summary.new", { count: preview.new_count })}</Badge>
          <Badge variant="info">{t("updateImport.summary.updated", { count: preview.updated_count })}</Badge>
          <Badge variant="neutral">{t("updateImport.summary.unchanged", { count: preview.unchanged_count })}</Badge>
          {preview.unclear_count > 0 ? <Badge variant="warning">{t("updateImport.summary.unclear", { count: preview.unclear_count })}</Badge> : null}
          {preview.error_count > 0 ? <Badge variant="danger">{t("updateImport.summary.errors", { count: preview.error_count })}</Badge> : null}
          {preview.managed_fields_skipped.length > 0 ? (
            <Badge variant="neutral">{t("updateImport.summary.managed", { count: preview.managed_fields_skipped.length })}</Badge>
          ) : null}
        </>
      )}
      renderRows={(preview) =>
        preview.rows.map((row) => (
          <tr key={row.row_number} className={row.status === "error" ? "table-row-error" : undefined}>
            <td>{row.row_number}</td>
            <td><strong>{row.display_name || "—"}</strong></td>
            <td>{row.email ?? <span className="muted">—</span>}</td>
            <td><Badge variant={STATUS_BADGE[row.status]}>{rowStatus(row)}</Badge></td>
            <td>
              {row.status === "unclear" ? <span className="muted">{t("updateImport.unclearHint")}</span> : null}
              {row.changes.length > 0 ? (
                <ul className="participant-change-list">
                  {row.changes.map((change) => (
                    <li key={change.field}>
                      <span className="participant-change-field">{fieldLabels.get(change.field) ?? change.field}</span>: {change.old ?? "—"} → {change.new ?? "—"}
                    </li>
                  ))}
                </ul>
              ) : null}
              {row.skipped_managed.length > 0 ? (
                <span className="field-help">{t("updateImport.managedHint", { count: row.skipped_managed.length })}</span>
              ) : null}
            </td>
          </tr>
        ))
      }
      canImport={(preview) => preview.new_count + preview.updated_count > 0}
      importLabel={(preview) => t("updateImport.apply", { count: preview.new_count + preview.updated_count })}
    />
  );
}
