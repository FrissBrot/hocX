"use client";

import "@/app/styles/editor-popups.css";

import { type Dispatch, type SetStateAction, useEffect, useMemo, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { NewEventForm, type NewEventDraft, blankNewEvent, newEventReady, useNewEventDefaults } from "@/components/protocol/protocol-block-new-event";
import { LoadState } from "@/components/ui/load-state";
import { Modal } from "@/components/ui/modal";
import { SearchInput } from "@/components/ui/search-input";
import { ActionIcon } from "@/components/ui/action-icons";
import { ClassificationBadge } from "@/components/ui/classification-badge";
import { StatusBanner } from "@/components/ui/status-banner";
import { browserApiFetch } from "@/lib/api/client";
import { useEventFieldConfig } from "@/lib/hooks/use-event-field-config";
import type { EventLinkField } from "@/lib/protocol/block-kind";
import { EVENT_LINK_DEFAULT_FIELDS, EVENT_LINK_FIELDS, matchesAgendaTitle } from "@/lib/protocol/event-link-fields";
import { formatDateTileParts, formatShortWeekdayDate } from "@/lib/utils/format";
import { formatTimeValue } from "@/lib/utils/time";
import type { EventSummary, StructuredListDefinition } from "@/types/api";

// «Termin verknüpfen» und «Liste anzeigen» (Blöcke im Protokoll-Editor, Teil 2; 1.17 Design «Popups im
// Editor»: M mit Symbol, Schritt im Fuss, Felder gruppiert). Nachgeladen per
// import() (Budget der Protokollseite). Termine kommen vom Server schon gefiltert: nur sichtbare
// Termine bis zur Stufe des Protokolls (K6, GET /protocol-elements/{id}/linkable-events).

/** Gruppen der Felder in Schritt 2 (Design: Termin, Personen, weitere wie in den Einstellungen benannt) */
const FIELD_GROUPS: { key: "event" | "people" | "more"; fields: readonly string[] }[] = [
  { key: "event", fields: ["event_date", "start_time", "end_time", "event_end_date", "title", "description", "program", "tag", "location"] },
  { key: "people", fields: ["organizer_ids", "leadership_ids", "participant_ids", "participant_count"] },
  { key: "more", fields: ["spezial1_ids", "spezial2_ids", "spezial3_ids", "spezial_text1", "spezial_text2", "spezial_text3", "spezial_time1", "spezial_time2", "spezial_count1", "spezial_count2", "spezial_count3"] },
];

type EventProps = {
  mode: "event";
  elementId: string;
  agendaTitle: string;
  /** Nur den Termin wechseln (Einstellungen «Wechseln»): ohne Schritt 2 */
  pickOnly?: boolean;
  onClose: () => void;
  onLinkEvent: (event: EventSummary, fields: EventLinkField[] | null) => Promise<boolean>;
  /** 1.17: neuen Termin anlegen und verknüpfen (ein Aufruf beim letzten Knopf) */
  onCreateEvent?: (draft: NewEventDraft, fields: EventLinkField[]) => Promise<boolean>;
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

function EventLinkDialog({ elementId, agendaTitle, pickOnly = false, onClose, onLinkEvent, onCreateEvent }: EventProps) {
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
  // 1.17 «Neuen Termin erstellen»: Formular (creating) bzw. fertiger Entwurf für Schritt 2 (draftReady)
  const [draft, setDraft] = useState<NewEventDraft | null>(null);
  const [draftReady, setDraftReady] = useState(false);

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
    if (!chosen && !(draft && draftReady && onCreateEvent)) return;
    setBusy(true);
    const ordered = visibleFields.filter((field) => fields.has(field)).map((field) => ({ field, label: "", enabled: true }));
    const ok = chosen ? await onLinkEvent(chosen, ordered) : await onCreateEvent!(draft!, ordered);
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

  if (draft && !draftReady) {
    return (
      <NewEventStep
        elementId={elementId}
        draft={draft}
        setDraft={setDraft}
        events={events ?? []}
        onClose={onClose}
        onBack={() => setDraft(null)}
        onNext={() => setDraftReady(true)}
        onPick={(event) => { setDraft(null); void pick(event); }}
      />
    );
  }

  const summary = chosen ?? (draft && draftReady ? { title: draft.title.trim(), event_date: draft.event_date, location: draft.location.trim() || null } : null);
  if (summary) {
    const back = () => (chosen ? setChosen(null) : setDraftReady(false));
    const count = visibleFields.filter((field) => fields.has(field)).length;
    const toggle = (field: string, on: boolean) => setFields((current) => {
      const next = new Set(current);
      if (on) next.add(field);
      else next.delete(field);
      return next;
    });
    return (
      <Modal
        open
        size="m"
        icon="link"
        onClose={onClose}
        title={chosen ? t("eventTitle") : t("newEvent.dialogTitle")}
        description={t("stepFieldsShort")}
        footerStart={t("stepFieldsFooter", { count })}
        footer={
          <div className="modal-footer-actions">
            <button type="button" className="button-secondary" onClick={back}>{t("back")}</button>
            <button type="button" className="button-primary" disabled={busy || fields.size === 0} onClick={() => void link()}>
              {chosen ? t("link") : t("newEvent.createAndLink")}
            </button>
          </div>
        }
      >
        <div className="grid">
          <div className="protocol-link-chosen">
            <ActionIcon name="calendar" />
            <span className="protocol-link-text">
              <strong>{summary.title}</strong>
              <span className="muted">{[formatShortWeekdayDate(summary.event_date, locale), summary.location].filter(Boolean).join(" · ")}</span>
            </span>
            <button type="button" className="popup-link" onClick={back}>{t("change")}</button>
          </div>
          {FIELD_GROUPS.map((group) => {
            const groupFields = visibleFields.filter((field) => group.fields.includes(field));
            if (!groupFields.length) return null;
            const selected = groupFields.filter((field) => fields.has(field)).length;
            return (
              <fieldset key={group.key} className="protocol-block-settings-group">
                <legend className="popup-group-head field-label">
                  <span>{t(`fieldGroup.${group.key}`)}</span>
                  <span className="muted">{t("fieldGroupCount", { selected, total: groupFields.length })}</span>
                </legend>
                <div className="protocol-link-fields">
                  {groupFields.map((field) => (
                    <label className="checkbox-row" key={field}>
                      <input type="checkbox" checked={fields.has(field)} onChange={(e) => toggle(field, e.target.checked)} />
                      <span>{fieldLabel(field)}</span>
                    </label>
                  ))}
                </div>
              </fieldset>
            );
          })}
          <StatusBanner tone="info" message={t("writesEvent")} />
        </div>
      </Modal>
    );
  }

  return (
    <Modal
      open
      size="m"
      icon="calendar"
      onClose={onClose}
      title={t("eventTitle")}
      description={pickOnly ? t("stepPickOnly") : t("stepPick")}
      footerStart={pickOnly ? undefined : t("stepPickFooter")}
      footer={
        <div className="modal-footer-actions">
          <button type="button" className="button-secondary" onClick={onClose}>{t("cancel")}</button>
        </div>
      }
    >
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
        {!pickOnly && onCreateEvent ? (
          <p className="field-help">
            {t("newEventHint")}{" "}
            <button
              type="button"
              className="popup-link"
              data-help-id="protocols.block.new_event"
              onClick={() => { setDraft(blankNewEvent(agendaTitle)); setDraftReady(false); }}
            >
              {t("newEvent.open")}
            </button>
          </p>
        ) : (
          <p className="field-help">
            {t("newEventHint")} <a href="/events">{t("openCalendar")}</a>
          </p>
        )}
      </div>
    </Modal>
  );
}

function NewEventStep({ elementId, draft, setDraft, events, onClose, onBack, onNext, onPick }: {
  elementId: string;
  draft: NewEventDraft;
  setDraft: Dispatch<SetStateAction<NewEventDraft | null>>;
  events: EventSummary[];
  onClose: () => void;
  onBack: () => void;
  onNext: () => void;
  onPick: (event: EventSummary) => void;
}) {
  const t = useTranslations("protocols.editor.blocks.link");
  const { defaults, tagConfig } = useNewEventDefaults(elementId);
  // Stufe immer ausdrücklich mitsenden (der Server verlangt sie, wenn die eigene Rolle unter der
  // Stufe des Protokolls liegt - der Hinweis dazu steht im Formular)
  useEffect(() => {
    if (!defaults) return;
    setDraft((current) => (current && current.classification === null ? { ...current, classification: defaults.classification_default } : current));
  }, [defaults, setDraft]);
  const ready = newEventReady(draft) && draft.classification !== null;
  // Doppel-Hinweis: sichtbarer Termin am selben Tag mit ähnlichem Titel (aus der geladenen Liste)
  const duplicate = draft.event_date && draft.title.trim()
    ? events.find((event) => event.event_date === draft.event_date && matchesAgendaTitle(draft.title, event))
    : undefined;
  const knownTags = useMemo(() => events.map((event) => event.tag ?? "").filter(Boolean), [events]);
  return (
    <Modal
      open
      size="m"
      icon="add"
      onClose={onClose}
      title={t("newEvent.dialogTitle")}
      footerStart={t("newEvent.description")}
      footer={
        <div className="modal-footer-actions">
          <button type="button" className="button-secondary" onClick={onBack}>{t("back")}</button>
          <button type="button" className="button-primary" disabled={!ready} onClick={onNext}>{t("newEvent.next")}</button>
        </div>
      }
    >
      <form className="grid" onSubmit={(e) => { e.preventDefault(); if (ready) onNext(); }}>
        {duplicate ? (
          <div className="grid" role="status">
            <StatusBanner tone="warning" message={t("newEvent.duplicate", { title: duplicate.title })} />
            <button type="button" className="popup-link" onClick={() => onPick(duplicate)}>{t("newEvent.linkExisting")}</button>
          </div>
        ) : null}
        <NewEventForm
          draft={draft}
          onChange={(patch) => setDraft({ ...draft, ...patch })}
          defaults={defaults}
          tagConfig={tagConfig}
          knownTags={knownTags}
        />
      </form>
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
    <Modal
      open
      size="m"
      icon="list"
      onClose={onClose}
      title={t("listTitle")}
      description={t("listQuestion")}
      footer={
        <div className="modal-footer-actions">
          <button type="button" className="button-secondary" onClick={onClose}>{t("cancel")}</button>
        </div>
      }
    >
      <div className="grid">
        {lists.length > 6 ? <SearchInput value={query} onChange={setQuery} placeholder={t("searchLists")} autoFocus /> : null}
        {visible.length === 0 ? <p className="muted">{lists.length ? t("noMatch") : t("noLists")}</p> : (
          <ul className="protocol-link-list">
            {visible.map((list) => (
              <li key={list.id}>
                <button type="button" className="protocol-link-option" disabled={busy} onClick={() => void pick(list)}>
                  <ActionIcon name="list" />
                  <span className="protocol-link-text">
                    <strong>{list.name}</strong>
                    {(list.classification ?? 1) > 1 ? <ClassificationBadge level={list.classification ?? 2} /> : null}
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
