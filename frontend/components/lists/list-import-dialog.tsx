"use client";

import { useMemo, useRef, useState } from "react";
import { useTranslations } from "next-intl";

import { ColumnMap, ColumnMappingModal, MappingTarget } from "@/components/import/column-mapping-modal";
import { ImportFormat, ImportFormatColumn, ImportFormatExample } from "@/components/import/import-format-example";
import { ImportErrorsDownload, useListImportCells, useListImportError } from "@/components/lists/list-import-cells";
import { Badge } from "@/components/ui/badge";
import { SearchableSelect } from "@/components/ui/searchable-select";
import { Switch } from "@/components/ui/switch";
import { useToast } from "@/contexts/toast-context";
import { browserApiFetch, LONG_RUNNING_TIMEOUT_MS } from "@/lib/api/client";
import {
  appendSource, LIST_IMPORT_KEY_TYPES, ListImportPreview, ListImportResult, ListImportSource, NO_READING_CHOICE, ReadingChoice, sourceName,
} from "@/lib/lists/list-import";
import type { EventSummary, ParticipantSummary, StructuredListDefinition } from "@/types/api";

/**
 * Listen-Import aus CSV oder Excel (1.15): Spalten zuordnen (Vorschlag über die Spaltentitel),
 * Vorschau mit Auflösung je Zelle (Personen, Termine), mehrdeutige oder nicht gefundene Werte in der
 * Vorschau wählen, optional Personen anlegen oder bestehende Einträge über eine Schlüsselspalte
 * aktualisieren. Lazy aus list-manager.tsx geladen (Bundle der Listen-Seite bleibt gleich).
 *
 * 1.20: «Einträge ergänzen» aus «Dateien» bzw. dem Assistenten - `initialSource` (abgelegte Datei oder erkannte
 * Zeilen) mit Blatt und Kopfzeile aus «Neue Liste aus Datei». Der Dialog arbeitet intern mit einem Platzhalter-File;
 * an das Backend geht stattdessen die Quelle (`stored_file_id` bzw. `rows`).
 */

type ImportOptions = Record<string, unknown>;
type MaybeMap = ColumnMap<string> | null;

