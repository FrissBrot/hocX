"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { useTranslations } from "next-intl";

import { Badge } from "@/components/ui/badge";
import { EmptyState } from "@/components/ui/empty-state";
import { LoadState } from "@/components/ui/load-state";
import { Modal } from "@/components/ui/modal";
import { Select } from "@/components/ui/select";
import { StatusBanner } from "@/components/ui/status-banner";
import { useToast } from "@/contexts/toast-context";
import { browserApiFetch } from "@/lib/api/client";
import { apiErrorMessage } from "@/lib/api/error-message";
import { formatDateRange } from "@/lib/utils/format";

import { projectTypeName } from "./project-labels";
import type { ProjectRead, ProjectTypeRead } from "./types";

export type AdoptionCandidate = {
  event_id: string;
  title: string;
  event_date: string;
  event_end_date: string | null;
  budgets: { book: string; fiscal_year: string; year_closed: boolean }[];
  booking_count: number;
};

type Row = { chosen: boolean; title: string; typeId: string; group: string };

/** Zeitraum einer Gruppe: frühester Start bis spätestes Ende. */
export function groupPeriod(events: Pick<AdoptionCandidate, "event_date" | "event_end_date">[]): { start: string | null; end: string | null } {
  if (!events.length) return { start: null, end: null };
  const starts = events.map((event) => event.event_date).sort();
  const ends = events.map((event) => event.event_end_date ?? event.event_date).sort();
  return { start: starts[0], end: ends[ends.length - 1] };
}

/**
 * «Anlässe aus bestehenden Terminen übernehmen» (Brief 70, Entscheid 6: zum Anhaken, nichts automatisch): Termine mit
 * Projekt-/Lagerbudget ohne Projekt. Je Zeile Titel und Art, mehrere zu einem Anlass zusammenfassen. hocX legt nur
 * den Anlass an und hängt die Termine an; Budgets und Buchungen bleiben unverändert (Buchungen ohne Projekt nennt der
 * Reiter Finanzen als Hinweis, sie werden nicht still umgehängt).
 */
