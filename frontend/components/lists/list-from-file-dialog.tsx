"use client";

import { ChangeEvent, useMemo, useRef, useState } from "react";
import { useTranslations } from "next-intl";

import { TABULAR_IMPORT_ACCEPT } from "@/components/import/column-mapping-modal";
import { ListColumnTypeMenu } from "@/components/lists/list-column-type-menu";
import { ImportErrorsDownload, useListImportCells, useListImportError } from "@/components/lists/list-import-cells";
import { Badge } from "@/components/ui/badge";
import { DataTable } from "@/components/ui/data-table";
import { Modal } from "@/components/ui/modal";
import { StatusBanner } from "@/components/ui/status-banner";
import { Switch } from "@/components/ui/switch";
import { useToast } from "@/contexts/toast-context";
import { browserApiFetch, LONG_RUNNING_TIMEOUT_MS } from "@/lib/api/client";
import { ListFromFileColumn, ListFromFilePreview, ListFromFileResult, listNameFromFile } from "@/lib/lists/list-import";
import type { EventSummary, ListColumn, ParticipantSummary, StructuredListValueType } from "@/types/api";

/**
 * «Neue Liste aus Datei» (1.16): Datei wählen → Spalten aus der Kopfzeile mit Typ-Vorschlag
 * (Text, Zahl, Datum, Auswahl, Ja/Nein seit 1.17, Person, Personen, Termin) → Name, Typ und «übernehmen» je Spalte ändern, Listenname →
 * Vorschau wie beim Import (gemeinsame Zellen aus list-import-cells) → Liste anlegen und füllen in
 * einer Transaktion. Erst beim Öffnen per import() aus list-manager.tsx geladen.
 *
 * Tastatur: «Datei wählen» ist ein echter Button (das Datei-Feld ist nie im Tab-Fluss), je Spalte
 * Kontrollkästchen, Textfeld und Typ-Menü (ListColumnTypeMenu); Escape schliesst über Modal.
 */

type SpecColumn = Omit<ListFromFileColumn, "key">;

