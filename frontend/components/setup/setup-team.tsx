"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import { useTranslations } from "next-intl";

import { Badge } from "@/components/ui/badge";
import { DataTable, DataToolbar } from "@/components/ui/data-table";
import { Modal } from "@/components/ui/modal";
import { StatTile } from "@/components/ui/stat-tile";
import { StatusBanner } from "@/components/ui/status-banner";
import { useToast } from "@/contexts/toast-context";
import { browserApiFetch } from "@/lib/api/client";
import { formatDate } from "@/lib/utils/format";
import type { SetupRemindResponse, SetupRemindResult, SetupTeam, SetupTeamMember } from "@/types/api";

/** Kann jetzt erinnert werden (Wochensperre aus dem Backend: can_remind_from in der Zukunft = gesperrt). */
export function canRemindNow(person: SetupTeamMember, now: Date = new Date()): boolean {
  return !person.can_remind_from || new Date(person.can_remind_from).getTime() <= now.getTime();
}

/** Wer überhaupt in der Liste «Erinnern» steht: nicht man selbst, und noch etwas offen. */
export function needsReminder(person: SetupTeamMember): boolean {
  if (person.is_self) return false;
  return person.invite === "pending" || person.steps_done < person.steps_total;
}

/**
 * Team-Ansicht der Einrichtung (Plan §3 /setup/team): Kennzahlen, Tabelle je Konto (Einladung
 * neutral «ausstehend»/«angenommen», zweiter Faktor und Kalender nur Ja/Nein) und das Modal
 * «Erinnern» (POST /setup/team/remind, Ergebnis je Person). Nur mit settings.manage +
 * access.manage - das Backend prüft, hier nur Benutzerführung.
 */
