"use client";

import "@/app/styles/todo-takeover.css";

import { useCallback, useEffect, useMemo, useState } from "react";
import { useTranslations } from "next-intl";

import { Badge } from "@/components/ui/badge";
import { DateInput } from "@/components/ui/date-input";
import { LoadState } from "@/components/ui/load-state";
import { Modal } from "@/components/ui/modal";
import { SearchableMultiSelect, SearchableSelect } from "@/components/ui/searchable-select";
import { Select } from "@/components/ui/select";
import { StatusBanner } from "@/components/ui/status-banner";
import { useToast } from "@/contexts/toast-context";
import { browserApiFetch } from "@/lib/api/client";
import { formatDate } from "@/lib/utils/format";
import type { ParticipantSummary } from "@/types/api";

/**
 * Pendenzen aus einem früheren, ähnlichen Termin übernehmen (1.20, Konzept «Todo-Übernahme», Entscheide
 * 16.12.2026). Backend: routes/todo_takeover.py. Der Hinweis am Termin ist dezent und lässt sich
 * ausblenden; übernommen wird erst mit «Übernehmen». Alles ist ein Vorschlag: Text, Verantwortliche
 * (mit Begründung) und Frist je Zeile editierbar, abgeleitete Pendenzen standardmässig abgewählt.
 */

export type TakeoverCandidate = {
  id: string;
  title: string;
  event_date: string;
  tag: string | null;
  todo_count: number;
  preselect_count: number;
  match: "tag" | "title" | null;
};
type Candidates = { suggestions: TakeoverCandidate[]; others: TakeoverCandidate[]; hint: TakeoverCandidate | null };
type Reason = { code: string; function: string | null };
type Row = {
  source_todo_id: string;
  task: string;
  kind: "linked" | "protocol" | "package" | "submission";
  preselected: boolean;
  already_taken: boolean;
  collective: boolean;
  assignee_ids: string[];
  reasons: Reason[];
  due_date: string | null;
  due_event: boolean;
  due_marker: string | null;
  offset_days: number | null;
  due_in_past: boolean;
  file_count: number;
};
type Proposal = { can_see_people: boolean; rows: Row[] };
type DueMode = "event" | "date" | "marker" | "none";
type Draft = { selected: boolean; task: string; assignees: string[]; dueMode: DueMode; dueDate: string };

const base = (eventId: string) => `/api/events/${encodeURIComponent(eventId)}/todo-takeover`;

function initialDraft(row: Row): Draft {
  const dueMode: DueMode = row.due_event ? "event" : row.due_date ? "date" : row.due_marker ? "marker" : "none";
  return { selected: row.preselected, task: row.task, assignees: row.assignee_ids, dueMode, dueDate: row.due_date ?? "" };
}

/** Kandidaten eines Termins (Vorschläge, weitere, Hinweis); `null` solange geladen wird. */
export function useTakeoverCandidates(eventId: string | null, enabled: boolean) {
  const [data, setData] = useState<Candidates | null>(null);
  const [failed, setFailed] = useState(false);
  const load = useCallback(() => {
    if (!eventId || !enabled) return () => undefined;
    let cancelled = false;
    setFailed(false);
    browserApiFetch<Candidates>(`${base(eventId)}/candidates`)
      .then((loaded) => { if (!cancelled) setData(loaded); })
      .catch(() => { if (!cancelled) setFailed(true); });
    return () => { cancelled = true; };
  }, [eventId, enabled]);
  useEffect(() => load(), [load]);
  return { data, failed, reload: load };
}

/** Dezenter Hinweis am Termin: «N Pendenzen aus ‹X› übernehmen?» mit «Ansehen» und Ausblenden. */
export function TodoTakeoverHint({ hint, onOpen }: { hint: TakeoverCandidate | null; onOpen: () => void }) {
  const t = useTranslations("todoTakeover");
  const [dismissed, setDismissed] = useState(false);
  if (!hint || dismissed) return null;
  return (
    <div className="todo-takeover-hint" role="note">
      <span className="todo-takeover-hint-text">{t("hint", { count: hint.preselect_count, title: hint.title })}</span>
      <button type="button" className="button-ghost" data-help-id="events.todo_takeover" onClick={onOpen}>{t("hintOpen")}</button>
      <button type="button" className="button-icon-soft-sm" aria-label={t("hintDismiss")} title={t("hintDismiss")} onClick={() => setDismissed(true)}>
        <span aria-hidden="true">×</span>
      </button>
    </div>
  );
}

function dueOffsetText(t: ReturnType<typeof useTranslations>, days: number | null): string | null {
  if (days === null) return null;
  if (days === 0) return t("dueSame");
  return days < 0 ? t("dueBefore", { days: -days }) : t("dueAfter", { days });
}