export function ProjectAdoptDialog({ types, onClose, onDone, onCreate }: {
  types: ProjectTypeRead[];
  onClose: () => void;
  onDone: (count: number) => void;
  /** Leerer Zustand: «Neuer Anlass» direkt anlegen */
  onCreate?: () => void;
}) {
  const t = useTranslations("projects");
  const showToast = useToast();
  const [candidates, setCandidates] = useState<AdoptionCandidate[] | null>(null);
  const [failed, setFailed] = useState(false);
  const [round, setRound] = useState(0);
  const [rows, setRows] = useState<Record<string, Row>>({});
  const [busy, setBusy] = useState(false);
  // Teilfehler (Projekt angelegt, ein Termin nicht angehängt): beim nächsten «Anlässe anlegen» dasselbe Projekt
  // weiterverwenden statt ein zweites anzulegen. Schlüssel = erster Termin der Gruppe; dazu die schon angehängten.
  const createdRef = useRef<Map<string, string>>(new Map());
  const linkedRef = useRef<Set<string>>(new Set());
  const doneCount = useRef(0);
  const activeTypes = types.filter((type) => !type.archived_at);
  const defaultType = activeTypes.find((type) => type.system_key === "camp") ?? activeTypes.find((type) => type.system_key === "event") ?? activeTypes[0];

  useEffect(() => {
    setFailed(false);
    browserApiFetch<AdoptionCandidate[]>("/api/projects/adoption-candidates")
      .then((result) => {
        const list = result ?? [];
        setCandidates(list);
        setRows(Object.fromEntries(list.map((item) => [item.event_id, { chosen: false, title: item.title, typeId: defaultType?.id ?? "", group: item.event_id }])));
      })
      .catch(() => setFailed(true));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [round]);

  const chosen = (candidates ?? []).filter((item) => rows[item.event_id]?.chosen);
  const groups = useMemo(() => {
    const map = new Map<string, AdoptionCandidate[]>();
    for (const item of chosen) {
      const key = rows[item.event_id].group;
      map.set(key, [...(map.get(key) ?? []), item]);
    }
    return [...map.entries()];
  }, [chosen, rows]);

  const patch = (id: string, values: Partial<Row>) => setRows((current) => ({ ...current, [id]: { ...current[id], ...values } }));

  function merge() {
    if (chosen.length < 2) return;
    const lead = chosen[0].event_id;
    setRows((current) => {
      const next = { ...current };
      for (const item of chosen) next[item.event_id] = { ...next[item.event_id], group: lead };
      return next;
    });
  }

  function split(id: string) {
    patch(id, { group: id });
  }

  function splitAll(lead: string) {
    setRows((current) => Object.fromEntries(Object.entries(current).map(([id, row]) => [id, row.group === lead ? { ...row, group: id } : row])));
  }

  async function submit() {
    if (busy) return;
    setBusy(true);
    const finished: string[] = [];
    let failed = false;
    for (const [leadId, events] of groups) {
      const lead = rows[leadId] ?? rows[events[0].event_id];
      const period = groupPeriod(events);
      // Ein einmal angelegtes Projekt gehört zu seinem ersten Termin (auch wenn die Gruppe danach anders heisst)
      const key = events.map((event) => event.event_id).find((id) => createdRef.current.has(id)) ?? events[0].event_id;
      try {
        let projectId = createdRef.current.get(key) ?? null;
        if (!projectId) {
          const project = await browserApiFetch<ProjectRead>("/api/projects", {
            method: "POST",
            body: JSON.stringify({ title: lead.title.trim() || events[0].title, type_id: lead.typeId || null, start_date: period.start, end_date: period.end }),
          });
          if (!project) throw new Error(t("errors.saveFailed"));
          projectId = project.id;
          createdRef.current.set(key, projectId);
          doneCount.current += 1;
        }
        for (const event of events) {
          if (linkedRef.current.has(event.event_id)) continue;
          await browserApiFetch(`/api/projects/${projectId}/links`, { method: "POST", body: JSON.stringify({ kind: "event", item_id: event.event_id }) });
          linkedRef.current.add(event.event_id);
        }
        finished.push(...events.map((event) => event.event_id));
      } catch (error) {
        failed = true;
        showToast(`${lead.title}: ${apiErrorMessage(error, t, "errors", t("errors.saveFailed"))}`, "error");
      }
    }
    setBusy(false);
    if (!failed) {
      if (doneCount.current > 0) onDone(doneCount.current);
      return;
    }
    // Fertige Gruppen verschwinden aus der Liste; offene bleiben zum erneuten Versuch stehen
    if (finished.length) setCandidates((current) => (current ?? []).filter((item) => !finished.includes(item.event_id)));
  }

  function close() {
    // Schon Angelegtes meldet die Liste (neu laden), auch wenn der Dialog nach einem Teilfehler geschlossen wird
    if (doneCount.current > 0) onDone(doneCount.current);
    else onClose();
  }

  return (
    <Modal open size="l" title={t("adopt.title")} description={t("adopt.lead")} onClose={close}>
      <div className="project-adopt">
        <StatusBanner tone="info" message={t("adopt.unchanged")} />
        {!candidates ? (
          <LoadState failed={failed} onRetry={() => setRound((value) => value + 1)} />
        ) : candidates.length === 0 ? (
          <EmptyState
            title={t("adopt.emptyTitle")}
            description={t("adopt.empty")}
            actions={onCreate ? <button type="button" className="button-primary" onClick={onCreate}>{t("list.newEvent")}</button> : undefined}
          />
        ) : (
          <ul className="project-adopt-list">
            {candidates.map((item) => {
              const row = rows[item.event_id];
              if (!row) return null;
              const grouped = row.group !== item.event_id;
              const members = row.chosen && !grouped ? chosen.filter((other) => rows[other.event_id]?.group === item.event_id).length : 0;
              return (
                <li key={item.event_id} className={row.chosen ? "project-adopt-row project-adopt-row-chosen" : "project-adopt-row"}>
                  <label className="project-adopt-choice">
                    <input type="checkbox" checked={row.chosen} onChange={(event) => patch(item.event_id, { chosen: event.target.checked, ...(event.target.checked ? {} : { group: item.event_id }) })} />
                    <span className="project-adopt-event">
                      <strong>{item.title}</strong>
                      <span className="muted num">{formatDateRange(item.event_date, item.event_end_date)}</span>
                      <span className="muted">
                        {item.budgets.map((budget) => `${budget.book} · ${budget.fiscal_year}`).join(", ")}
                        {" · "}{t("adopt.bookings", { count: item.booking_count })}
                      </span>
                      {item.budgets.some((budget) => budget.year_closed) ? <span className="field-help">{t("adopt.closedYear")}</span> : null}
                    </span>
                  </label>
                  {members > 1 ? (
                    <div className="u-flex u-wrap u-gap-2 u-center project-adopt-merged">
                      <Badge variant="info">{t("adopt.merged", { count: members })}</Badge>
                      <button type="button" className="button-secondary button-ghost" onClick={() => splitAll(item.event_id)}>{t("adopt.split")}</button>
                    </div>
                  ) : null}
                  {row.chosen && !grouped ? (
                    <div className="project-adopt-fields">
                      <label className="field-stack">
                        <span className="field-label">{t("adopt.eventTitle")}</span>
                        <input value={row.title} maxLength={400} onChange={(event) => patch(item.event_id, { title: event.target.value })} />
                      </label>
                      <label className="field-stack">
                        <span className="field-label">{t("dialog.type")}</span>
                        <Select value={row.typeId} onChange={(event) => patch(item.event_id, { typeId: event.target.value })}>
                          {activeTypes.map((type) => <option key={type.id} value={type.id}>{projectTypeName(type, t)}</option>)}
                        </Select>
                      </label>
                    </div>
                  ) : null}
                  {row.chosen && grouped ? (
                    <div className="project-adopt-fields">
                      <span className="muted">{t("adopt.groupedInto", { title: rows[row.group]?.title ?? "" })}</span>
                      <button type="button" className="button-secondary button-ghost" onClick={() => split(item.event_id)}>{t("adopt.split")}</button>
                    </div>
                  ) : null}
                </li>
              );
            })}
          </ul>
        )}
        <p className="field-help">{t("adopt.financeHint")}</p>
      </div>
      <div className="modal-actions">
        <span className="muted num project-dialog-note">{t("adopt.chosen", { count: chosen.length })}</span>
        {candidates && candidates.length === 0 ? null : chosen.length >= 2 ? <button type="button" className="button-secondary" onClick={merge}>{t("adopt.merge")}</button> : null}
        <button type="button" className="button-ghost" onClick={close}>{t("adopt.later")}</button>
        <button type="button" className="button-primary" disabled={groups.length === 0 || busy} onClick={() => void submit()}>
          {t("adopt.submit", { count: groups.length })}
        </button>
      </div>
    </Modal>
  );
}