export function ListImportDialog({
  open,
  onClose,
  definition,
  availableParticipants,
  availableEvents,
  onImported,
  initialSource = null,
  initialChoice = NO_READING_CHOICE,
  origin = "dialog",
  onUndo,
}: {
  open: boolean;
  onClose: () => void;
  definition: StructuredListDefinition;
  availableParticipants: ParticipantSummary[];
  availableEvents: EventSummary[];
  onImported: (result: ListImportResult) => void;
  initialSource?: ListImportSource | null;
  initialChoice?: ReadingChoice;
  origin?: "dialog" | "assistant";
  /** 1.20 (T6): «Rückgängig» im Toast nach dem Import (öffnet die Rückfrage mit Vorschau). */
  onUndo?: (batchId: string) => void;
}) {
  const t = useTranslations("lists");
  const showToast = useToast();
  const [updateExisting, setUpdateExisting] = useState(false);
  const [keyColumn, setKeyColumn] = useState<string | null>(null);
  const [createPeople, setCreatePeople] = useState(false);
  const [choices, setChoices] = useState<Record<string, string>>({});
  const [lastPreview, setLastPreview] = useState<ListImportPreview | null>(null);
  const lastMap = useRef<string | null>(null);
  // Datei und Zuordnung der letzten Vorschau: für «Fehlerzeilen herunterladen»
  const lastRequest = useRef<{ file: File; columnMap: MaybeMap } | null>(null);

  const columns = useMemo(() => [...definition.columns].sort((a, b) => a.sort_index - b.sort_index), [definition.columns]);
  const targets = useMemo<MappingTarget<string>[]>(() => columns.map((column) => ({ field: column.id, label: column.title })), [columns]);
  const activeKey = updateExisting ? keyColumn : null;
  const importError = useListImportError();
  const { columnById, renderCell, remainingOpen, rowSkipped, invalidCount } = useListImportCells({
    columns, choices, setChoices, createPeople, availableParticipants, availableEvents,
  });

  // Platzhalter für eine Quelle ohne Gerätedatei (ColumnMappingModal kennt nur File)
  const placeholder = useMemo(
    () => (initialSource ? (initialSource.kind === "upload" ? initialSource.file : new File([], sourceName(initialSource) || "rows.csv")) : null),
    [initialSource]
  );

  function body(file: File, columnMap: MaybeMap, options: ImportOptions): FormData {
    const data = new FormData();
    if (initialSource && file === placeholder) appendSource(data, initialSource, initialChoice);
    else data.append("file", file);
    if (columnMap) data.append("column_map", JSON.stringify(columnMap));
    data.append("options", JSON.stringify(options));
    return data;
  }

  async function loadPreview(file: File, columnMap: MaybeMap) {
    // Neue Datei oder andere Zuordnung: getroffene Auswahl gehört nicht mehr sicher zur Zelle
    const mapKey = columnMap ? JSON.stringify(columnMap) : null;
    if (mapKey === null || mapKey !== lastMap.current) setChoices({});
    lastMap.current = mapKey;
    lastRequest.current = { file, columnMap };
    const result = await browserApiFetch<ListImportPreview>(`/api/lists/${definition.id}/import/preview`, {
      method: "POST",
      body: body(file, columnMap, { key_column: activeKey }),
    });
    setLastPreview(result);
    return result;
  }

  async function runImport(file: File, columnMap: ColumnMap<string>) {
    try {
      const result = await browserApiFetch<ListImportResult>(`/api/lists/${definition.id}/import`, {
        method: "POST",
        body: (() => {
          const data = body(file, columnMap, { choices, create_missing_people: createPeople, key_column: activeKey });
          data.append("origin", origin);
          return data;
        })(),
        timeoutMs: LONG_RUNNING_TIMEOUT_MS,
      });
      const batchId = result.batch_id;
      const message = t("import.toasts.done", { created: result.created, updated: result.updated, people: result.people_created });
      if (batchId && onUndo && result.created > 0) showToast(message, "success", { action: { label: t("import.undo"), onClick: () => onUndo(batchId) } });
      else showToast(message, "success");
      if (result.skipped || result.invalid) {
        showToast(t("import.toasts.issues", { skipped: result.skipped ?? 0, invalid: result.invalid ?? 0 }), "info");
      }
      onImported(result);
      onClose();
    } catch (error) {
      showToast(importError(error, t("import.toasts.failed")), "error");
      throw error;
    }
  }

  // ── Beispiel des Importformats: Spalten und Beispielzeilen vom Backend (aktuelle Spaltendefinition,
  // Werte aus den Einträgen oder Platzhalter), erst beim Aufklappen geladen ──

  function loadFormat(): Promise<ImportFormat> {
    return browserApiFetch<ImportFormat>(`/api/lists/${definition.id}/import-format`);
  }

  function describeColumn(column: ImportFormatColumn): string {
    const valueType = columnById.get(column.field)?.value_type ?? "text";
    return `${t(`valueTypes.${valueType}`)}: ${t(`import.format.${valueType}`)}`;
  }

  const skippedRows = (preview: ListImportPreview) => preview.rows.filter(rowSkipped).length;

  const hasPersonColumn = columns.some((column) => column.value_type !== "text" && column.value_type !== "event");
  const keyOptions = columns.filter((column) => LIST_IMPORT_KEY_TYPES.includes(column.value_type));

  return (
    <ColumnMappingModal<string, ListImportPreview>
      open={open}
      onClose={onClose}
      initialFile={placeholder}
      title={t("import.title", { name: definition.name })}
      description={t("import.description")}
      targets={targets}
      loadPreview={loadPreview}
      onImport={runImport}
      errorMessage={(error) => importError(error, t("import.toasts.previewFailed"))}
      refreshKey={activeKey ?? ""}
      help={
        <ImportFormatExample
          loadFormat={loadFormat}
          describe={describeColumn}
          downloads={{
            csv: `/api/lists/${definition.id}/import-template?format=csv`,
            xlsx: `/api/lists/${definition.id}/import-template?format=xlsx`,
          }}
          summaryExtra={activeKey ? t("import.options.keyRequired", { column: columnById.get(activeKey)?.title ?? "" }) : undefined}
        />
      }
      options={
        <div className="import-options">
          <Switch
            checked={updateExisting}
            onChange={(checked) => {
              setUpdateExisting(checked);
              if (checked && !keyColumn) setKeyColumn(keyOptions[0]?.id ?? null);
            }}
            label={t("import.options.update")}
            help={t("import.options.updateHelp")}
          />
          {updateExisting ? (
            <label className="field-stack">
              <span className="field-label">{t("import.options.keyColumn")}</span>
              <SearchableSelect
                options={keyOptions}
                getId={(column) => column.id}
                getLabel={(column) => column.title}
                value={keyColumn}
                onChange={(column) => setKeyColumn(column?.id ?? null)}
              />
            </label>
          ) : null}
          {hasPersonColumn && lastPreview?.can_create_people ? (
            <Switch
              checked={createPeople}
              onChange={setCreatePeople}
              label={t("import.options.createPeople")}
              help={t("import.options.createPeopleHelp")}
            />
          ) : null}
        </div>
      }
      previewColumns={[t("import.columns.row"), ...columns.map((column) => column.title), t("import.columns.status")]}
      renderSummary={(preview) => (
        <>
          <Badge variant="success">{t("import.summary.create", { count: preview.create_count })}</Badge>
          {preview.update_count > 0 ? <Badge variant="info">{t("import.summary.update", { count: preview.update_count })}</Badge> : null}
          {remainingOpen(preview) > 0 ? <Badge variant="warning">{t("import.summary.open", { count: remainingOpen(preview) })}</Badge> : null}
          {invalidCount(preview) > 0 ? <Badge variant="warning">{t("import.summary.invalid", { count: invalidCount(preview) })}</Badge> : null}
          {skippedRows(preview) > 0 ? <Badge variant="danger">{t("import.summary.requiredSkipped", { count: skippedRows(preview) })}</Badge> : null}
          {preview.skipped_empty > 0 ? <span className="pill">{t("import.summary.skipped", { count: preview.skipped_empty })}</span> : null}
          {remainingOpen(preview) + invalidCount(preview) + skippedRows(preview) > 0 ? (
            <ImportErrorsDownload
              path={`/api/lists/${definition.id}/import/errors`}
              fileName={t("import.errorFile.name")}
              form={(format) => {
                const request = lastRequest.current;
                if (!request) return null;
                const data = body(request.file, request.columnMap, { choices, create_missing_people: createPeople, key_column: activeKey });
                data.append("format", format);
                return data;
              }}
            />
          ) : null}
        </>
      )}
      renderRows={(preview) =>
        preview.rows.map((row) => {
          const cells = new Map(row.cells.map((cell) => [cell.column_id, cell]));
          return (
            <tr key={row.index}>
              <td>{row.row_number}</td>
              {columns.map((column) => (
                <td key={column.id}>{renderCell(row.index, column, cells.get(column.id))}</td>
              ))}
              <td>
                {rowSkipped(row) ? (
                  <Badge variant="danger">{t("import.row.skipped")}</Badge>
                ) : (
                  <Badge variant={row.action === "update" ? "info" : "success"}>
                    {row.action === "update" ? t("import.row.update") : t("import.row.create")}
                  </Badge>
                )}
              </td>
            </tr>
          );
        })
      }
      canImport={(preview) => preview.rows.length > 0 && !(updateExisting && !keyColumn)}
      importLabel={(preview) => t("import.importRows", { count: preview.rows.length - skippedRows(preview) })}
    />
  );
}
