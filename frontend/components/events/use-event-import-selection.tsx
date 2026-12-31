"use client";

import "@/app/styles/event-import.css";
import { ReactNode, useCallback, useState } from "react";
import { useTranslations } from "next-intl";

import { SearchableSelect } from "@/components/ui/searchable-select";
import { SegmentedControl } from "@/components/ui/segmented-control";
import { StatusBanner } from "@/components/ui/status-banner";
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

  /** Zeilen der Rückfrage vor dem Anlegen (Design 1.19 Nr. 121): je Zeile eine Folge, zuletzt der Hinweis
   * auf «Rückgängig». `null`, wenn nichts ausgelassen und kein Tag angelegt wird. */
  function confirmParts(current: EventImportPreview): string[] | null {
    const { selected, skipped, neededTags, createdTags } = selection(current);
    if (skipped === 0 && createdTags === 0) return null;
    const parts = [t("importModal.confirm.create", { count: selected.length })];
    if (skipped > 0) parts.push(t("importModal.confirm.skip", { count: skipped }));
    if (createdTags > 0) {
      const names = (current.new_tags ?? []).filter((tag) => neededTags.has(tag.key) && tagChoices[tag.key] === "create").map((tag) => tag.value);
      parts.push(t("importModal.confirm.newTagsNamed", { count: createdTags, tags: names.join(", ") }));
    }
    parts.push(t("importModal.confirm.undoHint"));
    return parts;
  }

  function decisionsPanel(current: EventImportPreview): ReactNode {
    const newTags = current.new_tags ?? [];
    const suggestionRows = current.rows.filter((row) => !row.error && row.location_suggestion);
    const pairs = [...new Map(suggestionRows.map((row) => [`${row.location ?? ""}|${row.location_suggestion}`, row])).values()];
    const { neededTags } = selection(current);
    const open = newTags.filter((tag) => neededTags.has(tag.key) && !decisionOf(tagChoices[tag.key]));
    if (newTags.length === 0 && suggestionRows.length === 0) return null;
    const knownTags = current.known_tags ?? [];
    return (
      <>
        {open.length > 0 ? (
          <StatusBanner tone="warning" message={t("importModal.decisions.missing", { count: open.length, tag: open[0].value })} />
        ) : null}
        <fieldset className="tabular-import-mapping event-import-decisions">
          <legend className="field-label">{t("importModal.decisions.title")}</legend>
          {newTags.map((tag) => {
            const choice = tagChoices[tag.key] ?? "";
            const labelId = `event-import-tag-${tag.key}`;
            return (
              <div key={tag.key} className="event-import-decision-row">
                <span id={labelId}>{t("importModal.decisions.newTag", { tag: tag.value, count: tag.count })}</span>
                <div className="event-import-decision-choices">
                  <SegmentedControl
                    aria-labelledby={labelId}
                    value={choice === "create" || choice === "clear" ? choice : "map"}
                    onChange={(value) => value !== "map" && setTagChoices((existing) => ({ ...existing, [tag.key]: value }))}
                    options={[
                      { value: "create", label: t("importModal.decisions.create") },
                      { value: "clear", label: t("importModal.decisions.clear") },
                      ...(knownTags.length === 0 ? [] : [{ value: "map" as const, label: t("importModal.decisions.mapShort") }]),
                    ]}
                  />
                  {knownTags.length > 0 ? (
                    <SearchableSelect
                      className={!decisionOf(choice) ? "mapping-unmapped" : undefined}
                      triggerProps={{ "aria-label": t("importModal.decisions.mapAria", { tag: tag.value }) }}
                      options={knownTags}
                      getId={(known) => known}
                      getLabel={(known) => t("importModal.decisions.mapTo", { tag: known })}
                      value={choice.startsWith("map:") ? choice.slice(4) : null}
                      onChange={(known) => setTagChoices((existing) => ({ ...existing, [tag.key]: known ? `map:${known}` : "" }))}
                      nullLabel={t("importModal.decisions.mapChoose")}
                    />
                  ) : null}
                </div>
              </div>
            );
          })}
          {suggestionRows.length > 0 ? (
            <div className="event-import-decision-row">
              <span id="event-import-locations">
                {pairs.length === 1
                  ? t("importModal.decisions.location", { location: pairs[0].location ?? "", suggestion: pairs[0].location_suggestion ?? "" })
                  : t("importModal.decisions.locations", { count: suggestionRows.length })}
              </span>
              <SegmentedControl
                aria-labelledby="event-import-locations"
                value={applyLocations ? "apply" : "keep"}
                onChange={(value) => setApplyLocations(value === "apply")}
                options={[
                  {
                    value: "apply",
                    label: pairs.length === 1 ? t("importModal.decisions.useSuggestion", { suggestion: pairs[0].location_suggestion ?? "" }) : t("importModal.decisions.useSuggestions"),
                  },
                  { value: "keep", label: t("importModal.decisions.keep") },
                ]}
              />
            </div>
          ) : null}
        </fieldset>
      </>
    );
  }

  return { reset, isSelected, toggleRow, setRows, selection, options, confirmParts, decisionsPanel };
}