export function ListFromFileDialog({
  open,
  onClose,
  availableParticipants,
  availableEvents,
  onCreated,
}: {
  open: boolean;
  onClose: () => void;
  availableParticipants: ParticipantSummary[];
  availableEvents: EventSummary[];
  onCreated: (result: ListFromFileResult) => void;
}) {
  const t = useTranslations("listsFromFile");
  const tImport = useTranslations("lists");
  const tTabular = useTranslations("common.tabularImport");
  const showToast = useToast();
  const importError = useListImportError();
  const inputRef = useRef<HTMLInputElement | null>(null);
  const requestRef = useRef(0);
  const [file, setFile] = useState<File | null>(null);
  const [name, setName] = useState("");
  const [columns, setColumns] = useState<ListFromFileColumn[]>([]);
  const [result, setResult] = useState<ListFromFilePreview | null>(null);
  const [loading, setLoading] = useState(false);
  const [committing, setCommitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [choices, setChoices] = useState<Record<string, string>>({});
  const [createPeople, setCreatePeople] = useState(false);

  const included = useMemo(() => columns.filter((column) => column.include), [columns]);
  const maxColumns = result?.max_columns ?? 20;
  const listColumns = useMemo<ListColumn[]>(
    () => included.map((column, index) => ({ id: column.key, title: column.title, value_type: column.value_type, sort_index: (index + 1) * 10 })),
    [included]
  );
  const { renderCell, remainingOpen, invalidCount } = useListImportCells({
    columns: listColumns, choices, setChoices, createPeople, availableParticipants, availableEvents,
  });

  function spec(current: ListFromFileColumn[] | null, extra: Record<string, unknown> = {}): string {
    const specColumns: SpecColumn[] | undefined = current?.map(({ source, title, value_type, include }) => ({ source, title, value_type, include }));
    return JSON.stringify({ ...(specColumns ? { columns: specColumns } : {}), ...extra });
  }

  function body(selected: File, json: string): FormData {
    const data = new FormData();
    data.append("file", selected);
    data.append("spec", json);
    return data;
  }

  async function requestPreview(selected: File, current: ListFromFileColumn[] | null) {
    const requestId = ++requestRef.current;
    setLoading(true);
    setError(null);
    // Andere Spalten oder Typen: eine getroffene Auswahl gehört nicht mehr sicher zur Zelle
    setChoices({});
    try {
      const next = await browserApiFetch<ListFromFilePreview>("/api/lists/from-file/preview", {
        method: "POST",
        body: body(selected, spec(current)),
      });
      if (requestId !== requestRef.current) return;
      setResult(next);
      // Namen behält die Oberfläche (die Vorschau ändert keine Namen); Typen und Auswahl vom Server
      setColumns((previous) =>
        next.columns.map((column) => ({ ...column, title: previous.find((p) => p.key === column.key)?.title ?? column.title }))
      );
    } catch (caught) {
      if (requestId !== requestRef.current) return;
      setError(importError(caught, t("toasts.previewFailed")));
      setResult(null);
    } finally {
      if (requestId === requestRef.current) setLoading(false);
    }
  }

  function handleFileChange(event: ChangeEvent<HTMLInputElement>) {
    const selected = event.target.files?.[0];
    event.target.value = "";
    if (!selected) return;
    setFile(selected);
    setColumns([]);
    setResult(null);
    setCreatePeople(false);
    if (!name.trim()) setName(listNameFromFile(selected.name));
    void requestPreview(selected, null);
  }

  function changeColumn(key: string, patch: Partial<SpecColumn>, refresh: boolean) {
    const next = columns.map((column) => (column.key === key ? { ...column, ...patch } : column));
    setColumns(next);
    const count = next.filter((column) => column.include).length;
    const fits = count >= 1 && maxColumns >= count;
    // Zu viele oder keine Spalten: Hinweis statt Serverfehler, Vorschau erst wieder, wenn es passt
    if (refresh && file && fits) void requestPreview(file, next);
  }

  async function create() {
    if (!file) return;
    setCommitting(true);
    try {
      const created = await browserApiFetch<ListFromFileResult>("/api/lists/from-file", {
        method: "POST",
        body: body(file, spec(columns, { name: name.trim(), choices, create_missing_people: createPeople })),
        timeoutMs: LONG_RUNNING_TIMEOUT_MS,
      });
      showToast(t("toasts.done", { name: name.trim(), created: created.created, people: created.people_created }), "success");
      if (created.invalid) showToast(tImport("import.toasts.issues", { skipped: 0, invalid: created.invalid }), "info");
      onCreated(created);
    } catch (caught) {
      showToast(importError(caught, t("toasts.failed")), "error");
    } finally {
      setCommitting(false);
    }
  }

  const preview = result?.preview ?? null;
  const tooMany = included.length > maxColumns;
  const noneIncluded = columns.length > 0 && included.length === 0;
  const hasPersonColumn = included.some((column) => column.value_type === "participant" || column.value_type === "participants");
  const blankTitle = included.some((column) => !column.title.trim());
  const canCreate = Boolean(file && preview && name.trim() && !tooMany && !noneIncluded && !blankTitle && !loading && !committing);
  const chooseButton = (
    <button type="button" className={file ? "button-secondary button-ghost" : "button-secondary"} onClick={() => inputRef.current?.click()}>
      {file ? tTabular("otherFile") : tTabular("chooseFile")}
    </button>
  );

  return (
    <Modal open={open} onClose={onClose} title={t("title")} description={t("description")} size="wide">
      <div className="grid tabular-import">
        <input ref={inputRef} type="file" accept={TABULAR_IMPORT_ACCEPT} onChange={handleFileChange} hidden tabIndex={-1} aria-hidden="true" data-testid="list-from-file-input" />
        {!file ? (
          <div className="csv-import-dropzone">
            <strong>{tTabular("selectFile")}</strong>
            <span className="muted">{tTabular("fileTypes")}</span>
            {chooseButton}
          </div>
        ) : (
          <div className="csv-import-file-row">
            <span>
              <strong>{file.name}</strong>
              <span className="muted">
                {" · "}
                {result ? tTabular("columnsDetected", { count: columns.length }) : tTabular("reading")}
              </span>
            </span>
            {chooseButton}
          </div>
        )}

        {error ? <StatusBanner tone="error" message={error} /> : null}

        {file && result ? (
          <>
            <label className="field-stack">
              <span className="field-label">{t("name")}</span>
              <input value={name} maxLength={200} onChange={(event) => setName(event.target.value)} required />
            </label>

            <fieldset className="list-from-file-columns">
              <legend className="field-label">{t("columns.title")}</legend>
              <p className="muted">{t("columns.help")}</p>
              <DataTable columns={[t("columns.include"), t("columns.source"), t("columns.name"), t("columns.type")]} emptyMessage={tTabular("noRows")}>
                {columns.map((column) => (
                  <tr key={column.key} className={column.include ? undefined : "list-from-file-skipped"}>
                    <td>
                      <input
                        type="checkbox"
                        checked={column.include}
                        aria-label={t("columns.includeFor", { column: column.source })}
                        onChange={(event) => changeColumn(column.key, { include: event.target.checked }, true)}
                      />
                    </td>
                    <td>{column.source}</td>
                    <td>
                      <input
                        className="list-from-file-title"
                        value={column.title}
                        maxLength={200}
                        disabled={!column.include}
                        aria-label={t("columns.nameFor", { column: column.source })}
                        onChange={(event) => changeColumn(column.key, { title: event.target.value }, false)}
                      />
                    </td>
                    <td>
                      {column.include ? (
                        <ListColumnTypeMenu
                          value={column.value_type}
                          label={t("columns.typeFor", { column: column.source })}
                          saved={false}
                          onChange={(type: StructuredListValueType) => changeColumn(column.key, { value_type: type }, true)}
                        />
                      ) : (
                        <span className="muted">{t("columns.skipped")}</span>
                      )}
                    </td>
                  </tr>
                ))}
              </DataTable>
              <span className="muted">{t("columns.count", { count: included.length, max: maxColumns })}</span>
            </fieldset>

            {tooMany ? <StatusBanner tone="warning" message={t("columns.tooMany", { max: maxColumns })} /> : null}
            {noneIncluded ? <StatusBanner tone="warning" message={t("columns.none")} /> : null}
            {blankTitle ? <StatusBanner tone="warning" message={t("columns.blankName")} /> : null}

            {hasPersonColumn && preview?.can_create_people ? (
              <div className="import-options">
                <Switch
                  checked={createPeople}
                  onChange={setCreatePeople}
                  label={tImport("import.options.createPeople")}
                  help={tImport("import.options.createPeopleHelp")}
                />
              </div>
            ) : null}

            {preview && !tooMany && !noneIncluded ? (
              <>
                <div className="status-row" aria-live="polite">
                  <Badge variant="success">{tImport("import.summary.create", { count: preview.create_count })}</Badge>
                  {remainingOpen(preview) > 0 ? <Badge variant="warning">{tImport("import.summary.open", { count: remainingOpen(preview) })}</Badge> : null}
                  {invalidCount(preview) > 0 ? <Badge variant="warning">{tImport("import.summary.invalid", { count: invalidCount(preview) })}</Badge> : null}
                  {preview.skipped_empty > 0 ? <span className="pill">{tImport("import.summary.skipped", { count: preview.skipped_empty })}</span> : null}
                  {file && remainingOpen(preview) + invalidCount(preview) > 0 ? (
                    <ImportErrorsDownload
                      path="/api/lists/from-file/errors"
                      fileName={tImport("import.errorFile.name")}
                      form={(format) => {
                        const data = body(file, spec(columns, { name: name.trim(), choices, create_missing_people: createPeople }));
                        data.append("format", format);
                        return data;
                      }}
                    />
                  ) : null}
                  {loading ? <span className="muted">{tTabular("updatingPreview")}</span> : null}
                </div>
                <DataTable columns={[tImport("import.columns.row"), ...listColumns.map((column) => column.title)]} emptyMessage={tTabular("noRows")}>
                  {preview.rows.map((row) => {
                    const cells = new Map(row.cells.map((cell) => [cell.column_id, cell]));
                    return (
                      <tr key={row.index}>
                        <td>{row.row_number}</td>
                        {listColumns.map((column) => (
                          <td key={column.id}>{renderCell(row.index, column, cells.get(column.id))}</td>
                        ))}
                      </tr>
                    );
                  })}
                </DataTable>
              </>
            ) : null}
          </>
        ) : null}

        <div className="modal-actions">
          <button type="button" className="button-ghost" onClick={onClose}>
            {tTabular("cancel")}
          </button>
          {file && result ? (
            <button type="button" className="button-primary" disabled={!canCreate} onClick={() => void create()}>
              {committing ? t("creating") : t("create", { count: preview?.create_count ?? 0 })}
            </button>
          ) : null}
        </div>
      </div>
    </Modal>
  );
}
