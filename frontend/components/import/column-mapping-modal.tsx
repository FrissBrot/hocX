"use client";

import { ChangeEvent, ReactNode, useEffect, useRef, useState } from "react";
import { useTranslations } from "next-intl";

import { DataTable } from "@/components/ui/data-table";
import { Modal } from "@/components/ui/modal";
import { SearchableSelect } from "@/components/ui/searchable-select";
import { StatusBanner } from "@/components/ui/status-banner";

/**
 * Gemeinsamer Tabellen-Import (CSV und Excel/.xlsx) mit Spaltenzuordnung, genutzt von Mitgliedern,
 * Terminen und dem Einrichtungs-Assistenten. Der Dialog kennt nur den Ablauf:
 * Datei wählen → Vorschau vom Backend (Vorschlag der Zuordnung) → Zuordnung ändern (neue
 * Vorschau) → importieren. Was eine Zeile bedeutet, bestimmt der Aufrufer über die Render-Props.
 *
 * Tastatur: «Datei wählen» ist ein echter Button (das versteckte Datei-Feld ist nie im Tab-Fluss),
 * die Zuordnung sind `SearchableSelect`s mit Label, Escape schliesst über `Modal`.
 */

export const TABULAR_IMPORT_ACCEPT =
  ".csv,.xlsx,text/csv,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet";

export type MappingTarget<F extends string> = { field: F; label: string; required?: boolean };

export type ColumnMap<F extends string> = Partial<Record<F, string>>; // i18n-ok: Typdefinition, kein UI-Text

export type MappingPreview = {
  detected_columns: string[];
  resolved_map: Record<string, string>;
  /** Spaltenkopf -> Beispielwert aus der Datei (optional; zeigt der Dialog unter der Zuordnung). */
  samples?: Record<string, string>;
};

type Props<F extends string, P extends MappingPreview> = {
  open: boolean;
  onClose: () => void;
  title: string;
  description?: string;
  targets: MappingTarget<F>[];
  /** Vorschau vom Backend; `columnMap` null = automatische Zuordnung (Vorschlag). */
  loadPreview: (file: File, columnMap: ColumnMap<F> | null) => Promise<P>;
  /** Import ausführen; wirft bei Fehler (Dialog bleibt offen, Datei bleibt gewählt). */
  onImport: (file: File, columnMap: ColumnMap<F>) => Promise<void>;
  errorMessage: (error: unknown) => string;
  previewColumns: string[];
  renderRows: (preview: P) => ReactNode;
  renderSummary: (preview: P) => ReactNode;
  canImport: (preview: P) => boolean;
  importLabel: (preview: P) => string;
  /** Formathilfe (z. B. Beispiel oder Hilfe-Popover) unter der Dateiauswahl. */
  help?: ReactNode;
  /** Zusätzliche Aktion links neben «Importieren» (z. B. Vorlage herunterladen). */
  secondaryAction?: ReactNode;
  /** Optionen des Aufrufers zwischen Zuordnung und Vorschau (z. B. Modus des Imports). */
  options?: ReactNode;
  /** Ändert sich der Wert, lädt der Dialog die Vorschau mit der aktuellen Zuordnung neu
   * (Optionen, die das Ergebnis der Vorschau beeinflussen). */
  refreshKey?: string;
  accept?: string;
  /** Neue Vorschau ist da (z. B. um eine Zeilenauswahl des Aufrufers zurückzusetzen). */
  onPreview?: (preview: P) => void;
  /** Zeile links neben den Aktionen (z. B. «19 von 23 gewählt · 4 werden ausgelassen»). */
  footerNote?: (preview: P) => ReactNode;
  /** «fields» (Standard): je Zielfeld eine Spaltenwahl. «columns»: Tabelle je Spalte der Datei mit Beispiel und
   * Zielfeld (Mockups 1.19 CSV-Bankimport, Finanz-Archiv). */
  mappingLayout?: "fields" | "columns";
  /** Zeile unter der Zuordnung (z. B. erkannte Formate). */
  mappingNote?: (preview: P) => ReactNode;
  /** Geführter Ablauf in vier Schritten (Datei → Zuordnung → Prüfen → Importieren, Mockup 1.19 Finanz-Archiv):
   * `fileOptions` im ersten Schritt, `options` bei der Zuordnung, `reviewOptions` beim Prüfen, `renderConfirm` zuletzt. */
  stepped?: {
    fileOptions?: ReactNode;
    reviewOptions?: (preview: P) => ReactNode;
    renderConfirm: (preview: P) => ReactNode;
    /** Weiter aus dem Prüfen-Schritt (z. B. erst nach einer nötigen Wahl). */
    canReview?: (preview: P) => boolean;
  };
};

