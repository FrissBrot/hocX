"use client";

import { useEffect, useMemo, useState } from "react";
import { useTranslations } from "next-intl";

import { LEVEL_KEYS } from "@/components/ui/classification-badge";
import { DateInput } from "@/components/ui/date-input";
import { SearchableSelect } from "@/components/ui/searchable-select";
import { TimeInput } from "@/components/ui/time-input";
import { browserApiFetch } from "@/lib/api/client";

// «Neuer Termin» im Dialog «Termin verknüpfen» (1.17, Design «Neuer Termin – Wird im Kalender
// angelegt und gleich verknüpft»). Sammelt nur die Felder: angelegt wird erst mit dem letzten Knopf
// «Erstellen und verknüpfen» (ein Aufruf, kein verwaister Termin bei Abbruch). Teil des per import()
// nachgeladenen Dialogs (Budget der Protokollseite), nur bestehende Klassen (kein neues CSS).

export type NewEventDraft = {
  title: string;
  event_date: string;
  tag: string;
  start_time: string;
  end_time: string;
  location: string;
  classification: number | null;
};

export type NewEventDefaults = {
  classification_default: number;
  classification_selectable: number[];
  protocol_level: number;
};

type TagEntry = { attendance?: boolean };

export function blankNewEvent(title: string): NewEventDraft {
  return { title, event_date: "", tag: "", start_time: "", end_time: "", location: "", classification: null };
}

export function newEventReady(draft: NewEventDraft): boolean {
  return Boolean(draft.title.trim() && /^\d{4}-\d{2}-\d{2}$/.test(draft.event_date));
}

/** Body für POST …/blocks (new_event): leere Felder weglassen, Stufe nur wenn gewählt. */
export function newEventPayload(draft: NewEventDraft): Record<string, unknown> {
  return {
    title: draft.title.trim(),
    event_date: draft.event_date,
    ...(draft.tag.trim() ? { tag: draft.tag.trim() } : {}),
    ...(draft.start_time ? { start_time: draft.start_time } : {}),
    ...(draft.end_time ? { end_time: draft.end_time } : {}),
    ...(draft.location.trim() ? { location: draft.location.trim() } : {}),
    ...(draft.classification !== null ? { classification: draft.classification } : {}),
  };
}

export function useNewEventDefaults(elementId: string) {
  const [defaults, setDefaults] = useState<NewEventDefaults | null>(null);
  const [tagConfig, setTagConfig] = useState<Record<string, TagEntry>>({});
  useEffect(() => {
    let cancelled = false;
    // Nur lesend; dieselben Prüfungen wie das Anlegen (meetings.edit, Protokoll offen)
    browserApiFetch<NewEventDefaults>(`/api/protocol-elements/${elementId}/new-event-defaults`)
      .then((data) => { if (!cancelled && data) setDefaults(data); })
      .catch(() => {});
    browserApiFetch<Record<string, TagEntry>>("/api/tag-config")
      .then((data) => { if (!cancelled && data && typeof data === "object") setTagConfig(data); })
      .catch(() => {});
    return () => { cancelled = true; };
  }, [elementId]);
  return { defaults, tagConfig };
}

type Props = {
  draft: NewEventDraft;
  onChange: (patch: Partial<NewEventDraft>) => void;
  defaults: NewEventDefaults | null;
  tagConfig: Record<string, TagEntry>;
  knownTags: string[];
};

export function NewEventForm({ draft, onChange, defaults, tagConfig, knownTags }: Props) {
  const t = useTranslations("protocols.editor.blocks.link.newEvent");
  const tLevel = useTranslations("common.classification");
  const suggestions = useMemo(
    () => Array.from(new Set([...Object.keys(tagConfig), ...knownTags])).filter(Boolean).sort((a, b) => a.localeCompare(b)),
    [tagConfig, knownTags],
  );
  const level = draft.classification ?? defaults?.classification_default ?? 1;
  const selectable = defaults?.classification_selectable ?? [];
  const highest = selectable.length ? Math.max(...selectable) : null;
  const cappedByClearance = defaults !== null && highest !== null && highest < defaults.protocol_level;
  const tag = draft.tag.trim();
  const attendance = tag ? Boolean(tagConfig[tag]?.attendance) : false;

  return (
    <div className="grid">
      <label className="field-stack">
        <span className="field-label">{t("title")} *</span>
        <input value={draft.title} onChange={(e) => onChange({ title: e.target.value })} required autoFocus maxLength={500} />
      </label>
      <div className="two-col">
        <div className="field-stack">
          <span className="field-label">{t("date")} *</span>
          <DateInput value={draft.event_date} onChange={(value) => onChange({ event_date: value })} aria-label={t("date")} required />
        </div>
        <div className="field-stack">
          <span className="field-label">{t("tag")}</span>
          {/* Bestehende Tags (Design «Tag»); neue Tags entstehen im Kalender */}
          <SearchableSelect<string, string>
            options={suggestions}
            getId={(tag) => tag}
            getLabel={(tag) => tag}
            value={draft.tag || null}
            onChange={(tag) => onChange({ tag: tag ?? "" })}
            nullLabel={t("noTag")}
            placeholder={t("tagPlaceholder")}
            triggerProps={{ "aria-label": t("tag") }}
          />
        </div>
      </div>
      <div className="three-col">
        <div className="field-stack">
          <span className="field-label">{t("start")}</span>
          <TimeInput value={draft.start_time} onChange={(value) => onChange({ start_time: value })} aria-label={t("start")} />
        </div>
        <div className="field-stack">
          <span className="field-label">{t("end")}</span>
          <TimeInput value={draft.end_time} onChange={(value) => onChange({ end_time: value })} aria-label={t("end")} />
        </div>
        <label className="field-stack">
          <span className="field-label">{t("location")}</span>
          <input value={draft.location} onChange={(e) => onChange({ location: e.target.value })} maxLength={500} />
        </label>
      </div>
      {selectable.length ? (
        <fieldset className="field-stack fieldset-plain">
          <legend className="field-label">{t("level")}</legend>
          {selectable.map((value) => (
            <label key={value} className="checkbox-row">
              <input type="radio" name="new-event-level" checked={level === value} onChange={() => onChange({ classification: value })} />
              <span>{tLevel(LEVEL_KEYS[value])}</span>
            </label>
          ))}
          <span className="field-help">
            {cappedByClearance ? t("levelCapped", { level: tLevel(LEVEL_KEYS[defaults.protocol_level]) }) : t("levelHint")}
          </span>
        </fieldset>
      ) : null}
      <p className="field-help">
        {tag ? t(attendance ? "attendanceOn" : "attendanceOff", { tag }) : t("attendanceNoTag")}{" "}
        <a href="/events" target="_blank" rel="noopener noreferrer">{t("allFields")}</a>
      </p>
    </div>
  );
}
