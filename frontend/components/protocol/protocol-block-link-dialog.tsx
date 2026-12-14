"use client";

import { useEffect, useMemo, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { LoadState } from "@/components/ui/load-state";
import { Modal } from "@/components/ui/modal";
import { SearchInput } from "@/components/ui/search-input";
import { browserApiFetch } from "@/lib/api/client";
import { useEventFieldConfig } from "@/lib/hooks/use-event-field-config";
import type { EventLinkField } from "@/lib/protocol/block-kind";
import { EVENT_LINK_DEFAULT_FIELDS, EVENT_LINK_FIELDS, matchesAgendaTitle } from "@/lib/protocol/event-link-fields";
import { formatDateTileParts, formatShortWeekdayDate } from "@/lib/utils/format";
import { formatTimeValue } from "@/lib/utils/time";
import type { EventSummary, StructuredListDefinition } from "@/types/api";

// «Termin verknüpfen» und «Liste anzeigen» (Blöcke im Protokoll-Editor, Teil 2). Nachgeladen per
// import() (Budget der Protokollseite). Termine kommen vom Server schon gefiltert: nur sichtbare
// Termine bis zur Stufe des Protokolls (K6, GET /protocol-elements/{id}/linkable-events).

type EventProps = {
  mode: "event";
  elementId: string;
  agendaTitle: string;
  /** Nur den Termin wechseln (Einstellungen «Wechseln»): ohne Schritt 2 */
  pickOnly?: boolean;
  onClose: () => void;
  onLinkEvent: (event: EventSummary, fields: EventLinkField[] | null) => Promise<boolean>;
};

type ListProps = {
  mode: "list";
  lists: StructuredListDefinition[];
  onClose: () => void;
  onPickList: (listId: string) => Promise<boolean>;
};

export function ProtocolBlockLinkDialog(props: EventProps | ListProps) {
  return props.mode === "event" ? <EventLinkDialog {...props} /> : <ListPickDialog {...props} />;
}

function EventLinkDialog({ elementId, agendaTitle, pickOnly = false, onClose, onLinkEvent }: EventProps) {
  const t = useTranslations("protocols.editor.blocks.link");
  const tFields = useTranslations("templates.elementEditor");
  const locale = useLocale();
  const fieldConfig = useEventFieldConfig();
  const [query, setQuery] = useState("");
  const [events, setEvents] = useState<EventSummary[] | null>(null);
  const [failed, setFailed] = useState(false);
  const [reload, setReload] = useState(0);
  const [chosen, setChosen] = useState<EventSummary | null>(null);
  const [fields, setFields] = useState<Set<string>>(() => new Set(EVENT_LINK_DEFAULT_FIELDS));
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let cancelled = false;
    setFailed(false);
    const timer = window.setTimeout(() => {
      const params = new URLSearchParams();
      if (query.trim()) params.set("search", query.trim());
      browserApiFetch<EventSummary[]>(`/api/protocol-elements/${elementId}/linkable-events?${params.toString()}`)
        .then((rows) => { if (!cancelled) setEvents(rows ?? []); })
        .catch(() => { if (!cancelled) setFailed(true); });
    }, query ? 250 : 0);
    return () => { cancelled = true; window.clearTimeout(timer); };
  }, [elementId, query, reload]);

  const matching = useMemo(() => (events ?? []).filter((event) => !query && matchesAgendaTitle(agendaTitle, event)), [events, agendaTitle, query]);
  const others = useMemo(() => (events ?? []).filter((event) => !matching.includes(event)), [events, matching]);
  const visibleFields = EVENT_LINK_FIELDS.filter((field) => !fieldConfig.hidden(field));
  const fieldLabel = (field: string) => fieldConfig.label(field, tFields(`eventField.${field}`));

  async function pick(event: EventSummary) {
    if (!pickOnly) {
      setChosen(event);
      return;
    }
    setBusy(true);
    const ok = await onLinkEvent(event, null);
    setBusy(false);
    if (ok) onClose();
  }

  async function link() {
    if (!chosen) return;
    setBusy(true);
    const ordered = visibleFields.filter((field) => fields.has(field)).map((field) => ({ field, label: "", enabled: true }));
    const ok = await onLinkEvent(chosen, ordered);
    setBusy(false);
    if (ok) onClose();
  }

  function eventRow(event: EventSummary, hint?: string) {
    const tile = formatDateTileParts(event.event_date, locale);
    const time = formatTimeValue(event.start_time);
    const meta = [time ? `${tile.weekday} ${time}` : tile.weekday, event.location, event.tag].filter(Boolean).join(" · ");
    return (
      <li key={event.id}>
        <button type="button" className="protocol-link-option" disabled={busy} onClick={() => void pick(event)}>
          <span className="protocol-link-date num" aria-hidden="true">
            <strong>{tile.day}</strong>
            <span>{tile.month}</span>
          </span>
          <span className="protocol-link-text">
            <strong>{event.title}</strong>
            <span className="muted">{meta}</span>
          </span>
          {hint ? <span className="protocol-link-hint">{hint}</span> : null}
        </button>
      </li>
    );
  }

  if (chosen) {
    return (
      <Modal
        open
        onClose={onClose}
        title={t("eventTitle")}
        description={t("stepFields")}
        footer={
          <div className="modal-actions">
            <button type="button" className="button-ghost" onClick={() => setChosen(null)}>{t("back")}</button>
            <button type="button" className="button-primary" disabled={busy || fields.size === 0} onClick={() => void link()}>{t("link")}</button>
          </div>
        }
      >
        <div className="grid">
          <div className="protocol-link-chosen">
            <span className="protocol-link-text">
              <strong>{chosen.title}</strong>
              <span className="muted">{[formatShortWeekdayDate(chosen.event_date, locale), chosen.location].filter(Boolean).join(" · ")}</span>
            </span>
            <button type="button" className="button-secondary" onClick={() => setChosen(null)}>{t("change")}</button>
          </div>
          <fieldset className="protocol-block-settings-group">
            <legend className="field-label">{t("fieldsLegend")}</legend>
            <div className="protocol-link-fields">
              {visibleFields.map((field) => (
                <label className="checkbox-row" key={field}>
                  <input
                    type="checkbox"
                    checked={fields.has(field)}
                    onChange={(e) => setFields((current) => {
                      const next = new Set(current);
                      if (e.target.checked) next.add(field);
                      else next.delete(field);
                      return next;
                    })}
                  />
                  <span>{fieldLabel(field)}</span>
                </label>
              ))}
            </div>
          </fieldset>
          <p className="field-help">{t("writesEvent")}</p>
        </div>
      </Modal>
    );
  }

  return (
    <Modal open onClose={onClose} title={t("eventTitle")} description={pickOnly ? t("stepPickOnly") : t("stepEvent")}>
      <div className="grid">
        <SearchInput value={query} onChange={setQuery} placeholder={t("search")} autoFocus />
        {failed ? (
          <LoadState failed onRetry={() => setReload((value) => value + 1)} />
        ) : events === null ? (
          <LoadState failed={false} onRetry={() => setReload((value) => value + 1)} />
        ) : events.length === 0 ? (
          <p className="muted">{query ? t("noMatch") : t("noEvents")}</p>
        ) : (
          <>
            {matching.length ? (
              <section className="protocol-link-group" aria-label={t("matching")}>
                <h3 className="field-label">{t("matching")}</h3>
                <ul className="protocol-link-list">{matching.map((event) => eventRow(event, t("matchesTitle")))}</ul>
              </section>
            ) : null}
            <section className="protocol-link-group" aria-label={query ? t("results") : t("upcoming")}>
              <h3 className="field-label">{query ? t("results") : t("upcoming")}</h3>
              <ul className="protocol-link-list">{others.map((event) => eventRow(event))}</ul>
            </section>
          </>
        )}
        <p className="field-help">
          {t("newEventHint")} <a href="/events">{t("openCalendar")}</a>
        </p>
      </div>
    </Modal>
  );
}

