"use client";

import { useMemo, useRef, useState } from "react";
import { useTranslations } from "next-intl";

import { ColumnMap, ColumnMappingModal, MappingTarget } from "@/components/import/column-mapping-modal";
import { ImportFormatColumn, ImportFormatExample, ImportFormatExampleLabels, ImportTemplateFormat } from "@/components/import/import-format-example";
import { Badge } from "@/components/ui/badge";
import { SearchableSelect } from "@/components/ui/searchable-select";
import { Switch } from "@/components/ui/switch";
import { useToast } from "@/contexts/toast-context";
import { ApiError, browserApiFetch, LONG_RUNNING_TIMEOUT_MS } from "@/lib/api/client";
import { apiErrorCode, apiErrorMessage } from "@/lib/api/error-message";
import { saveBlob } from "@/lib/documents/api";
import {
  choiceKey,
  LIST_IMPORT_KEY_TYPES,
  ListImportCell,
  ListImportFormat,
  ListImportPreview,
  ListImportResult,
  ListImportToken,
  willCreatePerson,
} from "@/lib/lists/list-import";
import { formatDate } from "@/lib/utils/format";
import type { EventSummary, ListColumn, ParticipantSummary, StructuredListDefinition } from "@/types/api";

/**
 * Listen-Import aus CSV oder Excel (1.15): Spalten zuordnen (Vorschlag über die Spaltentitel),
 * Vorschau mit Auflösung je Zelle (Personen, Termine), mehrdeutige oder nicht gefundene Werte in der
 * Vorschau wählen, optional Personen anlegen oder bestehende Einträge über eine Schlüsselspalte
 * aktualisieren. Lazy aus list-manager.tsx geladen (Bundle der Listen-Seite bleibt gleich).
 */

type Option = { id: string; label: string };
type ImportOptions = Record<string, unknown>;
type MaybeMap = ColumnMap<string> | null;

function eventOptionLabel(event: EventSummary): string {
  const end = event.event_end_date && event.event_end_date !== event.event_date ? ` – ${formatDate(event.event_end_date)}` : "";
  return `${formatDate(event.event_date)}${end} – ${event.title}`;
}

