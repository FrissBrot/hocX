"use client";

import { useCallback, useEffect, useState } from "react";
import { useTranslations } from "next-intl";

import { SearchableSelect } from "@/components/ui/searchable-select";
import { browserApiFetch } from "@/lib/api/client";
import type { FinanceTaskPackageOption } from "@/types/api";

/** Höchstens so viele Treffer je Suche (Backend: TASK_PACKAGE_OPTION_LIMIT). */
const TASK_PACKAGE_PICKER_LIMIT = 30;

/** Beschriftung eines Aufgabenpakets (nur Name; Aufgabenpakete haben kein Datum). */
export function taskPackageOptionLabel(option: Pick<FinanceTaskPackageOption, "name">): string {
  return option.name;
}

/**
 * Aufgabenpaket-Auswahl als Kostenstelle an einer Buchung (1.18, Paket 3b): Remote-Suche über
 * /api/finance/task-package-options, das nur Aufgabenpakete liefert, die die Person sehen darf
 * (Modulrecht templates.manage). Aufgabenpaket-Namen sind keine Personendaten; der Suchbegriff geht
 * als `q` in die URL. Orthogonal zum Termin (EventPicker).
 */
export function TaskPackagePicker({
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
  selected?: FinanceTaskPackageOption | null;
  onChange: (option: FinanceTaskPackageOption | null) => void;
  nullLabel: string;
  labelledBy?: string;
  /** Zugänglicher Name ohne sichtbare Beschriftung (kompakte Zeile im Journal) */
  ariaLabel?: string;
  id?: string;
}) {
  const t = useTranslations("finances");
  const [selected, setSelected] = useState<FinanceTaskPackageOption | null>(initialSelected ?? null);

  useEffect(() => {
    if (!value) setSelected(null);
    else if (initialSelected && initialSelected.id === value) setSelected(initialSelected);
  }, [value, initialSelected]);

  const loadOptions = useCallback(async (query: string, signal: AbortSignal) => {
    const params = new URLSearchParams({ limit: String(TASK_PACKAGE_PICKER_LIMIT) });
    if (query) params.set("q", query);
    return (await browserApiFetch<FinanceTaskPackageOption[]>(`/api/finance/task-package-options?${params.toString()}`, { signal })) ?? [];
  }, []);

  return (
    <SearchableSelect<FinanceTaskPackageOption, string>
      options={[]}
      loadOptions={loadOptions}
      selectedOption={selected}
      getId={(option) => option.id}
      getLabel={(option) => (option.is_active ? taskPackageOptionLabel(option) : t("taskPackages.inactiveOption", { label: taskPackageOptionLabel(option) }))}
      value={value}
      onChange={(option) => {
        setSelected(option);
        onChange(option);
      }}
      nullLabel={nullLabel}
      placeholder={nullLabel}
      searchPlaceholder={t("taskPackages.searchPlaceholder")}
      emptyLabel={t("taskPackages.noMatches")}
      triggerProps={{ ...(labelledBy ? { "aria-labelledby": labelledBy } : {}), ...(ariaLabel ? { "aria-label": ariaLabel } : {}), ...(id ? { id } : {}) }}
    />
  );
}

/**
 * Vorbelegung mit einem bekannten Aufgabenpaket: lädt die Beschriftung über
 * /api/finance/task-package-options?task_package_id=…; nicht sichtbar oder unbekannt = keine
 * Vorbelegung.
 */
export function usePresetTaskPackage(taskPackageId: string | null | undefined): FinanceTaskPackageOption | null {
  const [preset, setPreset] = useState<FinanceTaskPackageOption | null>(null);
  useEffect(() => {
    if (!taskPackageId) {
      setPreset(null);
      return;
    }
    const controller = new AbortController();
    browserApiFetch<FinanceTaskPackageOption[]>(`/api/finance/task-package-options?task_package_id=${encodeURIComponent(taskPackageId)}`, { signal: controller.signal })
      .then((options) => setPreset(options?.[0] ?? null))
      .catch(() => setPreset(null));
    return () => controller.abort();
  }, [taskPackageId]);
  return preset;
}