function reasonText(t: ReturnType<typeof useTranslations>, reason: Reason): string {
  const named = ["function", "function_multi", "vacant"].includes(reason.code);
  if (named) return reason.function ? t(`reason.${reason.code}`, { function: reason.function }) : t(`reason.${reason.code}Unnamed`);
  return t(`reason.${reason.code}`);
}

export function TodoTakeoverDialog({
  eventId, eventTitle, candidates, participants, initialSourceId, onClose, onDone,
}: {
  eventId: string;
  eventTitle: string;
  candidates: Candidates | null;
  participants: ParticipantSummary[];
  initialSourceId?: string | null;
  onClose: () => void;
  onDone?: () => void;
}) {
  const t = useTranslations("todoTakeover");
  const showToast = useToast();
  const options = useMemo(() => [...(candidates?.suggestions ?? []), ...(candidates?.others ?? [])], [candidates]);
  const [sourceId, setSourceId] = useState<string | null>(initialSourceId ?? candidates?.suggestions[0]?.id ?? null);
  useEffect(() => {
    if (!sourceId && candidates?.suggestions[0]) setSourceId(candidates.suggestions[0].id);
  }, [candidates, sourceId]);
  const [proposal, setProposal] = useState<Proposal | null>(null);
  const [drafts, setDrafts] = useState<Record<string, Draft>>({});
  const [failed, setFailed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    if (!sourceId) return;
    let cancelled = false;
    setProposal(null);
    setFailed(false);
    browserApiFetch<Proposal>(`${base(eventId)}/proposal?source=${encodeURIComponent(sourceId)}`)
      .then((loaded) => {
        if (cancelled) return;
        setProposal(loaded);
        setDrafts(Object.fromEntries(loaded.rows.map((row) => [row.source_todo_id, initialDraft(row)])));
      })
      .catch(() => { if (!cancelled) setFailed(true); });
    return () => { cancelled = true; };
  }, [eventId, sourceId, attempt]);

  const rows = proposal?.rows ?? [];
  const selectable = rows.filter((row) => !row.already_taken);
  const selected = selectable.filter((row) => drafts[row.source_todo_id]?.selected && drafts[row.source_todo_id].task.trim());
  const update = (id: string, patch: Partial<Draft>) => setDrafts((current) => ({ ...current, [id]: { ...current[id], ...patch } }));
  const setAll = (value: boolean) => setDrafts((current) => Object.fromEntries(
    Object.entries(current).map(([id, draft]) => [id, { ...draft, selected: value && !rows.find((row) => row.source_todo_id === id)?.already_taken }]),
  ));

  const label = (option: TakeoverCandidate) => {
    const values = { title: option.title, date: formatDate(option.event_date), count: option.todo_count };
    return option.match ? t("candidateLabelMatch", { ...values, match: t(`match.${option.match}`) }) : t("candidateLabel", values);
  };

  async function submit() {
    if (!sourceId || selected.length === 0) return;
    setBusy(true);
    try {
      const result = await browserApiFetch<{ created: number; skipped: number }>(base(eventId), {
        method: "POST",
        body: JSON.stringify({
          source_event_id: sourceId,
          items: selected.map((row) => {
            const draft = drafts[row.source_todo_id];
            return {
              source_todo_id: row.source_todo_id,
              task: draft.task.trim(),
              assignee_ids: proposal?.can_see_people ? draft.assignees : [],
              due_event: draft.dueMode === "event",
              due_date: draft.dueMode === "date" && draft.dueDate ? draft.dueDate : null,
              keep_marker: draft.dueMode === "marker",
            };
          }),
        }),
      });
      showToast(result.skipped ? t("toastSkipped", { count: result.created, skipped: result.skipped }) : t("toastDone", { count: result.created }), "success");
      onDone?.();
      onClose();
    } catch (error) {
      showToast(error instanceof Error && error.message ? error.message : t("failed"), "error");
    } finally {
      setBusy(false);
    }
  }

  const footer = (
    <div className="modal-actions">
      <button type="button" className="button-secondary" onClick={onClose}>{t("cancel")}</button>
      <button type="button" className="button-primary" disabled={busy || selected.length === 0} onClick={() => void submit()}>
        {t("submit", { count: selected.length })}
      </button>
    </div>
  );

  return (
    <Modal open title={t("title")} description={t("description", { title: eventTitle })} onClose={onClose} size="wide" footer={footer}
      className="todo-takeover-dialog">
      <label className="field-stack">
        <span className="field-label">{t("sourceLabel")}</span>
        <SearchableSelect
          options={options}
          getId={(option) => option.id}
          getLabel={label}
          value={sourceId}
          onChange={(option) => setSourceId(option?.id ?? null)}
          placeholder={t("sourcePlaceholder")}
          searchPlaceholder={t("sourceSearch")}
          emptyLabel={t("sourceEmpty")}
        />
      </label>
      {candidates && options.length === 0 ? <p className="muted todo-takeover-empty">{t("empty")}</p> : null}
      {sourceId && !proposal ? <LoadState failed={failed ? t("loadFailed") : null} onRetry={() => setAttempt((n) => n + 1)} loadingLabel={t("loading")} /> : null}
      {proposal && !proposal.can_see_people ? <StatusBanner tone="info" message={t("peopleHidden")} /> : null}
      {proposal && rows.length === 0 ? <p className="muted todo-takeover-empty">{t("noTodos")}</p> : null}
      {rows.length > 0 ? (
        <>
          <div className="todo-takeover-toolbar">
            <button type="button" className="button-ghost" onClick={() => setAll(true)} disabled={selectable.length === 0}>{t("selectAll")}</button>
            <button type="button" className="button-ghost" onClick={() => setAll(false)}>{t("selectNone")}</button>
          </div>
          <ul className="todo-takeover-list">
            {rows.map((row) => {
              const draft = drafts[row.source_todo_id];
              if (!draft) return null;
              const offset = dueOffsetText(t, row.offset_days);
              return (
                <li key={row.source_todo_id} className={`todo-takeover-row${draft.selected ? "" : " todo-takeover-row-off"}`}>
                  <input type="checkbox" className="todo-takeover-check" checked={draft.selected} disabled={row.already_taken}
                    aria-label={t("selectRow", { task: row.task })} onChange={(event) => update(row.source_todo_id, { selected: event.target.checked })} />
                  <div className="todo-takeover-fields">
                    <label className="field-stack">
                      <span className="field-label">{t("taskLabel")}</span>
                      <input value={draft.task} disabled={!draft.selected} onChange={(event) => update(row.source_todo_id, { task: event.target.value })} />
                    </label>
                    <div className="todo-takeover-badges">
                      {row.kind !== "linked" ? <Badge variant="neutral">{t(`kind.${row.kind}`)}</Badge> : null}
                      {row.collective ? <Badge variant="info">{t("collective")}</Badge> : null}
                      {row.already_taken ? <Badge variant="success">{t("alreadyTaken")}</Badge> : null}
                      {row.file_count > 0 ? <span className="muted">{t("files", { count: row.file_count })}</span> : null}
                    </div>
                    <div className="two-col">
                      <div className="field-stack">
                        <span className="field-label">{t("assigneesLabel")}</span>
                        {proposal?.can_see_people ? (
                          <SearchableMultiSelect
                            options={participants}
                            getId={(person) => person.id}
                            getLabel={(person) => person.display_name}
                            values={draft.assignees}
                            onChange={(ids) => update(row.source_todo_id, { assignees: ids })}
                            emptySelectionLabel={t("assigneesEmpty")}
                            searchPlaceholder={t("assigneesSearch")}
                            disabled={!draft.selected}
                          />
                        ) : <span className="muted">{t("assigneesEmpty")}</span>}
                        <span className="todo-takeover-reasons">
                          {row.reasons.map((reason, index) => (
                            <Badge key={`${reason.code}-${index}`} variant={reason.code.startsWith("function") || reason.code === "same_person" ? "info" : "neutral"}>
                              {reasonText(t, reason)}
                            </Badge>
                          ))}
                        </span>
                      </div>
                      <div className="field-stack">
                        <span className="field-label">{t("dueLabel")}</span>
                        <Select value={draft.dueMode} disabled={!draft.selected} aria-label={t("dueLabel")}
                          onChange={(event) => update(row.source_todo_id, { dueMode: event.target.value as DueMode })}>
                          <option value="event">{t("dueMode.event")}</option>
                          <option value="date">{t("dueMode.date")}</option>
                          {row.due_marker ? <option value="marker">{t("dueMode.marker")}</option> : null}
                          <option value="none">{t("dueMode.none")}</option>
                        </Select>
                        {draft.dueMode === "date" ? (
                          <DateInput value={draft.dueDate} disabled={!draft.selected} aria-label={t("dueMode.date")}
                            onChange={(value) => update(row.source_todo_id, { dueDate: value })} />
                        ) : null}
                        <span className="todo-takeover-reasons">
                          {offset && draft.dueMode === "date" && draft.dueDate === (row.due_date ?? "") ? <span className="muted">{offset}</span> : null}
                          {row.due_in_past && draft.dueMode !== "none" ? <Badge variant="warning">{t("duePast")}</Badge> : null}
                        </span>
                      </div>
                    </div>
                  </div>
                </li>
              );
            })}
          </ul>
        </>
      ) : null}
    </Modal>
  );
}
