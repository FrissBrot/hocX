"use client";

import { ReactNode, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useTranslations } from "next-intl";

/**
 * Auswahlspalte für Tabellen im Plattform-Admin (Sammelaktionen, 1.10, Plan Admin-Panel §6.1).
 *
 * Tastaturvertrag (design/KEYBOARD_ACCESSIBILITY.md): echte Checkboxen - Tab erreicht sie, Leertaste
 * schaltet um. Die Kopf-Checkbox wählt «alle auf dieser Seite» (gemischt = teilweise gewählt). Die
 * Auswahl bleibt beim Blättern erhalten und ist auf `max` Einträge begrenzt (Backend: höchstens 100
 * IDs je Aktion). Die Aktionsleiste erscheint erst mit einer Auswahl und kündigt die Anzahl an.
 */

export const MAX_BULK_SELECTION = 100;

export type RowSelection = {
  ids: string[];
  count: number;
  max: number;
  isSelected: (id: string) => boolean;
  toggle: (id: string, checked: boolean) => void;
  setMany: (ids: string[], checked: boolean) => void;
  clear: () => void;
};

export function useRowSelection(max: number = MAX_BULK_SELECTION): RowSelection {
  const [selected, setSelected] = useState<string[]>([]);
  const toggle = useCallback(
    (id: string, checked: boolean) =>
      setSelected((current) => {
        if (!checked) return current.filter((value) => value !== id);
        if (current.includes(id) || current.length >= max) return current;
        return [...current, id];
      }),
    [max],
  );
  const setMany = useCallback(
    (ids: string[], checked: boolean) =>
      setSelected((current) => {
        if (!checked) return current.filter((value) => !ids.includes(value));
        const next = [...current];
        for (const id of ids) {
          if (next.length >= max) break;
          if (!next.includes(id)) next.push(id);
        }
        return next;
      }),
    [max],
  );
  const clear = useCallback(() => setSelected([]), []);
  return useMemo(
    () => ({ ids: selected, count: selected.length, max, isSelected: (id: string) => selected.includes(id), toggle, setMany, clear }),
    [selected, max, toggle, setMany, clear],
  );
}

/** Kopf-Checkbox «alle auf dieser Seite» (gemischt, wenn nur ein Teil gewählt ist). */
export function SelectPageCheckbox({ pageIds, selection }: { pageIds: string[]; selection: RowSelection }) {
  const t = useTranslations("admin.bulk");
  const ref = useRef<HTMLInputElement | null>(null);
  const chosen = pageIds.filter((id) => selection.isSelected(id)).length;
  const all = pageIds.length > 0 && chosen === pageIds.length;
  useEffect(() => {
    if (ref.current) ref.current.indeterminate = chosen > 0 && !all;
  }, [chosen, all]);
  return (
    <input
      ref={ref}
      type="checkbox"
      className="admin-bulk-checkbox"
      aria-label={t("selectPage")}
      checked={all}
      disabled={pageIds.length === 0}
      onChange={(event) => selection.setMany(pageIds, event.target.checked)}
    />
  );
}

/** Checkbox einer Zeile; `label` nennt den Eintrag (z. B. Mandantenname) für Screenreader. */
export function SelectRowCheckbox({ id, label, selection }: { id: string; label: string; selection: RowSelection }) {
  const t = useTranslations("admin.bulk");
  const checked = selection.isSelected(id);
  const full = !checked && selection.count === selection.max;
  return (
    <input
      type="checkbox"
      className="admin-bulk-checkbox"
      aria-label={t("selectRow", { name: label })}
      checked={checked}
      disabled={full}
      title={full ? t("limitReached", { max: selection.max }) : undefined}
      onClick={(event) => event.stopPropagation()}
      onChange={(event) => selection.toggle(id, event.target.checked)}
    />
  );
}

/** Leiste mit Anzahl und Aktionen; erscheint nur mit einer Auswahl. */
export function BulkActionBar({ selection, children }: { selection: RowSelection; children: ReactNode }) {
  const t = useTranslations("admin.bulk");
  if (selection.count === 0) return null;
  const full = selection.count === selection.max;
  return (
    <section className="admin-bulk-bar" aria-label={t("barLabel")}>
      <span className="admin-bulk-count" role="status" aria-live="polite">
        {t("selected", { count: selection.count })}
        {full ? <span className="muted admin-bulk-limit">{t("limitReached", { max: selection.max })}</span> : null}
      </span>
      <div className="admin-bulk-actions">
        {children}
        <button type="button" className="button-ghost" onClick={selection.clear}>
          {t("clear")}
        </button>
      </div>
    </section>
  );
}

/** Ergebnisliste nach einer Sammelaktion: je Eintrag ok / unverändert / nicht gefunden / Fehler. */
export function BulkResultList({ items }: { items: { id: string; name: string | null; outcome: string; detail?: string | null }[] }) {
  const t = useTranslations("admin.bulk");
  const problems = items.filter((item) => item.outcome !== "ok");
  if (problems.length === 0) return null;
  return (
    <ul className="admin-bulk-results">
      {problems.map((item) => (
        <li key={item.id}>
          <strong>{item.name ?? t("unknownEntry")}</strong>: {t(`outcome.${item.outcome}`)}
          {item.detail && item.outcome === "error" ? <span className="muted"> ({item.detail})</span> : null}
        </li>
      ))}
    </ul>
  );
}
