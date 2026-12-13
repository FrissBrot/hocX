"use client";

// Dialog «Teilnehmende wählen» einer Sitzungsvorlage (1.16, Design «hocX Teilnehmende wählen»):
// kompakte Zeilen, Filter Alle/Ausgewählt/Nicht ausgewählt, Suche, Massenaktionen nur auf die
// sichtbare Liste und die Anwesenheit als Umschalter je Zeile. Änderungen sind ein Entwurf, bis
// «Speichern» sie per PUT /api/templates/{id}/participants schreibt; Schliessen mit Änderungen fragt nach.

import { Fragment, ReactNode, useEffect, useMemo, useState } from "react";
import { useTranslations } from "next-intl";

import { useParticipantSelectable } from "@/contexts/participant-date-context";
import { useConfirm } from "@/contexts/confirm-context";
import { useToast } from "@/contexts/toast-context";
import { browserApiFetch } from "@/lib/api/client";
import { ActionIcon } from "@/components/ui/action-icons";
import { Badge } from "@/components/ui/badge";
import { FilterTabs } from "@/components/ui/filter-tabs";
import { Modal } from "@/components/ui/modal";
import { SearchInput } from "@/components/ui/search-input";
import { avatarTone, participantInitials } from "@/lib/utils/avatar";
import type { ParticipantSummary } from "@/types/api";

export type TemplateParticipantAssignment = {
  participant_id: string;
  exclude_from_attendance: boolean;
};

export type ParticipantPickerFilter = "all" | "selected" | "unselected";

/** Treffer der Suche: Anzeigename, Vor-/Nachname und E-Mail, ohne Gross-/Kleinschreibung. */
export function matchesParticipantSearch(participant: ParticipantSummary, query: string): boolean {
  const needle = query.trim().toLowerCase();
  if (!needle) return true;
  return [participant.display_name, participant.first_name ?? "", participant.last_name ?? "", participant.email ?? ""]
    .join(" ")
    .toLowerCase()
    .includes(needle);
}

/** Anzahl Personen, deren Auswahl oder Anwesenheit vom gespeicherten Stand abweicht. */
export function countAssignmentChanges(saved: TemplateParticipantAssignment[], draft: TemplateParticipantAssignment[]): number {
  const before = new Map(saved.map((entry) => [entry.participant_id, entry.exclude_from_attendance]));
  const after = new Map(draft.map((entry) => [entry.participant_id, entry.exclude_from_attendance]));
  let changes = 0;
  for (const id of new Set([...before.keys(), ...after.keys()])) {
    if (before.has(id) !== after.has(id) || before.get(id) !== after.get(id)) changes += 1;
  }
  return changes;
}

/** Hebt die Suchtreffer im Namen hervor (<mark>), ohne den Text zu verändern. */
function highlight(text: string, query: string): ReactNode {
  const needle = query.trim().toLowerCase();
  if (!needle) return text;
  const parts: ReactNode[] = [];
  const lower = text.toLowerCase();
  let from = 0;
  let index = lower.indexOf(needle, from);
  while (index !== -1) {
    if (index > from) parts.push(text.slice(from, index));
    parts.push(<mark key={index}>{text.slice(index, index + needle.length)}</mark>);
    from = index + needle.length;
    index = lower.indexOf(needle, from);
  }
  if (from === 0) return text;
  parts.push(text.slice(from));
  return parts.map((part, key) => <Fragment key={key}>{part}</Fragment>);
}

type Props = {
  open: boolean;
  templateId: string;
  availableParticipants: ParticipantSummary[];
  /** Gespeicherter Stand; der Dialog arbeitet auf einer Kopie. */
  assignments: TemplateParticipantAssignment[];
  onClose: () => void;
  onSaved: (assignments: TemplateParticipantAssignment[]) => void;
};

