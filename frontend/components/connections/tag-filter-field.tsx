"use client";

import { useEffect, useRef, useState } from "react";
import { useTranslations } from "next-intl";

import { SearchableMultiSelect } from "@/components/ui/searchable-select";

/**
 * Tag-Filter für Kalender-Abo und Erinnerungen-Liste (1.9): Auswahl aus den Tags, die es im Verein
 * gibt (Vorschläge vom Backend), Wirkung «mindestens einer der Tags», leer = alles. Darunter die
 * gewählten Tags als Chips (Entfernen-Knopf je Tag, Tab-Halt) und die Vorschau «x passen».
 *
 * `preview` lädt die Anzahl für eine Auswahl; Aufrufe werden kurz entprellt und veraltete Antworten
 * verworfen.
 */
export function TagFilterField({
  label,
  options,
  value,
  onChange,
  preview,
  previewKind,
  disabled = false,
}: {
  label: string;
  options: string[];
  value: string[];
  onChange: (next: string[]) => void;
  preview?: (tags: string[]) => Promise<number>;
  /** Text der Vorschau: Termine oder Pendenzen */
  previewKind: "events" | "todos";
  disabled?: boolean;
}) {
  const t = useTranslations("connections.tags");
  const [count, setCount] = useState<number | null>(null);
  const request = useRef(0);
  const key = value.join("\u0000");

  useEffect(() => {
    if (!preview) return;
    const id = ++request.current;
    const timer = setTimeout(() => {
      preview(value)
        .then((next) => {
          if (request.current === id) setCount(next);
        })
        .catch(() => {
          if (request.current === id) setCount(null);
        });
    }, 250);
    return () => clearTimeout(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps -- key fasst value zusammen
  }, [key, preview]);

  // Gespeicherte Tags, die es nicht mehr gibt, bleiben wählbar (sonst verschwänden sie still)
  const all = Array.from(new Set([...options, ...value])).sort((a, b) => a.localeCompare(b));

  function remove(tag: string) {
    onChange(value.filter((item) => item !== tag));
  }

  return (
    <div className="field-stack connections-tags">
      <span className="field-label" id={`${previewKind}-tags-label`}>{label}</span>
      <SearchableMultiSelect<string, string>
        options={all}
        getId={(tag) => tag}
        getLabel={(tag) => tag}
        values={value}
        onChange={onChange}
        emptySelectionLabel={t("none")}
        searchPlaceholder={t("search")}
        emptyLabel={all.length === 0 ? t("noTags") : t("noMatch")}
        disabled={disabled}
        triggerProps={{ "aria-labelledby": `${previewKind}-tags-label` }}
      />
      {value.length > 0 ? (
        <ul className="connections-tag-chips" aria-label={t("selected")}>
          {value.map((tag) => (
            <li key={tag} className="tag-chip">
              <span>{tag}</span>
              <button type="button" className="tag-chip-remove" aria-label={t("remove", { tag })} disabled={disabled} onClick={() => remove(tag)}>
                ×
              </button>
            </li>
          ))}
        </ul>
      ) : null}
      <span className="field-help">{value.length > 0 ? t("helpAny") : t("helpAll")}</span>
      {preview ? (
        <span className="connections-tag-preview" role="status" aria-live="polite">
          {count === null ? "" : t(`preview.${previewKind}`, { count })}
        </span>
      ) : null}
    </div>
  );
}
