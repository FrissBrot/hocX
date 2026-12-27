"use client";

import { useEffect, useMemo, useState } from "react";
import { useTranslations } from "next-intl";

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
export function ProjectAdoptDialog({ types, onClose, onDone }: { types: ProjectTypeRead[]; onClose: () => void; onDone: (count: number) => void }) {
  const t = useTranslations("projects");
  const showToast = useToast();
  const [candidates, setCandidates] = useState<AdoptionCandidate[] | null>(null);
  const [failed, setFailed] = useState(false);
  const [round, setRound] = useState(0);
  const [rows, setRows] = useState<Record<string, Row>>({});
  const [busy, setBusy] = useState(false);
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

  async function submit() {
    setBusy(true);
    let created = 0;
    for (const [leadId, events] of groups) {
      const lead = rows[leadId] ?? rows[events[0].event_id];
      const period = groupPeriod(events);
      try {
        const project = await browserApiFetch<ProjectRead>("/api/projects", {
          method: "POST",
          body: JSON.stringify({ title: lead.title.trim() || events[0].title, type_id: lead.typeId || null, start_date: period.start, end_date: period.end }),
        });
        if (!project) continue;
        for (const event of events) {
          await browserApiFetch(`/api/projects/${project.id}/links`, { method: "POST", body: JSON.stringify({ kind: "event", item_id: event.event_id }) });
        }
        created += 1;
      } catch (error) {
        showToast(`${lead.title}: ${apiErrorMessage(error, t, "errors", t("errors.saveFailed"))}`, "error");
      }
    }
    setBusy(false);
    if (created > 0) onDone(created);
  }

  return (
    <Modal open size="l" title={t("adopt.title")} description={t("adopt.lead")} onClose={onClose}>
      <div className="project-adopt">
        <StatusBanner tone="info" message={t("adopt.unchanged")} />
        {!candidates ? (
          <LoadState failed={failed} onRetry={() => setRound((value) => value + 1)} />
        ) : candidates.length === 0 ? (
          <p className="muted">{t("adopt.empty")}</p>
        ) : (
          <ul className="project-adopt-list">
            {candidates.map((item) => {
              const row = rows[item.event_id];
              if (!row) return null;
              const grouped = row.group !== item.event_id;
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
        {chosen.length >= 2 ? <button type="button" className="button-secondary" onClick={merge}>{t("adopt.merge")}</button> : null}
        <button type="button" className="button-ghost" onClick={onClose}>{t("adopt.later")}</button>
        <button type="button" className="button-primary" disabled={groups.length === 0 || busy} onClick={() => void submit()}>
          {t("adopt.submit", { count: groups.length })}
        </button>
      </div>
    </Modal>
  );
}