export function TemplateParticipantsModal({ open, templateId, availableParticipants, assignments, onClose, onSaved }: Props) {
  const t = useTranslations("templates.participantPicker");
  const isParticipantSelectable = useParticipantSelectable();
  const confirm = useConfirm();
  const showToast = useToast();
  const [draft, setDraft] = useState<TemplateParticipantAssignment[]>(assignments);
  const [search, setSearch] = useState("");
  const [filter, setFilter] = useState<ParticipantPickerFilter>("all");
  const [saving, setSaving] = useState(false);

  // Beim Öffnen frisch vom gespeicherten Stand starten
  useEffect(() => {
    if (!open) return;
    setDraft(assignments);
    setSearch("");
    setFilter("all");
    // eslint-disable-next-line react-hooks/exhaustive-deps -- nur beim Öffnen übernehmen, nicht bei jedem Refresh
  }, [open]);

  const draftById = useMemo(() => new Map(draft.map((entry) => [entry.participant_id, entry])), [draft]);
  const selectable = useMemo(() => availableParticipants.filter(isParticipantSelectable), [availableParticipants, isParticipantSelectable]);
  const selectedCount = selectable.filter((participant) => draftById.has(participant.id)).length;
  const searched = useMemo(() => selectable.filter((participant) => matchesParticipantSearch(participant, search)), [selectable, search]);
  const visible = searched.filter((participant) =>
    filter === "all" ? true : filter === "selected" ? draftById.has(participant.id) : !draftById.has(participant.id)
  );
  const withoutAttendance = draft.filter((entry) => entry.exclude_from_attendance).length;
  const changes = useMemo(() => countAssignmentChanges(assignments, draft), [assignments, draft]);

  function toggleSelected(participantId: string, checked: boolean) {
    setDraft((current) =>
      checked
        ? current.some((entry) => entry.participant_id === participantId)
          ? current
          : [...current, { participant_id: participantId, exclude_from_attendance: false }]
        : current.filter((entry) => entry.participant_id !== participantId)
    );
  }

  function toggleAttendance(participantId: string) {
    setDraft((current) =>
      current.map((entry) => (entry.participant_id === participantId ? { ...entry, exclude_from_attendance: !entry.exclude_from_attendance } : entry))
    );
  }

  // Massenauswahl wirkt nur auf die sichtbare Liste; ausgewählt werden wie bisher nur aktive Personen
  function selectVisible() {
    setDraft((current) => {
      const present = new Set(current.map((entry) => entry.participant_id));
      const added = visible
        .filter((participant) => participant.is_active && !present.has(participant.id))
        .map((participant) => ({ participant_id: participant.id, exclude_from_attendance: false }));
      return added.length ? [...current, ...added] : current;
    });
  }

  function deselectVisible() {
    const hidden = new Set(visible.map((participant) => participant.id));
    setDraft((current) => current.filter((entry) => !hidden.has(entry.participant_id)));
  }

  async function requestClose() {
    if (saving) return;
    if (changes > 0) {
      const discard = await confirm({
        title: t("discardTitle"),
        message: t("discardMessage", { count: changes }),
        confirmLabel: t("discardConfirm"),
        cancelLabel: t("discardKeep"),
        tone: "danger",
      });
      if (!discard) return;
    }
    onClose();
  }

  async function save() {
    if (changes === 0) {
      onClose();
      return;
    }
    setSaving(true);
    try {
      await browserApiFetch(`/api/templates/${templateId}/participants`, {
        method: "PUT",
        body: JSON.stringify({
          participants: draft.map((entry) => ({
            participant_id: entry.participant_id,
            exclude_from_attendance: entry.exclude_from_attendance,
          })),
        }),
      });
      showToast(t("savedToast"), "success");
      onSaved(draft);
    } catch (error) {
      showToast(error instanceof Error ? error.message : t("saveFailed"), "error");
    } finally {
      setSaving(false);
    }
  }

  const filterOptions = [
    { value: "all" as const, label: t("filterAll"), count: selectable.length },
    { value: "selected" as const, label: t("filterSelected"), count: selectedCount },
    { value: "unselected" as const, label: t("filterUnselected"), count: selectable.length - selectedCount },
  ];

  return (
    <Modal
      open={open}
      onClose={() => void requestClose()}
      onEscape={requestClose}
      title={t("title")}
      description={t("description")}
      className="tpl-participants-modal"
      footer={
        <>
          <span className="tpl-participants-summary">
            <strong>{t("summarySelected", { count: draft.length })}</strong>
            <span className="muted">{t("summaryWithoutAttendance", { count: withoutAttendance })}</span>
            {changes > 0 ? <Badge variant="info" dot>{t("changes", { count: changes })}</Badge> : null}
          </span>
          <span className="u-flex u-gap-2">
            <button type="button" className="button-ghost" onClick={() => void requestClose()} disabled={saving}>
              {t("cancel")}
            </button>
            <button type="button" className="button-primary" onClick={() => void save()} disabled={saving}>
              {t("save")}
            </button>
          </span>
        </>
      }
    >
      <div className="tpl-participants-top">
        <div className="tpl-participants-tools">
          <SearchInput
            value={search}
            onChange={setSearch}
            placeholder={t("searchPlaceholder")}
            clearLabel={t("searchClear")}
            className="tpl-participants-search"
            autoFocus
          />
          <FilterTabs options={filterOptions} value={filter} onChange={setFilter} ariaLabel={t("filterLabel")} />
        </div>
        <div className="tpl-participants-bulk">
          <span className="muted" aria-live="polite">{t("visibleCount", { count: visible.length })}</span>
          <button type="button" className="button-secondary button-ghost" onClick={selectVisible} disabled={visible.length === 0}>
            {t("selectVisible")}
          </button>
          <button type="button" className="button-secondary button-ghost" onClick={deselectVisible} disabled={visible.length === 0}>
            {t("deselectVisible")}
          </button>
        </div>
        <p className="tpl-participants-legend muted">{t("attendanceLegend")}</p>
      </div>
      <div className="tpl-participants-body">
        {visible.length === 0 ? (
          <div className="tpl-participants-empty">
            <strong>{t("emptyTitle")}</strong>
            <span className="muted">{search.trim() ? t("emptySearchText") : t("emptyFilterText")}</span>
            <button type="button" className="button-secondary" onClick={() => (search.trim() ? setSearch("") : setFilter("all"))}>
              {search.trim() ? t("emptySearchReset") : t("emptyFilterReset")}
            </button>
          </div>
        ) : (
          <ul className="tpl-participants-list">
            {visible.map((participant) => {
              const assignment = draftById.get(participant.id);
              const checked = Boolean(assignment);
              const attends = checked && !assignment?.exclude_from_attendance;
              return (
                <li key={participant.id} className={`tpl-participant-row${checked ? " tpl-participant-row-on" : ""}`}>
                  <label className="tpl-participant-pick">
                    <input type="checkbox" checked={checked} onChange={(event) => toggleSelected(participant.id, event.target.checked)} />
                    <span className={`participant-avatar participant-avatar-tone-${avatarTone(participant.id)} tpl-participant-avatar`} aria-hidden="true">
                      {participantInitials(participant)}
                    </span>
                    <span className="tpl-participant-name">
                      <strong>{highlight(participant.display_name, search)}</strong>
                      {participant.email ? <small>{participant.email}</small> : <small className="tpl-participant-nomail">{t("noEmail")}</small>}
                    </span>
                  </label>
                  {checked ? (
                    <button
                      type="button"
                      className={`button-pill tpl-participant-attendance${attends ? " button-pill-active" : ""}`}
                      aria-pressed={attends}
                      aria-label={t("attendanceToggleLabel", { name: participant.display_name })}
                      onClick={() => toggleAttendance(participant.id)}
                    >
                      <ActionIcon name={attends ? "check" : "hide"} />
                      {attends ? t("attendanceOn") : t("attendanceOff")}
                    </button>
                  ) : null}
                </li>
              );
            })}
          </ul>
        )}
      </div>
    </Modal>
  );
}
