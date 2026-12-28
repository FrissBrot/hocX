"use client";

import { ChangeEvent, useEffect, useMemo, useRef, useState } from "react";
import { useTranslations } from "next-intl";

import { TABULAR_IMPORT_ACCEPT } from "@/components/import/column-mapping-modal";
import { ListColumnTypeMenu } from "@/components/lists/list-column-type-menu";
import { ImportErrorsDownload, useListImportCells, useListImportError } from "@/components/lists/list-import-cells";
import { ListImportReadingControls, ListImportSourceNotices } from "@/components/lists/list-import-reading";
import { Badge } from "@/components/ui/badge";
import { DataTable } from "@/components/ui/data-table";
import { Modal } from "@/components/ui/modal";
import { StatusBanner } from "@/components/ui/status-banner";
import { Switch } from "@/components/ui/switch";
import { useToast } from "@/contexts/toast-context";
import { browserApiFetch, LONG_RUNNING_TIMEOUT_MS } from "@/lib/api/client";
import { apiErrorCode } from "@/lib/api/error-message";
import {
  appendSource, ImportTarget, ListFromFileColumn, ListFromFilePreview, ListFromFileResult, ListImportSource, listNameFromFile,
  NO_READING_CHOICE, ReadingChoice, sourceName,
} from "@/lib/lists/list-import";
import type { EventSummary, ListColumn, ParticipantSummary, StructuredListValueType } from "@/types/api";

/**
 * «Neue Liste aus Datei» (1.16): Datei wählen → Spalten aus der Kopfzeile mit Typ-Vorschlag
 * (Text, Zahl, Datum, Auswahl, Ja/Nein seit 1.17, Person, Personen, Termin) → Name, Typ und «übernehmen» je Spalte ändern, Listenname →
 * Vorschau wie beim Import (gemeinsame Zellen aus list-import-cells) → Liste anlegen und füllen in
 * einer Transaktion. Erst beim Öffnen per import() aus list-manager.tsx geladen.
 *
 * Seit 1.20 (Konzept Dokument-Editor §14): Quelle auch eine Datei aus «Dateien» (`initialSource` kind «stored»,
 * Rechte der Person im Backend) oder im Assistenten erkannte Zeilen (kind «rows», Foto/Text). Blatt und Kopfzeile
 * wählbar, Hinweise auf Verluste (Formeln, verbundene Zellen, Formate), Zielvorschlag (Termine/Personen/Finanzen),
 * «schon übernommen in …» mit «Einträge ergänzen», Stufe der neuen Liste (erbt mindestens die der Datei).
 *
 * Tastatur: «Datei wählen» ist ein echter Button (das Datei-Feld ist nie im Tab-Fluss), je Spalte
 * Kontrollkästchen, Textfeld und Typ-Menü (ListColumnTypeMenu); Escape schliesst über Modal.
 */

type SpecColumn = Omit<ListFromFileColumn, "key">;

const CONVERSION_RETRY_MS = 4000;
const CONVERSION_MAX_TRIES = 15;

