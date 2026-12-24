"use client";

import { ReactNode, useCallback, useState } from "react";
import { useTranslations } from "next-intl";

import { SearchableSelect } from "@/components/ui/searchable-select";
import type { EventImportOptions, EventImportPreview, EventImportTagDecision } from "@/types/api";

/**
 * Auswahl und Entscheidungen einer Termin-Import-Vorschau (1.19 I1/I2), gemeinsam für den Datei-Import
 * (`event-import-dialog.tsx`) und die freie Liste (`event-free-import-dialog.tsx`):
 * - Standard-Auswahl: nur bereite Zeilen; Dubletten, unsichere Zeilen und Fehler sind abgewählt, Fehler nie wählbar (E8).
 * - Entscheidung je neuem Tag (anlegen, zuordnen, leer lassen), Orts-Schreibweise übernehmen (E10).
 */
type PreviewRow = EventImportPreview["rows"][number];
// Auswahlwert der Tag-Entscheidung: «create», «clear» oder «map:<Tag>»
type TagChoice = string;

export function defaultSelected(row: PreviewRow): boolean {
  return !row.error && (row.status ?? "ready") === "ready" && !(row.notes && row.notes.length > 0);
}

function decisionOf(choice: TagChoice | undefined): EventImportTagDecision | null {
  if (!choice) return null;
  if (choice === "create" || choice === "clear") return { action: choice };
  return choice.startsWith("map:") ? { action: "map", tag: choice.slice(4) } : null;
}

export function useEventImportSelection() {
  const t = useTranslations("eventImport");
  const [toggled, setToggled] = useState<Set<number>>(new Set());
  const [tagChoices, setTagChoices] = useState<Record<string, TagChoice>>({});
  const [applyLocations, setApplyLocations] = useState(true);

  // Stabil (useCallback): Aufrufer setzen die Auswahl in einem Effekt zurück, wenn eine neue Vorschau kommt
  const reset = useCallback((next: EventImportPreview) => {
    setToggled(new Set());
    const keys = new Set((next.new_tags ?? []).map((tag) => tag.key));
    setTagChoices((current) => Object.fromEntries(Object.entries(current).filter(([key]) => keys.has(key))));
  }, []);

  function isSelected(row: PreviewRow): boolean {
    if (row.error) return false;
    return toggled.has(row.row_number) ? !defaultSelected(row) : defaultSelected(row);
  }

  function setRows(rows: PreviewRow[], selected: boolean) {
    setToggled((current) => {
      const next = new Set(current);
      for (const row of rows) {
        if (row.error) continue;
        const flip = defaultSelected(row) !== selected;
        if (flip) next.add(row.row_number);
        else next.delete(row.row_number);
      }
      return next;
    });
  }

  function toggleRow(row: PreviewRow) {
    setRows([row], !isSelected(row));
  }

  function selection(current: EventImportPreview) {
    const selected = current.rows.filter(isSelected);
    const neededTags = new Set(selected.filter((row) => row.tag_new && row.tag_key).map((row) => row.tag_key as string));
    const missingDecision = [...neededTags].some((key) => !decisionOf(tagChoices[key]));
    const createdTags = [...neededTags].filter((key) => tagChoices[key] === "create").length;
    return { selected, skipped: current.rows.length - selected.length, neededTags, missingDecision, createdTags };
  }

  function options(current: EventImportPreview): EventImportOptions {
    const { selected, neededTags } = selection(current);
    const decisions: Record<string, EventImportTagDecision> = {};
    for (const key of neededTags) {
      const decision = decisionOf(tagChoices[key]);
      if (decision) decisions[key] = decision;
    }
    return {
      selected_rows: selected.map((row) => row.row_number),
      allow_duplicate_rows: selected.filter((row) => row.status === "duplicate").map((row) => row.row_number),
      tag_decisions: decisions,
      apply_location_suggestions: applyLocations,
    };
  }

  function confirmParts(current: EventImportPreview): string[] | null {
    const { selected, skipped, createdTags } = selection(current);
    if (skipped === 0 && createdTags === 0) return null;
    const parts = [t("importModal.confirm.create", { count: selected.length })];
    if (skipped > 0) parts.push(t("importModal.confirm.skip", { count: skipped }));
    if (createdTags > 0) parts.push(t("importModal.confirm.newTags", { count: createdTags }));
    return parts;
  }

  function tagChoiceLabel(choice: TagChoice): string {
    if (choice === "create") return t("importModal.decisions.create");
    if (choice === "clear") return t("importModal.decisions.clear");
    return t("importModal.decisions.mapTo", { tag: choice.slice(4) });
  }

  function decisionsPanel(current: EventImportPreview): ReactNode {
    const newTags = current.new_tags ?? [];
    const suggestions = current.rows.filter((row) => !row.error && row.location_suggestion).length;
    if (newTags.length === 0 && suggestions === 0) return null;
    const choices: TagChoice[] = ["create", "clear", ...(current.known_tags ?? []).map((tag) => `map:${tag}`)];
    return (
      <fieldset className="tabular-import-mapping">
        <legend className="field-label">{t("importModal.decisions.title")}</legend>
        {newTags.map((tag) => (
          <label key={tag.key} className="event-import-decision-row">
            <span>{t("importModal.decisions.newTag", { tag: tag.value, count: tag.count })}</span>
            <SearchableSelect
              className={!tagChoices[tag.key] ? "mapping-unmapped" : undefined}
              options={choices}
              getId={(choice) => choice}
              getLabel={tagChoiceLabel}
              value={tagChoices[tag.key] ?? null}
              onChange={(choice) => setTagChoices((existing) => ({ ...existing, [tag.key]: choice ?? "" }))}
              nullLabel={t("importModal.decisions.choose")}
            />
          </label>
        ))}
        {suggestions > 0 ? (
          <label className="checkbox-row">
            <input type="checkbox" checked={applyLocations} onChange={(event) => setApplyLocations(event.target.checked)} />
            <span>{t("importModal.decisions.locations", { count: suggestions })}</span>
          </label>
        ) : null}
      </fieldset>
    );
  }

  return { reset, isSelected, toggleRow, setRows, selection, options, confirmParts, decisionsPanel };
}