export function ListImportDialog({
  open,
  onClose,
  definition,
  availableParticipants,
  availableEvents,
  onImported,
}: {
  open: boolean;
  onClose: () => void;
  definition: StructuredListDefinition;
  availableParticipants: ParticipantSummary[];
  availableEvents: EventSummary[];
  onImported: (result: ListImportResult) => void;
}) {
  const t = useTranslations("lists");
  const tCommon = useTranslations("common");
  const showToast = useToast();
  const [updateExisting, setUpdateExisting] = useState(false);
  const [keyColumn, setKeyColumn] = useState<string | null>(null);
  const [createPeople, setCreatePeople] = useState(false);
  const [choices, setChoices] = useState<Record<string, string>>({});
  const [lastPreview, setLastPreview] = useState<ListImportPreview | null>(null);
  const [format, setFormat] = useState<ListImportFormat | null>(null);
  const [formatState, setFormatState] = useState<"idle" | "loading" | "failed">("idle");
  const lastMap = useRef<string | null>(null);

  const columns = useMemo(() => [...definition.columns].sort((a, b) => a.sort_index - b.sort_index), [definition.columns]);
  const columnById = useMemo(() => new Map(columns.map((column) => [column.id, column])), [columns]);
  const targets = useMemo<MappingTarget<string>[]>(() => columns.map((column) => ({ field: column.id, label: column.title })), [columns]);
  const activeKey = updateExisting ? keyColumn : null;
  const personOptions = useMemo<Option[]>(
    () => availableParticipants.map((person) => ({ id: person.id, label: person.display_name })),
    [availableParticipants]
  );
  const eventOptions = useMemo<Option[]>(() => availableEvents.map((event) => ({ id: event.id, label: eventOptionLabel(event) })), [availableEvents]);

  function body(file: File, columnMap: MaybeMap, options: ImportOptions): FormData {
    const data = new FormData();
    data.append("file", file);
    if (columnMap) data.append("column_map", JSON.stringify(columnMap));
    data.append("options", JSON.stringify(options));
    return data;
  }

  async function loadPreview(file: File, columnMap: MaybeMap) {
    // Neue Datei oder andere Zuordnung: getroffene Auswahl gehört nicht mehr sicher zur Zelle
    const mapKey = columnMap ? JSON.stringify(columnMap) : null;
    if (mapKey === null || mapKey !== lastMap.current) setChoices({});
    lastMap.current = mapKey;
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
        body: body(file, columnMap, { choices, create_missing_people: createPeople, key_column: activeKey }),
        timeoutMs: LONG_RUNNING_TIMEOUT_MS,
      });
      showToast(t("import.toasts.done", { created: result.created, updated: result.updated, people: result.people_created }), "success");
      onImported(result);
      onClose();
    } catch (error) {
      showToast(importError(error, t("import.toasts.failed")), "error");
      throw error;
    }
  }

  // ── Beispiel des Importformats (aus der Spaltendefinition, Beispielwerte aus den Einträgen) ──

  async function loadFormat() {
    if (formatState === "loading" || format) return;
    setFormatState("loading");
    try {
      setFormat(await browserApiFetch<ListImportFormat>(`/api/lists/${definition.id}/import-format`));
      setFormatState("idle");
    } catch {
      setFormatState("failed");
    }
  }

  const examples = useMemo(() => new Map((format?.columns ?? []).map((column) => [column.id, column.examples])), [format]);
  const formatColumns: ImportFormatColumn[] = columns.map((column) => ({
    name: column.title,
    type: t(`valueTypes.${column.value_type}`),
    format: t(`import.format.${column.value_type}`),
    required: column.id === activeKey,
  }));
  const exampleRows = [0, 1].map((row) =>
    columns.map((column) => examples.get(column.id)?.[row] ?? t(`import.placeholder.${column.value_type}`))
  );

  const exampleLabels: ImportFormatExampleLabels = {
    show: t("import.example.show"),
    column: t("import.example.column"),
    type: t("import.example.type"),
    format: t("import.example.format"),
    required: t("import.example.required"),
    yes: t("import.example.yes"),
    no: t("import.example.no"),
    exampleRows: t("import.example.exampleRows"),
    noColumns: t("import.example.noColumns"),
    downloadXlsx: t("import.example.downloadXlsx"),
    downloadCsv: t("import.example.downloadCsv"),
  };

  // Fehlercodes des Listen-Imports stehen im Listen-Namespace, die allgemeinen Tabellen-Codes in common
  function importError(error: unknown, fallback: string): string {
    const code = apiErrorCode(error);
    if (code?.startsWith("list_import_")) return apiErrorMessage(error, t, "import.errors", fallback);
    return apiErrorMessage(error, tCommon, "csvImportErrors", fallback);
  }

  async function downloadTemplate(fileFormat: ImportTemplateFormat) {
    try {
      const response = await fetch(`/api/lists/${definition.id}/import-template`, {
        method: "POST",
        credentials: "include",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ format: fileFormat, rows: exampleRows }),
      });
      if (!response.ok) throw new ApiError("", "backend", response.status);
      const match = /filename="([^"]+)"/.exec(response.headers.get("content-disposition") ?? "");
      saveBlob(await response.blob(), match?.[1] ?? `import.${fileFormat}`);
    } catch {
      showToast(t("import.toasts.templateFailed"), "error");
    }
  }

  // ── Vorschau einer Zelle ──

  function tokenControl(column: ListColumn, rowIndex: number, tokenIndex: number, token: ListImportToken) {
    if (token.status === "ok") return <span>{token.label ?? token.text}</span>;
    if (token.status === "notAllowed") {
      return (
        <span>
          {token.text} <Badge variant="warning">{t("import.token.notAllowed")}</Badge>
        </span>
      );
    }
    const key = choiceKey(rowIndex, column.id, tokenIndex);
    const options: Option[] =
      token.status === "ambiguous"
        ? token.candidates.map((candidate) => ({
            id: candidate.id,
            label: candidate.inactive ? t("import.token.inactiveLabel", { name: candidate.label }) : candidate.label,
          }))
        : column.value_type === "event"
          ? eventOptions
          : personOptions;
    const creates = !choices[key] && willCreatePerson(column.value_type, token, createPeople);
    return (
      <span className="import-cell-tokens">
        <span>
          {token.text}{" "}
          <Badge variant={creates ? "info" : "warning"}>
            {creates ? t("import.token.willCreate") : token.status === "ambiguous" ? t("import.token.ambiguous") : t("import.token.notFound")}
          </Badge>
        </span>
        <SearchableSelect
          options={options}
          getId={(option) => option.id}
          getLabel={(option) => option.label}
          value={choices[key] ?? null}
          nullLabel={creates ? t("import.token.createOption") : t("import.token.leaveEmpty")}
          triggerProps={{ "aria-label": t("import.token.chooseFor", { value: token.text }) }}
          onChange={(option) =>
            setChoices((current) => {
              const next = { ...current };
              if (option) next[key] = option.id;
              else delete next[key];
              return next;
            })
          }
        />
      </span>
    );
  }

  function renderCell(rowIndex: number, column: ListColumn, cell: ListImportCell | undefined) {
    if (!cell) return <span className="muted">–</span>;
    if (column.value_type === "text") return cell.text;
    return cell.tokens.map((token, tokenIndex) => (
      <div key={tokenIndex}>{tokenControl(column, rowIndex, tokenIndex, token)}</div>
    ));
  }

  function remainingOpen(preview: ListImportPreview): number {
    let open = 0;
    for (const row of preview.rows) {
      for (const cell of row.cells) {
        const column = columnById.get(cell.column_id);
        if (!column) continue;
        cell.tokens.forEach((token, tokenIndex) => {
          if (token.status === "ok" || choices[choiceKey(row.index, column.id, tokenIndex)]) return;
          if (willCreatePerson(column.value_type, token, createPeople)) return;
          open += 1;
        });
      }
    }
    return open;
  }

  const hasPersonColumn = columns.some((column) => column.value_type !== "text" && column.value_type !== "event");
  const keyOptions = columns.filter((column) => LIST_IMPORT_KEY_TYPES.includes(column.value_type));

  return (
    <ColumnMappingModal<string, ListImportPreview>
      open={open}
      onClose={onClose}
      title={t("import.title", { name: definition.name })}
      description={t("import.description")}
      targets={targets}
      loadPreview={loadPreview}
      onImport={runImport}
      errorMessage={(error) => importError(error, t("import.toasts.previewFailed"))}
      refreshKey={activeKey ?? ""}
      help={
        <ImportFormatExample
          labels={exampleLabels}
          columns={formatColumns}
          exampleRows={exampleRows}
          onDownload={downloadTemplate}
          loading={formatState === "loading"}
          failed={formatState === "failed"}
          onRetry={() => {
            setFormatState("idle");
            void loadFormat();
          }}
          onOpen={() => void loadFormat()}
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
          {preview.skipped_empty > 0 ? <span className="pill">{t("import.summary.skipped", { count: preview.skipped_empty })}</span> : null}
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
                <Badge variant={row.action === "update" ? "info" : "success"}>
                  {row.action === "update" ? t("import.row.update") : t("import.row.create")}
                </Badge>
              </td>
            </tr>
          );
        })
      }
      canImport={(preview) => preview.rows.length > 0 && !(updateExisting && !keyColumn)}
      importLabel={(preview) => t("import.importRows", { count: preview.rows.length })}
    />
  );
}