export function SetupTeamPanel({ initialTeam = null }: { initialTeam?: SetupTeam | null }) {
  const t = useTranslations("setupOverview.team");
  const showToast = useToast();
  const [team, setTeam] = useState<SetupTeam | null>(initialTeam);
  const [failed, setFailed] = useState(false);
  const [open, setOpen] = useState(false);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [results, setResults] = useState<Record<string, SetupRemindResult["result"]>>({});
  const [sending, setSending] = useState(false);

  const load = useCallback(async () => {
    try {
      setTeam(await browserApiFetch<SetupTeam>("/api/setup/team"));
      setFailed(false);
    } catch {
      setFailed(true);
    }
  }, []);

  useEffect(() => {
    if (initialTeam === null) void load();
  }, [initialTeam, load]);

  const candidates = useMemo(() => (team?.people ?? []).filter(needsReminder), [team]);

  if (!team) {
    return failed ? <StatusBanner tone="error" message={t("loadFailed")} /> : null;
  }

  const people = team.people;
  const total = people.length;
  const accepted = people.filter((person) => person.invite === "accepted");
  const finished = accepted.filter((person) => person.steps_total > 0 && person.steps_done >= person.steps_total).length;

  function openRemind() {
    setSelected(new Set(candidates.filter((person) => canRemindNow(person)).map((person) => person.person_id)));
    setResults({});
    setOpen(true);
  }

  function toggle(personId: string, checked: boolean) {
    setSelected((current) => {
      const next = new Set(current);
      if (checked) next.add(personId);
      else next.delete(personId);
      return next;
    });
  }

  async function send() {
    if (selected.size === 0) return;
    setSending(true);
    try {
      const response = await browserApiFetch<SetupRemindResponse>("/api/setup/team/remind", {
        method: "POST",
        body: JSON.stringify({ person_ids: [...selected] }),
      });
      const byPerson = Object.fromEntries((response?.results ?? []).map((entry) => [entry.person_id, entry.result]));
      setResults(byPerson);
      const sent = Object.values(byPerson).filter((result) => result === "sent").length;
      showToast(t("resultSummary", { sent }), sent > 0 ? "success" : "info");
      setSelected(new Set());
      await load();
    } catch (error) {
      showToast(error instanceof Error ? error.message : String(error), "error");
    } finally {
      setSending(false);
    }
  }

  const resultVariant = { sent: "success", too_soon: "warning", not_eligible: "neutral" } as const;

  return (
    <section className="setup-team" aria-labelledby="setup-team-title">
      <div className="setup-overview-group-head">
        <div>
          <h2 id="setup-team-title" className="setup-overview-group-title">{t("title")}</h2>
          <p className="muted">{t("description")}</p>
        </div>
        <button type="button" className="button-secondary" onClick={openRemind} disabled={candidates.length === 0}>
          {t("remind")}
        </button>
      </div>
      <section className="setup-team-kpis" aria-label={t("kpiLabel")}>
        <StatTile label={t("kpiAccepted")} value={`${accepted.length}/${total}`} />
        <StatTile label={t("kpiMfa")} value={`${people.filter((person) => person.mfa).length}/${total}`} />
        <StatTile label={t("kpiCalendar")} value={`${people.filter((person) => person.calendar).length}/${total}`} />
        <StatTile label={t("kpiFinished")} value={`${finished}/${total}`} />
      </section>
      <DataTable
        className="setup-team-table"
        columns={[
          { key: "person", label: t("colPerson") },
          { key: "invite", label: t("colInvite") },
          { key: "mfa", label: t("colMfa") },
          { key: "calendar", label: t("colCalendar") },
          { key: "progress", label: t("colProgress") },
        ]}
        emptyMessage={t("empty")}
      >
        {people.map((person) => (
          <tr key={person.person_id}>
            <td>
              <span className="setup-team-name">
                {person.display_name}
                {person.is_self ? <Badge variant="neutral">{t("you")}</Badge> : null}
              </span>
            </td>
            <td>
              <Badge variant={person.invite === "accepted" ? "success" : "warning"} dot>
                {person.invite === "accepted" ? t("accepted") : t("pending")}
              </Badge>
            </td>
            <td>
              <Badge variant={person.mfa ? "success" : "neutral"} dot>{person.mfa ? t("yes") : t("no")}</Badge>
            </td>
            <td>
              <Badge variant={person.calendar ? "success" : "neutral"} dot>{person.calendar ? t("connected") : t("no")}</Badge>
            </td>
            <td>
              {person.steps_total > 0 ? (
                <span className="setup-team-progress">
                  <progress className="setup-team-bar" max={person.steps_total} value={person.steps_done} aria-hidden="true" />
                  <span>{t("progress", { done: person.steps_done, total: person.steps_total })}</span>
                </span>
              ) : (
                <span className="muted">{t("progressNone")}</span>
              )}
            </td>
          </tr>
        ))}
      </DataTable>

      <Modal open={open} title={t("remindTitle")} description={t("remindDescription")} onClose={() => setOpen(false)}>
        {candidates.length === 0 ? (
          <p className="muted">{t("remindNobody")}</p>
        ) : (
          <ul className="setup-remind-list">
            {candidates.map((person) => {
              const lockedUntil = !canRemindNow(person) && person.can_remind_from ? formatDate(person.can_remind_from) : null;
              const result = results[person.person_id];
              return (
                <li key={person.person_id} className="setup-remind-row">
                  <label className="checkbox-row setup-remind-label">
                    <input
                      type="checkbox"
                      checked={selected.has(person.person_id)}
                      disabled={lockedUntil !== null || sending}
                      onChange={(event) => toggle(person.person_id, event.target.checked)}
                      aria-label={t("remindSelectLabel", { name: person.display_name })}
                    />
                    <span className="setup-remind-name">{person.display_name}</span>
                  </label>
                  <span className="muted setup-remind-open">
                    {person.invite === "pending" ? t("remindInvite") : t("remindOpen", { count: person.steps_total - person.steps_done })}
                    {lockedUntil ? ` · ${t("remindFrom", { date: lockedUntil })}` : ""}
                  </span>
                  {result ? <Badge variant={resultVariant[result]}>{t(`result.${result}`)}</Badge> : null}
                </li>
              );
            })}
          </ul>
        )}
        <div className="modal-actions">
          <button type="button" className="button-ghost" onClick={() => setOpen(false)}>
            {t("cancel")}
          </button>
          <button type="button" className="button-primary" onClick={() => void send()} disabled={selected.size === 0 || sending}>
            {t("remindSend", { count: selected.size })}
          </button>
        </div>
      </Modal>
    </section>
  );
}
