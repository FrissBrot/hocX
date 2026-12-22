"use client";

import { useCallback, useEffect, useState } from "react";
import { useTranslations } from "next-intl";

import { SearchableSelect } from "@/components/ui/searchable-select";
import { browserApiFetch } from "@/lib/api/client";
import type { FinanceProjectOption } from "@/types/api";

/** Höchstens so viele Treffer je Suche (Backend: PROJECT_OPTION_LIMIT). */
const PROJECT_PICKER_LIMIT = 30;

/** Beschriftung eines Projekts: Nummer und Titel («12 · Sommerlager»). */
export function projectOptionLabel(option: Pick<FinanceProjectOption, "number" | "title">): string {
  return option.number ? `${option.number} · ${option.title}` : option.title;
}

/**
 * Projekt-Auswahl als Kostenstelle an einer Buchung (1.19 P3): Remote-Suche über
 * /api/finance/project-options, das nur sichtbare, nicht beendete Projekte liefert (projects.read,
 * Kreis und Stufe, Feature projects). Der Suchbegriff (Titel oder Nummer) geht als `q` in die URL.
 * Unabhängig von Termin und Aufgabenpaket: gespeichert wird nur, was hier gewählt ist.
 */
export function ProjectPicker({
  value,
  selected: initialSelected,
  onChange,
  nullLabel,
  labelledBy,
  ariaLabel,
  id,
}: {
  value: string | null;
  /** Beschriftung der aktuellen Auswahl, solange sie nicht unter den Treffern ist */
  selected?: FinanceProjectOption | null;
  onChange: (option: FinanceProjectOption | null) => void;
  nullLabel: string;
  labelledBy?: string;
  /** Zugänglicher Name ohne sichtbare Beschriftung (kompakte Zeile im Journal) */
  ariaLabel?: string;
  id?: string;
}) {
  const t = useTranslations("finances");
  const [selected, setSelected] = useState<FinanceProjectOption | null>(initialSelected ?? null);

  useEffect(() => {
    if (!value) setSelected(null);
    else if (initialSelected && initialSelected.id === value) setSelected(initialSelected);
  }, [value, initialSelected]);

  const loadOptions = useCallback(async (query: string, signal: AbortSignal) => {
    const params = new URLSearchParams({ limit: String(PROJECT_PICKER_LIMIT) });
    if (query) params.set("q", query);
    return (await browserApiFetch<FinanceProjectOption[]>(`/api/finance/project-options?${params.toString()}`, { signal })) ?? [];
  }, []);

  return (
    <SearchableSelect<FinanceProjectOption, string>
      options={[]}
      loadOptions={loadOptions}
      selectedOption={selected}
      getId={(option) => option.id}
      getLabel={(option) => projectOptionLabel(option)}
      value={value}
      onChange={(option) => {
        setSelected(option);
        onChange(option);
      }}
      nullLabel={nullLabel}
      placeholder={nullLabel}
      searchPlaceholder={t("projects.searchPlaceholder")}
      emptyLabel={t("projects.noMatches")}
      triggerProps={{ ...(labelledBy ? { "aria-labelledby": labelledBy } : {}), ...(ariaLabel ? { "aria-label": ariaLabel } : {}), ...(id ? { id } : {}) }}
    />
  );
}

/**
 * Vorschlag aus dem Termin: lädt die Beschriftung über /api/finance/project-options?project_id=…;
 * nicht sichtbar oder unbekannt = kein Vorschlag.
 */
export async function loadProjectOption(projectId: string, signal?: AbortSignal): Promise<FinanceProjectOption | null> {
  const options = await browserApiFetch<FinanceProjectOption[]>(`/api/finance/project-options?project_id=${encodeURIComponent(projectId)}`, { signal });
  return options?.[0] ?? null;
}
