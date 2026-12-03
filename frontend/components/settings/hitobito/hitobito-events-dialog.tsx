"use client";

import { useCallback, useEffect, useId, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { Badge } from "@/components/ui/badge";
import { DataTable } from "@/components/ui/data-table";
import { FilterTabs } from "@/components/ui/filter-tabs";
import { Modal } from "@/components/ui/modal";
import { SearchableSelect } from "@/components/ui/searchable-select";
import { Select } from "@/components/ui/select";
import { StatusBanner } from "@/components/ui/status-banner";
import { Switch } from "@/components/ui/switch";
import { useToast } from "@/contexts/toast-context";
import { browserApiFetch } from "@/lib/api/client";
import { useEventFieldConfig } from "@/lib/hooks/use-event-field-config";
import { formatDate, formatDateTime } from "@/lib/utils/format";
import type { EventSummary } from "@/types/api";

import type { ExternalConnection } from "../external-sources-shared";
import { useHitobitoErrorText } from "./hitobito-connect-dialog";
import {
  COUNT_TARGETS, PEOPLE_TARGETS, STANDARD_KEYS, TEXT_SOURCES, TEXT_TARGETS, TIME_SOURCES, TIME_TARGETS,
  type EventFieldMap, type EventLink, type EventLinkPage, type EventLinkState, type EventRoleMap, type EventsStatus,
  roleRows, summaryCounts,
} from "./hitobito-events-shared";
import { errorCode } from "./hitobito-shared";

// Anlässe und Lager aus hitobito (1.12, backend routes/hitobito_events.py): Abruf ein-/ausschalten,
// neue Anlässe entscheiden (neu erstellen, mit bestehendem Termin verknüpfen, ignorieren),
// Zuordnung der Angaben und Rollen (Personenfelder nur verknüpfte Mitglieder, Zahlen für alle),
// Vorlage fürs Folgejahr. Keine Personendaten aus hitobito, nur Zahlen je Rolle.

const STATES: EventLinkState[] = ["pending", "linked", "ignored", "unlinked"];

/** Fehlertext: eigene Codes der Anlässe (events.errors.<code>), sonst die der hitobito-Verbindung. */
function useEventsErrorText(): (error: unknown, fallback: string) => string {
  const t = useTranslations("tenantSettings.externalSources.hitobito.events");
  const base = useHitobitoErrorText();
  return (error, fallback) => {
    const code = errorCode(error);
    return code && t.has(`errors.${code}`) ? t(`errors.${code}`) : base(error, fallback);
  };
}

export function HitobitoEventsDialog({ connection, onClose }: { connection: ExternalConnection; onClose: () => void }) {
  const t = useTranslations("tenantSettings.externalSources.hitobito.events");
  const locale = useLocale();
  const errorText = useEventsErrorText();
  const showToast = useToast();
  const [state, setState] = useState<EventLinkState>("pending");
  const [page, setPage] = useState<EventLinkPage | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [editing, setEditing] = useState<EventLink | null>(null);
  const base = `/api/integrations/hitobito/connections/${connection.id}/events`;

  const load = useCallback(async (which: EventLinkState) => {
    try {
      setPage(await browserApiFetch<EventLinkPage>(`${base}?state=${which}`));
      setError(null);
    } catch (caught) {
      setError(errorText(caught, t("loadError")));
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps -- errorText/t sind stabil genug
  }, [base]);

  useEffect(() => { void load(state); }, [load, state]);

  async function call<T>(path: string, init: RequestInit, success?: string): Promise<T | null> { // i18n-ok: TS-Signatur, kein JSX
    if (busy) return null;
    setBusy(true);
    try {
      const result = await browserApiFetch<T>(path, init);
      if (success) showToast(success, "success");
      return result;
    } catch (caught) {
      showToast(errorText(caught, t("actionError")), "error");
      await load(state);
      return null;
    } finally {
      setBusy(false);
    }
  }

  async function toggle(enabled: boolean) {
    const result = await call<EventsStatus>(`${base}/settings`, { method: "PUT", body: JSON.stringify({ enabled }) });
    if (result && enabled) await syncNow();
    else await load(state);
  }

  async function syncNow() {
    await call<EventsStatus>(`${base}/sync`, { method: "POST", body: JSON.stringify({}) }, t("syncedToast"));
    await load(state);
  }

  async function quick(link: EventLink, action: "ignore" | "reopen") {
    const path = action === "reopen" ? `${base}/${link.id}/reopen` : `${base}/${link.id}/decide`;
    const body = action === "reopen" ? {} : { action: "ignore" };
    await call(path, { method: "POST", body: JSON.stringify(body) }, action === "reopen" ? t("reopenedToast") : t("ignoredToast"));
    await load(state);
  }

  const status = page?.status ?? null;
  const counts = status?.counts ?? { pending: 0, linked: 0, ignored: 0, unlinked: 0, deleted: 0 };
  const scopeProblem = status?.last_error_code === "events_scope_missing" || status?.last_error_code === "participations_scope_missing";

  if (editing) {
    return (
      <HitobitoEventMappingDialog
        connection={connection}
        link={editing}
        onBack={() => setEditing(null)}
        onDone={async () => { setEditing(null); await load(state); }}
      />
    );
  }

  return (
    <Modal
      open
      size="wide"
      className="hitobito-events"
      title={t("title", { name: connection.display_name })}
      description={t("description")}
      onClose={onClose}
    >
      <div className="hitobito-events-body section-stack">
        {error ? <StatusBanner tone="error" message={error} /> : null}
        <div className="hitobito-events-head">
          <Switch
            checked={!!status?.enabled}
            disabled={busy || status === null}
            onChange={(checked) => void toggle(checked)}
            label={t("enable")}
            help={t("enableHelp")}
          />
          <div className="hitobito-events-sync">
            <span className="muted">
              {status?.last_success_at ? t("lastSync", { time: formatDateTime(status.last_success_at, locale) }) : t("neverSynced")}
            </span>
            <button type="button" className="button-secondary" disabled={busy || !status?.enabled} onClick={() => void syncNow()}>
              {busy ? t("syncing") : t("syncNow")}
            </button>
          </div>
        </div>
        {status?.last_error_code ? (
          <StatusBanner tone="warning" message={t.has(`errors.${status.last_error_code}`) ? t(`errors.${status.last_error_code}`) : t("errors.other")} />
        ) : null}
        {scopeProblem ? <ScopeGuide /> : null}
        {status?.enabled ? (
          <>
            <FilterTabs
              ariaLabel={t("stateLabel")}
              value={state}
              onChange={(value) => { setPage(null); setState(value); }}
              options={STATES.map((value) => ({ value, label: t(`states.${value}`), count: counts[value] }))}
            />
            {counts.deleted ? <StatusBanner tone="warning" message={t("deletedHint", { count: counts.deleted })} /> : null}
            {page === null ? <p className="muted" role="status">{t("loading")}</p> : (
              <DataTable
                className="hitobito-events-table"
                columns={[t("columns.event"), t("columns.numbers"), t("columns.hocx"), t("columns.actions")]}
                emptyMessage={t(`empty.${state}`)}
              >
                {page.items.map((link) => (
                  <EventRow key={link.id} link={link} busy={busy} onEdit={() => setEditing(link)} onQuick={(action) => void quick(link, action)} />
                ))}
              </DataTable>
            )}
          </>
        ) : status !== null ? <p className="muted">{t("disabledHint")}</p> : null}
      </div>
    </Modal>
  );
}

function ScopeGuide() {
  const t = useTranslations("tenantSettings.externalSources.hitobito.events");
  return (
    <div className="hitobito-events-scope">
      <strong>{t("scope.title")}</strong>
      <ol>
        <li>{t("scope.step1")}</li>
        <li>{t("scope.step2")}</li>
        <li>{t("scope.step3")}</li>
      </ol>
    </div>
  );
}

function EventRow({ link, busy, onEdit, onQuick }: {
  link: EventLink; busy: boolean; onEdit: () => void; onQuick: (action: "ignore" | "reopen") => void;
}) {
  const t = useTranslations("tenantSettings.externalSources.hitobito.events");
  const numbers = summaryCounts(link);
  const range = link.starts_on
    ? link.ends_on ? t("dateRange", { start: formatDate(link.starts_on), end: formatDate(link.ends_on) }) : formatDate(link.starts_on)
    : "–";
  return (
    <tr>
      <td>
        <span className="external-sources-cell-text">
          <strong>{link.title}</strong>
          <span className="muted">{range}{link.location ? ` · ${link.location}` : ""}</span>
          <span className="hitobito-events-badges">
            <Badge variant="neutral">{t(`types.${typeKey(link.type)}`)}</Badge>
            {link.remote_state === "cancelled" ? <Badge variant="warning">{t("remote.cancelled")}</Badge> : null}
            {link.remote_state === "deleted" ? <Badge variant="danger">{t("remote.deleted")}</Badge> : null}
            {link.from_rule ? <Badge variant="info">{t("fromRule")}</Badge> : null}
          </span>
        </span>
      </td>
      <td>
        <span className="external-sources-cell-text">
          <span>{t("numbers.participants", { count: numbers.participants })}</span>
          <span className="muted">{t("numbers.leaders", { count: numbers.leaders })}</span>
        </span>
      </td>
      <td>
        {link.event ? (
          <span className="external-sources-cell-text">
            <span>{link.event.title}</span>
            <span className="muted">{formatDate(link.event.event_date)}</span>
          </span>
        ) : link.suggestions.length ? (
          <span className="muted">{t("suggestionCount", { count: link.suggestions.length })}</span>
        ) : <span className="muted">–</span>}
      </td>
      <td>
        <span className="hitobito-row-actions">
          {link.state === "pending" ? (
            <>
              <button type="button" className="button-secondary" disabled={busy} onClick={onEdit}>{t("decide")}</button>
              <button type="button" className="button-ghost" disabled={busy} onClick={() => onQuick("ignore")}>{t("ignore")}</button>
            </>
          ) : null}
          {link.state === "linked" ? (
            <button type="button" className="button-secondary" disabled={busy} onClick={onEdit}>{t("editMapping")}</button>
          ) : null}
          {link.state === "ignored" ? (
            <button type="button" className="button-secondary" disabled={busy} onClick={() => onQuick("reopen")}>{t("reopen")}</button>
          ) : null}
          {link.state === "unlinked" ? <span className="muted">{t("unlinkedHint")}</span> : null}
        </span>
      </td>
    </tr>
  );
}

function typeKey(type: string): string {
  if (type === "Event::Camp") return "camp";
  if (type === "Event::Course") return "course";
  return "event";
}

type EventOption = { id: string; label: string };

/** Entscheid und Zuordnung eines Anlasses (eigene Ansicht statt Dialog im Dialog). */
export function HitobitoEventMappingDialog({ connection, link, onBack, onDone }: {
  connection: ExternalConnection; link: EventLink; onBack: () => void; onDone: () => void | Promise<void>;
}) {
  const t = useTranslations("tenantSettings.externalSources.hitobito.events");
  const tEvents = useTranslations("events");
  const errorText = useEventsErrorText();
  const showToast = useToast();
  const eventFields = useEventFieldConfig();
  const formId = useId();
  const linked = link.state === "linked";
  const firstSuggestion = link.suggestions.find((entry) => entry.same_day && entry.similar_title) ?? null;
  const [mode, setMode] = useState<"create" | "link">(firstSuggestion ? "link" : "create");
  const [target, setTarget] = useState<string | null>(firstSuggestion?.id ?? link.suggestions[0]?.id ?? null);
  const [fieldMap, setFieldMap] = useState<EventFieldMap>(link.field_map);
  const [roleMap, setRoleMap] = useState<EventRoleMap>(link.role_map);
  const [saveRule, setSaveRule] = useState(true);
  const [autoApply, setAutoApply] = useState(link.auto_apply);
  const [events, setEvents] = useState<EventOption[]>([]);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (linked || mode !== "link") return;
    let active = true;
    browserApiFetch<EventSummary[]>("/api/events?limit=500")
      .then((rows) => {
        if (active) setEvents((rows ?? []).filter((row) => row.event_category_id !== 5).map((row) => ({ id: row.id, label: `${formatDate(row.event_date)} · ${row.title}` })));
      })
      .catch(() => undefined);
    return () => { active = false; };
  }, [linked, mode]);

  /** Name eines hocX-Felds mit dem Alias der Organisation. */
  function fieldName(field: string): string {
    const defaults: Record<string, string> = {
      leadership_ids: tEvents("detailForm.leadershipLabel"), participant_ids: tEvents("detailForm.participantsLabel"),
      organizer_ids: tEvents("detailForm.organizersLabel"), spezial1_ids: tEvents("detailForm.special1Label"),
      spezial2_ids: tEvents("detailForm.special2Label"), spezial3_ids: tEvents("detailForm.special3Label"),
      participant_count: tEvents("form.participantCount"), spezial_count1: tEvents("detailForm.specialCount1Label"),
      spezial_count2: tEvents("detailForm.specialCount2Label"), spezial_count3: tEvents("detailForm.specialCount3Label"),
      spezial_text1: tEvents("detailForm.specialText1Label"), spezial_text2: tEvents("detailForm.specialText2Label"),
      spezial_text3: tEvents("detailForm.specialText3Label"), spezial_time1: tEvents("detailForm.specialTime1Label"),
      spezial_time2: tEvents("detailForm.specialTime2Label"),
    };
    return eventFields.label(field, defaults[field] ?? field);
  }
  const visible = (field: string) => !eventFields.hidden(field);

  function setRole(key: string, part: "people" | "count", value: string) {
    setRoleMap((current) => ({ ...current, [key]: { people: current[key]?.people ?? null, count: current[key]?.count ?? null, [part]: value || null } }));
  }

  async function submit() {
    if (busy) return;
    if (!linked && mode === "link" && !target) return;
    setBusy(true);
    try {
      await browserApiFetch(`/api/integrations/hitobito/connections/${connection.id}/events/${link.id}/decide`, {
        method: "POST",
        body: JSON.stringify({
          action: linked ? "remap" : mode, event_id: !linked && mode === "link" ? target : null,
          field_map: fieldMap, role_map: roleMap, save_rule: saveRule, auto_apply: saveRule ? autoApply : null,
        }),
      });
      showToast(linked ? t("remappedToast") : mode === "link" ? t("linkedToast") : t("createdToast"), "success");
      await onDone();
    } catch (caught) {
      showToast(errorText(caught, t("actionError")), "error");
    } finally {
      setBusy(false);
    }
  }

  const rows = roleRows(link, roleMap);
  const numbers = summaryCounts(link);
  const suggestionOptions: EventOption[] = [
    ...link.suggestions.map((entry) => ({ id: entry.id, label: `${formatDate(entry.event_date)} · ${entry.title}` })),
    ...events.filter((option) => !link.suggestions.some((entry) => entry.id === option.id)),
  ];

  return (
    <Modal
      open
      size="wide"
      className="hitobito-events hitobito-event-mapping"
      title={t("mapping.title", { title: link.title })}
      description={link.starts_on ? (link.ends_on ? t("dateRange", { start: formatDate(link.starts_on), end: formatDate(link.ends_on) }) : formatDate(link.starts_on)) : undefined}
      onClose={onBack}
      footer={
        <div className="modal-actions">
          <button type="button" className="button-ghost" onClick={onBack}>{t("mapping.back")}</button>
          <button type="submit" form={formId} className="button-primary" disabled={busy || (!linked && mode === "link" && !target)}>
            {linked ? t("mapping.save") : mode === "link" ? t("mapping.link") : t("mapping.create")}
          </button>
        </div>
      }
    >
      <form id={formId} className="hitobito-event-mapping-body section-stack" onSubmit={(event) => { event.preventDefault(); void submit(); }}>
        {link.from_rule ? <StatusBanner tone="neutral" message={t("mapping.fromRule")} /> : null}
        {link.remote_state === "deleted" ? <StatusBanner tone="warning" message={t("remote.deletedLong")} /> : null}

        {!linked ? (
          <fieldset className="hitobito-mapping-section">
            <legend className="field-label">{t("mapping.decision")}</legend>
            <label className="field-radio-option">
              <input type="radio" name={`${formId}-mode`} checked={mode === "create"} onChange={() => setMode("create")} />
              <span>{t("mapping.modeCreate")}</span>
            </label>
            <label className="field-radio-option">
              <input type="radio" name={`${formId}-mode`} checked={mode === "link"} onChange={() => setMode("link")} />
              <span>{t("mapping.modeLink")}</span>
            </label>
            {mode === "link" ? (
              <div className="field-stack">
                {link.suggestions.length ? (
                  <ul className="hitobito-suggestions" aria-label={t("mapping.suggestions")}>
                    {link.suggestions.map((entry) => (
                      <li key={entry.id}>
                        <label className="field-radio-option">
                          <input type="radio" name={`${formId}-target`} checked={target === entry.id} onChange={() => setTarget(entry.id)} />
                          <span>
                            {formatDate(entry.event_date)} · {entry.title}
                            {entry.same_day ? <Badge variant="success">{t("mapping.sameDay")}</Badge> : null}
                            {entry.similar_title ? <Badge variant="info">{t("mapping.similarTitle")}</Badge> : null}
                          </span>
                        </label>
                      </li>
                    ))}
                  </ul>
                ) : <p className="muted">{t("mapping.noSuggestions")}</p>}
                <span className="field-label">{t("mapping.otherEvent")}</span>
                <SearchableSelect<EventOption, string>
                  options={suggestionOptions}
                  getId={(option) => option.id}
                  getLabel={(option) => option.label}
                  value={target}
                  onChange={(option) => setTarget(option?.id ?? null)}
                  placeholder={t("mapping.chooseEvent")}
                  triggerProps={{ "aria-label": t("mapping.otherEvent") }}
                />
                <span className="field-help">{t("mapping.neverAuto")}</span>
              </div>
            ) : null}
          </fieldset>
        ) : null}

        <fieldset className="hitobito-mapping-section">
          <legend className="field-label">{t("mapping.standardFields")}</legend>
          <span className="field-help">{t("mapping.standardHelp")}</span>
          <div className="hitobito-mapping-checks">
            {STANDARD_KEYS.map((key) => (
              <label key={key} className="studio-inline-check">
                <input type="checkbox" checked={!!fieldMap[key]} onChange={(event) => setFieldMap({ ...fieldMap, [key]: event.target.checked })} />
                <span>{t(`mapping.fields.${key}`)}</span>
              </label>
            ))}
          </div>
          <div className="hitobito-mapping-grid">
            {TEXT_SOURCES.filter((source) => source === "motto" ? link.motto : link.cost).map((source) => (
              <label key={source} className="field-stack">
                <span className="field-label">{t(`mapping.texts.${source}`)}</span>
                <Select value={fieldMap.texts[source] ?? ""} onChange={(event) => setFieldMap({ ...fieldMap, texts: { ...fieldMap.texts, [source]: event.target.value || null } })}>
                  <option value="">{t("mapping.notTaken")}</option>
                  {TEXT_TARGETS.filter(visible).map((field) => <option key={field} value={field}>{fieldName(field)}</option>)}
                </Select>
              </label>
            ))}
            {TIME_SOURCES.filter((source) => (source === "start_time" ? link.start_time : link.end_time)).map((source) => (
              <label key={source} className="field-stack">
                <span className="field-label">{t(`mapping.times.${source}`)}</span>
                <Select value={fieldMap.times[source] ?? ""} onChange={(event) => setFieldMap({ ...fieldMap, times: { ...fieldMap.times, [source]: event.target.value || null } })}>
                  <option value="">{t("mapping.notTaken")}</option>
                  {TIME_TARGETS.filter(visible).map((field) => <option key={field} value={field}>{fieldName(field)}</option>)}
                </Select>
              </label>
            ))}
            {!linked && mode === "create" ? (
              <>
                <label className="field-stack">
                  <span className="field-label">{t("mapping.category")}</span>
                  <Select value={String(fieldMap.category_id ?? "")} onChange={(event) => setFieldMap({ ...fieldMap, category_id: event.target.value ? Number(event.target.value) : null })}>
                    <option value="">{t("mapping.categoryDefault")}</option>
                    {[1, 2, 3, 4].map((id) => <option key={id} value={id}>{t(`mapping.categories.${id}`)}</option>)}
                  </Select>
                </label>
                <label className="field-stack">
                  <span className="field-label">{t("mapping.tag")}</span>
                  <input value={fieldMap.tag ?? ""} maxLength={100} onChange={(event) => setFieldMap({ ...fieldMap, tag: event.target.value || null })} />
                </label>
              </>
            ) : null}
          </div>
        </fieldset>

        <fieldset className="hitobito-mapping-section">
          <legend className="field-label">{t("mapping.roles")}</legend>
          <span className="field-help">{t("mapping.rolesHelp")}</span>
          <DataTable className="hitobito-role-table" columns={[t("mapping.roleColumns.role"), t("mapping.roleColumns.numbers"), t("mapping.roleColumns.people"), t("mapping.roleColumns.count")]}>
            {rows.map((row) => {
              const entry = roleMap[row.key] ?? { people: null, count: null };
              const label = row.group ? t(`mapping.kinds.${row.kind}`) : t.has(`mapping.roleNames.${row.roleKey}`) ? t(`mapping.roleNames.${row.roleKey}`) : row.roleKey;
              return (
                <tr key={row.key} className={row.group ? "hitobito-role-group" : undefined}>
                  <td>{row.group ? <strong>{label}</strong> : <span className="hitobito-role-name">{label}</span>}</td>
                  <td>{t("mapping.roleNumbers", { total: row.total, linked: row.linked })}</td>
                  <td>
                    <Select aria-label={t("mapping.peopleFor", { role: label })} value={entry.people ?? ""} onChange={(event) => setRole(row.key, "people", event.target.value)}>
                      <option value="">{row.group ? t("mapping.notTaken") : t("mapping.asGroup")}</option>
                      {PEOPLE_TARGETS.filter(visible).map((field) => <option key={field} value={field}>{fieldName(field)}</option>)}
                    </Select>
                  </td>
                  <td>
                    <Select aria-label={t("mapping.countFor", { role: label })} value={entry.count ?? ""} onChange={(event) => setRole(row.key, "count", event.target.value)}>
                      <option value="">{row.group ? t("mapping.notTaken") : t("mapping.asGroup")}</option>
                      {COUNT_TARGETS.filter(visible).map((field) => <option key={field} value={field}>{fieldName(field)}</option>)}
                    </Select>
                  </td>
                </tr>
              );
            })}
          </DataTable>
          {numbers.unlinked > 0 ? <p className="field-help">{t("mapping.unlinkedPeople", { count: numbers.unlinked })}</p> : null}
          <p className="field-help">{t("mapping.privacy")}</p>
        </fieldset>

        <fieldset className="hitobito-mapping-section">
          <legend className="field-label">{t("mapping.nextYear")}</legend>
          <Switch checked={saveRule} onChange={setSaveRule} label={t("mapping.saveRule")} help={t("mapping.saveRuleHelp")} />
          <Switch checked={saveRule && autoApply} disabled={!saveRule} onChange={setAutoApply} label={t("mapping.autoApply")} help={t("mapping.autoApplyHelp")} />
        </fieldset>
      </form>
    </Modal>
  );
}