const STEPS = ["file", "mapping", "review", "confirm"] as const;

export function ColumnMappingModal<F extends string, P extends MappingPreview>({
  open,
  onClose,
  title,
  description,
  targets,
  loadPreview,
  onImport,
  errorMessage,
  previewColumns,
  renderRows,
  renderSummary,
  canImport,
  importLabel,
  help,
  secondaryAction,
  options,
  refreshKey,
  accept = TABULAR_IMPORT_ACCEPT,
  onPreview,
  footerNote,
  mappingLayout = "fields",
  mappingNote,
  stepped,
}: Props<F, P>) {
  const t = useTranslations("common.tabularImport");
  const inputRef = useRef<HTMLInputElement | null>(null);
  const requestRef = useRef(0);
  const [file, setFile] = useState<File | null>(null);
  const [columnMap, setColumnMap] = useState<ColumnMap<F>>({});
  const [preview, setPreview] = useState<P | null>(null);
  const [loading, setLoading] = useState(false);
  const [committing, setCommitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [step, setStep] = useState(0);

  useEffect(() => {
    if (!open) return;
    requestRef.current += 1;
    setStep(0);
    setFile(null);
    setColumnMap({});
    setPreview(null);
    setLoading(false);
    setCommitting(false);
    setError(null);
  }, [open]);

  // Neue Vorschau, wenn sich eine Option des Aufrufers ändert (nicht beim ersten Öffnen)
  const lastRefreshKey = useRef(refreshKey);
  useEffect(() => {
    if (lastRefreshKey.current === refreshKey) return;
    lastRefreshKey.current = refreshKey;
    if (!file || !preview) return;
    const explicit = Object.fromEntries(targets.map((target) => [target.field, columnMap[target.field] ?? ""])) as ColumnMap<F>;
    void requestPreview(file, explicit);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [refreshKey]);

  async function requestPreview(nextFile: File, map: ColumnMap<F> | null) {
    const requestId = ++requestRef.current;
    setLoading(true);
    setError(null);
    try {
      const result = await loadPreview(nextFile, map);
      // Nur die Antwort der letzten Anfrage zählt (schnelles Umstellen mehrerer Felder).
      if (requestId !== requestRef.current) return;
      setPreview(result);
      onPreview?.(result);
      if (map === null) {
        const suggested: ColumnMap<F> = {};
        for (const target of targets) {
          const column = result.resolved_map[target.field];
          if (column) suggested[target.field] = column;
        }
        setColumnMap(suggested);
      }
    } catch (caught) {
      if (requestId !== requestRef.current) return;
      setError(errorMessage(caught));
      // Beim ersten Lesen gibt es keine Vorschau; nach einer Zuordnungsänderung bleibt der letzte
      // Stand stehen, damit die Zuordnung bedienbar bleibt (Import dann gesperrt, bis es klappt).
      if (map === null) setPreview(null);
    } finally {
      if (requestId === requestRef.current) setLoading(false);
    }
  }

  function handleFileChange(event: ChangeEvent<HTMLInputElement>) {
    const selected = event.target.files?.[0];
    event.target.value = "";
    if (!selected) return;
    setFile(selected);
    setColumnMap({});
    setPreview(null);
    setStep(0);
    void requestPreview(selected, null);
  }

  /** Spalte der Datei einem Zielfeld zuordnen (Ansicht «columns»): ein Feld nimmt genau eine Spalte. */
  function mapColumn(column: string, field: F | null) {
    if (!file) return;
    const next: ColumnMap<F> = {};
    for (const target of targets) {
      const current = columnMap[target.field];
      if (current && current !== column && target.field !== field) next[target.field] = current;
    }
    if (field) next[field] = column;
    const explicit = Object.fromEntries(targets.map((target) => [target.field, next[target.field] ?? ""])) as ColumnMap<F>;
    setColumnMap(next);
    void requestPreview(file, explicit);
  }

  function updateMapping(field: F, column: string) {
    if (!file) return;
    // Vollständige Zuordnung senden: ein leeres Feld heisst «nicht zuordnen», nicht «Vorschlag».
    const next = { ...columnMap, [field]: column } as ColumnMap<F>;
    const explicit = Object.fromEntries(targets.map((target) => [target.field, next[target.field] ?? ""])) as ColumnMap<F>;
    setColumnMap(next);
    void requestPreview(file, explicit);
  }

  async function confirmImport() {
    if (!file || !preview) return;
    setCommitting(true);
    try {
      const explicit = Object.fromEntries(targets.map((target) => [target.field, columnMap[target.field] ?? ""])) as ColumnMap<F>;
      await onImport(file, explicit);
    } catch {
      // Meldung zeigt der Aufrufer (Toast); Datei und Zuordnung bleiben für einen neuen Versuch.
    } finally {
      setCommitting(false);
    }
  }

  const missingRequired = targets.some((target) => target.required && !columnMap[target.field]);
  const chooseButton = (
    <button type="button" className={file ? "button-secondary button-ghost" : "button-secondary"} onClick={() => inputRef.current?.click()}>
      {file ? t("otherFile") : t("chooseFile")}
    </button>
  );

  const stepKey = STEPS[step];
  const fieldOf = (column: string) => targets.find((target) => columnMap[target.field] === column)?.field ?? null;

  const mappingBlock = preview ? (
    <fieldset className="tabular-import-mapping">
      <legend className="field-label">{t("mappingTitle")}</legend>
      {mappingLayout === "columns" ? (
        <DataTable
          density="compact"
          columns={[
            { key: "column", label: t("colColumn") },
            { key: "sample", label: t("colSample") },
            { key: "field", label: t("colField") },
          ]}
        >
          {preview.detected_columns.map((column) => (
            <tr key={column}>
              <th scope="row" className="tabular-import-column-name">{column}</th>
              <td className="muted num">{preview.samples?.[column] ?? ""}</td>
              <td className="tabular-import-field-cell">
                <SearchableSelect
                  className={!fieldOf(column) ? "mapping-unmapped" : undefined}
                  options={targets}
                  getId={(target) => target.field}
                  getLabel={(target) => (target.required ? `${target.label} *` : target.label)}
                  value={fieldOf(column)}
                  onChange={(target) => mapColumn(column, target?.field ?? null)}
                  nullLabel={t("doNotMap")}
                  triggerProps={{ "aria-label": t("fieldFor", { column }) }}
                />
              </td>
            </tr>
          ))}
        </DataTable>
      ) : (
        <div className="csv-import-mapping-grid">
          {targets.map((target) => (
            <label key={target.field} className="field-stack csv-import-mapping-field">
              <span className="field-label">
                {target.label}
                {target.required ? <span className="csv-import-required" aria-hidden="true">*</span> : null}
              </span>
              <SearchableSelect
                className={!columnMap[target.field] ? "mapping-unmapped" : undefined}
                options={preview.detected_columns}
                getId={(column) => column}
                getLabel={(column) => column}
                value={columnMap[target.field] ?? null}
                onChange={(column) => updateMapping(target.field, column ?? "")}
                nullLabel={t("doNotMap")}
              />
              {columnMap[target.field] && preview.samples?.[columnMap[target.field] as string] ? (
                <small className="muted csv-import-sample">{t("sampleValue", { value: preview.samples[columnMap[target.field] as string] })}</small>
              ) : null}
            </label>
          ))}
        </div>
      )}
      {mappingNote ? <p className="field-help">{mappingNote(preview)}</p> : null}
      {missingRequired ? <StatusBanner tone="warning" message={t("requiredMissing")} /> : null}
    </fieldset>
  ) : null;

  const reviewBlock = preview ? (
    <>
      <div className="status-row" aria-live="polite">
        {renderSummary(preview)}
        {loading ? <span className="muted">{t("updatingPreview")}</span> : null}
      </div>
      <DataTable columns={previewColumns} emptyMessage={t("noRows")}>
        {renderRows(preview)}
      </DataTable>
    </>
  ) : null;

  const blocked = committing || loading || Boolean(error) || missingRequired;
  const nextDisabled = !file || !preview || blocked
    || (stepKey === "review" && stepped?.canReview ? !stepped.canReview(preview) : false);
  const lastStep = !stepped || stepKey === "confirm";

  return (
    <Modal open={open} onClose={onClose} title={title} description={description} size="wide">
      <div className="grid tabular-import">
        <input ref={inputRef} type="file" accept={accept} onChange={handleFileChange} hidden tabIndex={-1} aria-hidden="true" data-testid="tabular-import-file" />
        {stepped ? (
          <ol className="wizard-steps tabular-import-steps" aria-label={t("steps.label")}>
            {STEPS.map((entry, index) => (
              <li className="wizard-step" key={entry} aria-current={index === step ? "step" : undefined}>
                <span className={`wizard-step-dot${index === step ? " is-active" : ""}${index < step ? " is-done" : ""}`} aria-hidden="true">{index + 1}</span>
                <span className={`wizard-step-label${index === step ? " is-active" : ""}`}>
                  <span className="visually-hidden">{t("steps.stepOf", { step: index + 1, count: STEPS.length })} </span>
                  {t(`steps.${entry}`)}
                </span>
                {index < STEPS.length - 1 ? <span className={`wizard-step-line${index < step ? " is-done" : ""}`} aria-hidden="true" /> : null}
              </li>
            ))}
          </ol>
        ) : null}
        {stepped && stepKey !== "file" ? null : !file ? (
          <div className="csv-import-dropzone">
            <strong>{t("selectFile")}</strong>
            <span className="muted">{t("fileTypes")}</span>
            {chooseButton}
          </div>
        ) : (
          <div className="csv-import-file-row">
            <span>
              <strong>{file.name}</strong>
              <span className="muted">
                {" · "}
                {preview ? t("columnsDetected", { count: preview.detected_columns.length }) : t("reading")}
              </span>
            </span>
            {chooseButton}
          </div>
        )}

        {!stepped || stepKey === "file" ? help : null}
        {stepped && stepKey === "file" && file ? stepped.fileOptions : null}

        {error ? <StatusBanner tone="error" message={error} /> : null}

        {file && preview && !stepped ? (
          <>
            {mappingBlock}
            {options}
            {reviewBlock}
          </>
        ) : null}
        {file && preview && stepped && stepKey === "mapping" ? <>{mappingBlock}{options}</> : null}
        {file && preview && stepped && stepKey === "review" ? <>{stepped.reviewOptions?.(preview)}{reviewBlock}</> : null}
        {file && preview && stepped && stepKey === "confirm" ? stepped.renderConfirm(preview) : null}

        <div className="modal-actions">
          {file && preview && footerNote ? <span className="muted tabular-import-footer-note" aria-live="polite">{footerNote(preview)}</span> : null}
          {stepped && step > 0 ? (
            <button type="button" className="button-secondary" onClick={() => setStep(step - 1)} disabled={committing}>
              {t("back")}
            </button>
          ) : (
            <button type="button" className="button-ghost" onClick={onClose}>
              {t("cancel")}
            </button>
          )}
          {secondaryAction}
          {stepped && !lastStep ? (
            <button type="button" className="button-primary" disabled={nextDisabled} onClick={() => setStep(step + 1)}>
              {t("next")}
            </button>
          ) : null}
          {lastStep && file && preview ? (
            <button
              type="button"
              className="button-primary"
              disabled={blocked || !canImport(preview)}
              onClick={() => void confirmImport()}
            >
              {committing ? t("importing") : importLabel(preview)}
            </button>
          ) : null}
        </div>
      </div>
    </Modal>
  );
}
