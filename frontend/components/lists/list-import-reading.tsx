"use client";

import { useEffect, useState } from "react";
import { useTranslations } from "next-intl";

import { Select } from "@/components/ui/select";
import { formatDate } from "@/lib/utils/format";
import type { ImportTarget, ListImportPreview, ReadingChoice, TabularReading } from "@/lib/lists/list-import";

/**
 * Blatt und Kopfzeile wählen (1.20, T2, Entscheid O5: ein Blatt je Übernahme) - nur sichtbar, wenn die Datei mehrere
 * Blätter hat bzw. die Kopfzeile nicht in Zeile 1 steht oder geändert werden soll. Die Kopfzeile ist eine Zeilennummer
 * der Datei (wie in Excel); hocX schlägt sie vor.
 */
export function ListImportReadingControls({
  reading,
  choice,
  disabled,
  onChange,
}: {
  reading: TabularReading;
  choice: ReadingChoice;
  disabled?: boolean;
  onChange: (choice: ReadingChoice) => void;
}) {
  const t = useTranslations("listsFromFile.reading");
  const [headerDraft, setHeaderDraft] = useState(String(reading.header_row));
  useEffect(() => setHeaderDraft(String(reading.header_row)), [reading.header_row]);

  function commitHeader() {
    const value = Number.parseInt(headerDraft, 10);
    if (!Number.isFinite(value) || value < 1 || value > 30) {
      setHeaderDraft(String(reading.header_row));
      return;
    }
    if (value !== reading.header_row) onChange({ ...choice, headerRow: value });
  }

  return (
    <div className="list-import-reading">
      {reading.sheets.length > 1 ? (
        <label className="field-stack">
          <span className="field-label">{t("sheet")}</span>
          <Select
            value={String(reading.sheet_index ?? 0)}
            disabled={disabled}
            onChange={(event) => onChange({ sheet: Number(event.target.value), headerRow: null })}
          >
            {reading.sheets.map((sheet, index) => (
              <option key={index} value={index}>
                {sheet.rows ? t("sheetOption", { name: sheet.name || t("sheetUnnamed", { number: index + 1 }), rows: sheet.rows }) : sheet.name || t("sheetUnnamed", { number: index + 1 })}
              </option>
            ))}
          </Select>
        </label>
      ) : null}
      <label className="field-stack">
        <span className="field-label">{t("headerRow")}</span>
        <input
          className="list-import-header-row num"
          type="number"
          min={1}
          max={30}
          inputMode="numeric"
          value={headerDraft}
          disabled={disabled}
          onChange={(event) => setHeaderDraft(event.target.value)}
          onBlur={commitHeader}
          onKeyDown={(event) => {
            if (event.key === "Enter") {
              event.preventDefault();
              commitHeader();
            }
          }}
        />
      </label>
      {reading.header_row !== reading.suggested_header_row ? (
        <button type="button" className="button-ghost" disabled={disabled} onClick={() => onChange({ ...choice, headerRow: null })}>
          {t("useSuggestion", { row: reading.suggested_header_row })}
        </button>
      ) : null}
    </div>
  );
}

/**
 * Hinweise über der Spaltenwahl (1.20): was nicht übernommen wird (T2, «nichts geht still verloren»), schon übernommen
 * in … (T1, mit «Einträge ergänzen» bzw. «Liste öffnen»), Zielvorschlag (T3, O4) und Stufe.
 */
export function ListImportSourceNotices({
  preview,
  suggestion,
  onAppend,
  onTarget,
}: {
  preview: ListImportPreview;
  suggestion: { target: ImportTarget; reason: string } | null;
  onAppend?: (listId: string) => void;
  onTarget?: (target: ImportTarget) => void;
}) {
  const t = useTranslations("listsFromFile");
  const notes = preview.reading?.notes ?? [];
  const imported = preview.source_file?.imported_lists ?? [];
  return (
    <>
      {imported.length ? (
        <section className="list-import-notice" aria-label={t("alreadyImported.title")}>
          <strong>{t("alreadyImported.title")}</strong>
          <ul>
            {imported.map((list) => (
              <li key={list.id}>
                {t("alreadyImported.item", { name: list.name, date: formatDate(list.imported_at) })}
                {onAppend ? (
                  <>
                    {" "}
                    <button type="button" className="button-ghost" onClick={() => onAppend(list.id)}>
                      {t("alreadyImported.append")}
                    </button>
                  </>
                ) : null}
              </li>
            ))}
          </ul>
          <p className="muted">{t("alreadyImported.newList")}</p>
        </section>
      ) : null}
      {suggestion && suggestion.target !== "list" ? (
        <section className="list-import-notice" aria-label={t("target.title")}>
          <strong>{t(`target.${suggestion.target}.title`)}</strong>
          <p>{t(`target.reasons.${suggestion.reason}`)} {t(`target.${suggestion.target}.text`)}</p>
          {suggestion.target === "events" && onTarget ? (
            <div className="list-import-notice-actions">
              <button type="button" className="button-secondary" onClick={() => onTarget("events")}>{t("target.events.action")}</button>
            </div>
          ) : null}
        </section>
      ) : null}
      {notes.length ? (
        <section className="list-import-notice" aria-label={t("notes.title")}>
          <strong>{t("notes.title")}</strong>
          <ul>
            {notes.map((note) => (
              <li key={note.code}>
                {t(`notes.${note.code}`, { count: note.count, columns: note.columns.join(", ") })}
              </li>
            ))}
          </ul>
        </section>
      ) : null}
    </>
  );
}