function ListPickDialog({ lists, onClose, onPickList }: ListProps) {
  const t = useTranslations("protocols.editor.blocks.link");
  const [query, setQuery] = useState("");
  const [busy, setBusy] = useState(false);
  const needle = query.trim().toLowerCase();
  const visible = lists.filter((list) => list.is_active !== false && (!needle || list.name.toLowerCase().includes(needle)));

  async function pick(list: StructuredListDefinition) {
    setBusy(true);
    const ok = await onPickList(list.id);
    setBusy(false);
    if (ok) onClose();
  }

  return (
    <Modal open onClose={onClose} title={t("listTitle")} description={t("listQuestion")}>
      <div className="grid">
        {lists.length > 6 ? <SearchInput value={query} onChange={setQuery} placeholder={t("searchLists")} autoFocus /> : null}
        {visible.length === 0 ? <p className="muted">{lists.length ? t("noMatch") : t("noLists")}</p> : (
          <ul className="protocol-link-list">
            {visible.map((list) => (
              <li key={list.id}>
                <button type="button" className="protocol-link-option" disabled={busy} onClick={() => void pick(list)}>
                  <span className="protocol-link-text">
                    <strong>{list.name}</strong>
                    <span className="muted">
                      {t("listMeta", { columns: list.columns.length })}
                      {list.responsible_column_id ? ` · ${t("listWithPeople")}` : ""}
                    </span>
                  </span>
                </button>
              </li>
            ))}
          </ul>
        )}
        <p className="field-help">
          <a href="/lists">{t("newList")}</a>
        </p>
      </div>
    </Modal>
  );
}