export function ListFromFileDialog({
  open,
  onClose,
  availableParticipants,
  availableEvents,
  onCreated,
  initialSource = null,
  initialName = "",
  initialTypes = null,
  origin = "dialog",
  onAppend,
  onTarget,
}: {
  open: boolean;
  onClose: () => void;
  availableParticipants: ParticipantSummary[];
  availableEvents: EventSummary[];
  onCreated: (result: ListFromFileResult) => void;
  /** 1.20: Quelle von aussen (Datei-Detail, Assistent); ohne sie wählt die Person eine Datei vom Gerät. */
  initialSource?: ListImportSource | null;
  initialName?: string;
  /** 1.20 I7: Typen aus der KI-Deutung (Spalten-ID → Typ), nur Vorschlag - die Person kann jeden ändern. */
  initialTypes?: Record<string, StructuredListValueType> | null;
  origin?: "dialog" | "assistant";
  /** «Einträge ergänzen» in eine bestehende Liste (dieselbe Quelle, dasselbe Blatt, dieselbe Kopfzeile). */
  onAppend?: (listId: string, source: ListImportSource, choice: ReadingChoice) => void;
  /** Zielvorschlag Termine: die Quelle an den Termin-Import weiterreichen. */
  onTarget?: (target: ImportTarget, source: ListImportSource) => void;
}) {
  const t = useTranslations("listsFromFile");
  const tImport = useTranslations("lists");
  const tTabular = useTranslations("common.tabularImport");
  const showToast = useToast();
  const importError = useListImportError();
  const inputRef = useRef<HTMLInputElement | null>(null);
  const requestRef = useRef(0);
  const retryRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const [source, setSource] = useState<ListImportSource | null>(initialSource);
  const [choice, setChoice] = useState<ReadingChoice>(NO_READING_CHOICE);
  const [name, setName] = useState(initialName || (initialSource ? listNameFromFile(sourceName(initialSource)) : ""));
  const [columns, setColumns] = useState<ListFromFileColumn[]>([]);
  const [result, setResult] = useState<ListFromFilePreview | null>(null);
  const [loading, setLoading] = useState(false);
  const [converting, setConverting] = useState(false);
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

  useEffect(() => {
    // Quelle von aussen: Vorschau sofort (mit den Typen der KI-Deutung, falls vorhanden)
    if (open && initialSource) void requestPreview(initialSource, null, NO_READING_CHOICE, 0, initialTypes);
    return () => {
      if (retryRef.current) clearTimeout(retryRef.current);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps -- nur beim Öffnen mit neuer Quelle
  }, [open, initialSource]);

  function spec(current: ListFromFileColumn[] | null, extra: Record<string, unknown> = {}): string {
    const specColumns: SpecColumn[] | undefined = current?.map(({ source: column, title, value_type, include }) => ({ source: column, title, value_type, include }));
    return JSON.stringify({ ...(specColumns ? { columns: specColumns } : {}), ...extra });
  }

  function body(selected: ListImportSource, json: string, readingChoice: ReadingChoice): FormData {
    const data = appendSource(new FormData(), selected, readingChoice);
    data.append("spec", json);
    return data;
  }

  async function requestPreview(
    selected: ListImportSource, current: ListFromFileColumn[] | null, readingChoice: ReadingChoice, attempt = 0,
    types: Record<string, StructuredListValueType> | null = null,
  ) {
    const requestId = ++requestRef.current;
    setLoading(true);
    setError(null);
    // Andere Spalten oder Typen: eine getroffene Auswahl gehört nicht mehr sicher zur Zelle
    setChoices({});
    try {
      let next = await browserApiFetch<ListFromFilePreview>("/api/lists/from-file/preview", {
        method: "POST",
        body: body(selected, spec(current), readingChoice),
        timeoutMs: LONG_RUNNING_TIMEOUT_MS,
      });
      if (types && Object.keys(types).length) {
        // KI-Typen nur für Spalten, die die Regeln als «Text» liessen; danach mit diesen Typen neu rechnen
        const typed = next.columns.map((column) => (column.value_type === "text" && types[column.key] ? { ...column, value_type: types[column.key] } : column));
        next = await browserApiFetch<ListFromFilePreview>("/api/lists/from-file/preview", {
          method: "POST", body: body(selected, spec(typed), readingChoice), timeoutMs: LONG_RUNNING_TIMEOUT_MS,
        });
      }
      if (requestId !== requestRef.current) return;
      setConverting(false);
      setResult(next);
      // Namen behält die Oberfläche (die Vorschau ändert keine Namen); Typen und Auswahl vom Server
      setColumns((previous) =>
        next.columns.map((column) => ({ ...column, title: previous.find((p) => p.key === column.key)?.title ?? column.title }))
      );
    } catch (caught) {
      if (requestId !== requestRef.current) return;
      if (apiErrorCode(caught) === "tabular_conversion_pending" && attempt < CONVERSION_MAX_TRIES) {
        // .xls/.ods: der document-worker wandelt gerade um - nach kurzer Pause erneut fragen
        setConverting(true);
        retryRef.current = setTimeout(() => void requestPreview(selected, current, readingChoice, attempt + 1, types), CONVERSION_RETRY_MS);
        return;
      }
      setConverting(false);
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
    const next: ListImportSource = { kind: "upload", file: selected };
    setSource(next);
    setChoice(NO_READING_CHOICE);
    setColumns([]);
    setResult(null);
    setCreatePeople(false);
    if (!name.trim()) setName(listNameFromFile(selected.name));
    void requestPreview(next, null, NO_READING_CHOICE);
  }

  function changeReading(next: ReadingChoice) {
    if (!source) return;
    setChoice(next);
    // Anderes Blatt oder andere Kopfzeile: andere Spalten, Vorschlag neu
    setColumns([]);
    void requestPreview(source, null, next);
  }

  function changeColumn(key: string, patch: Partial<SpecColumn>, refresh: boolean) {
    const next = columns.map((column) => (column.key === key ? { ...column, ...patch } : column));
    setColumns(next);
    const count = next.filter((column) => column.include).length;
    const fits = count >= 1 && maxColumns >= count;
    // Zu viele oder keine Spalten: Hinweis statt Serverfehler, Vorschau erst wieder, wenn es passt
    if (refresh && source && fits) void requestPreview(source, next, choice);
  }

  async function create() {
    if (!source) return;
    setCommitting(true);
    try {
      const data = body(source, spec(columns, { name: name.trim(), choices, create_missing_people: createPeople }), choice);
      data.append("origin", origin);
      const created = await browserApiFetch<ListFromFileResult>("/api/lists/from-file", { method: "POST", body: data, timeoutMs: LONG_RUNNING_TIMEOUT_MS });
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
  const canCreate = Boolean(source && preview && name.trim() && !tooMany && !noneIncluded && !blankTitle && !loading && !committing);
  const confidential = (result?.classification ?? 1) >= 2;
  // Fehlerzeilen gehen unverschlüsselt hinaus: nie aus einer vertraulichen Datei (Backend sperrt es ebenso)
  const errorsAllowed = !(preview?.source_file && preview.source_file.level >= 2);
  const chooseButton = (
    <button type="button" className={source ? "button-secondary button-ghost" : "button-secondary"} onClick={() => inputRef.current?.click()}>
      {source ? tTabular("otherFile") : tTabular("chooseFile")}
    </button>
  );

  return (
    <Modal open={open} onClose={onClose} title={t("title")} description={initialSource?.kind === "stored" ? t("descriptionStored") : t("description")} size="wide">
      <div className="grid tabular-import">
        <input ref={inputRef} type="file" accept={TABULAR_IMPORT_ACCEPT} onChange={handleFileChange} hidden tabIndex={-1} aria-hidden="true" data-testid="list-from-file-input" />
        {!source ? (
          <div className="csv-import-dropzone">
            <strong>{tTabular("selectFile")}</strong>
            <span className="muted">{tTabular("fileTypes")}</span>
            {chooseButton}
          </div>
        ) : (
          <div className="csv-import-file-row">
            <span>
              <strong>{source.kind === "rows" && !source.name ? t("source.recognized") : sourceName(source)}</strong>
              {preview?.source_file?.version ? <span className="muted">{" · "}{t("source.version", { version: preview.source_file.version })}</span> : null}
              <span className="muted">
                {" · "}
                {result ? tTabular("columnsDetected", { count: columns.length }) : converting ? t("source.converting") : tTabular("reading")}
              </span>
            </span>
            {initialSource ? null : chooseButton}
          </div>
        )}

        {error ? <StatusBanner tone="error" message={error} /> : null}
        {converting ? <StatusBanner tone="info" message={t("source.convertingHelp")} /> : null}

        {source && result && preview ? (
          <>
            <ListImportSourceNotices
              preview={preview}
              suggestion={result.target_suggestion ?? null}
              onAppend={onAppend ? (listId) => onAppend(listId, source, choice) : undefined}
              onTarget={onTarget ? (target) => onTarget(target, source) : undefined}
            />
            {preview.reading ? <ListImportReadingControls reading={preview.reading} choice={choice} disabled={loading} onChange={changeReading} /> : null}

            <label className="field-stack">
              <span className="field-label">{t("name")}</span>
              <input value={name} maxLength={200} onChange={(event) => setName(event.target.value)} required />
            </label>
            {confidential ? <StatusBanner tone="info" message={t("classification.inherited")} /> : null}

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

            {hasPersonColumn && preview.can_create_people ? (
              <div className="import-options">
                <Switch
                  checked={createPeople}
                  onChange={setCreatePeople}
                  label={tImport("import.options.createPeople")}
                  help={tImport("import.options.createPeopleHelp")}
                />
              </div>
            ) : null}

            {!tooMany && !noneIncluded ? (
              <>
                <div className="status-row" aria-live="polite">
                  <Badge variant="success">{tImport("import.summary.create", { count: preview.create_count })}</Badge>
                  {remainingOpen(preview) > 0 ? <Badge variant="warning">{tImport("import.summary.open", { count: remainingOpen(preview) })}</Badge> : null}
                  {invalidCount(preview) > 0 ? <Badge variant="warning">{tImport("import.summary.invalid", { count: invalidCount(preview) })}</Badge> : null}
                  {preview.skipped_empty > 0 ? <span className="pill">{tImport("import.summary.skipped", { count: preview.skipped_empty })}</span> : null}
                  {errorsAllowed && remainingOpen(preview) + invalidCount(preview) > 0 ? (
                    <ImportErrorsDownload
                      path="/api/lists/from-file/errors"
                      fileName={tImport("import.errorFile.name")}
                      form={(format) => {
                        const data = body(source, spec(columns, { name: name.trim(), choices, create_missing_people: createPeople }), choice);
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
          {source && result ? (
            <button type="button" className="button-primary" disabled={!canCreate} onClick={() => void create()}>
              {committing ? t("creating") : t("create", { count: preview?.create_count ?? 0 })}
            </button>
          ) : null}
        </div>
      </div>
    </Modal>
  );
}
