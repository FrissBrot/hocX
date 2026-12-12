"use client";

import { useCallback, useEffect, useState } from "react";
import { useTranslations } from "next-intl";

import { SearchableSelect } from "@/components/ui/searchable-select";
import { browserApiFetch } from "@/lib/api/client";
import { formatDate } from "@/lib/utils/format";
import type { FinanceEventOption } from "@/types/api";

/** Höchstens so viele Treffer je Suche (Backend: EVENT_OPTION_LIMIT). */
const EVENT_PICKER_LIMIT = 30;

/** Beschriftung «Titel · Datum» (bei mehrtägigen Terminen «von – bis»). */
export function eventOptionLabel(option: Pick<FinanceEventOption, "title" | "event_date" | "event_end_date">): string {
  if (!option.event_date) return option.title;
  const range = option.event_end_date && option.event_end_date !== option.event_date
    ? `${formatDate(option.event_date)} – ${formatDate(option.event_end_date)}`
    : formatDate(option.event_date);
  return `${option.title} · ${range}`;
}

/**
 * Termin-Auswahl an einer Buchung und im Filter der Kasse (1.16): Remote-Suche über
 * /api/finance/event-options, das nur Termine liefert, die die Person sehen darf. Termintitel sind
 * keine Personendaten; der Suchbegriff geht als `q` in die URL.
 */
export function EventPicker({
  value,
  selected: initialSelected,
  onChange,
  nullLabel,
  labelledBy,
  id,
}: {
  value: string | null;
  /** Beschriftung der aktuellen Auswahl, solange sie nicht unter den Treffern ist */
  selected?: FinanceEventOption | null;
  onChange: (option: FinanceEventOption | null) => void;
  nullLabel: string;
  labelledBy?: string;
  id?: string;
}) {
  const t = useTranslations("finances");
  const [selected, setSelected] = useState<FinanceEventOption | null>(initialSelected ?? null);

  useEffect(() => {
    if (!value) setSelected(null);
    else if (initialSelected && initialSelected.id === value) setSelected(initialSelected);
  }, [value, initialSelected]);

  const loadOptions = useCallback(async (query: string, signal: AbortSignal) => {
    const params = new URLSearchParams({ limit: String(EVENT_PICKER_LIMIT) });
    if (query) params.set("q", query);
    return (await browserApiFetch<FinanceEventOption[]>(`/api/finance/event-options?${params.toString()}`, { signal })) ?? [];
  }, []);

  return (
    <SearchableSelect<FinanceEventOption, string>
      options={[]}
      loadOptions={loadOptions}
      selectedOption={selected}
      getId={(option) => option.id}
      getLabel={(option) => (option.is_cancelled ? t("events.cancelledOption", { label: eventOptionLabel(option) }) : eventOptionLabel(option))}
      value={value}
      onChange={(option) => {
        setSelected(option);
        onChange(option);
      }}
      nullLabel={nullLabel}
      placeholder={nullLabel}
      searchPlaceholder={t("events.searchPlaceholder")}
      emptyLabel={t("events.noMatches")}
      triggerProps={{ ...(labelledBy ? { "aria-labelledby": labelledBy } : {}), ...(id ? { id } : {}) }}
    />
  );
}
