"use client";

import "@/app/styles/time.css";

import { useEffect, useMemo, useState } from "react";
import { useTranslations } from "next-intl";

import { TimeStatusBadge, isEditable } from "@/components/time/time-status";
import { useTimeError, type TimeBase } from "@/components/time/use-time-base";
import { DateInput } from "@/components/ui/date-input";
import { Modal } from "@/components/ui/modal";
import { SearchableSelect } from "@/components/ui/searchable-select";
import { SegmentedControl } from "@/components/ui/segmented-control";
import { StatusBanner } from "@/components/ui/status-banner";
import { Switch } from "@/components/ui/switch";
import { TimeInput } from "@/components/ui/time-input";
import { useConfirm } from "@/contexts/confirm-context";
import { useToast } from "@/contexts/toast-context";
import { useContentIsMobile } from "@/lib/hooks/use-is-mobile";
import { batch, createEntry, deleteEntry, updateEntry } from "@/lib/time/api";
import { formatClock, formatHours, localToday, parseDuration, spanMinutes } from "@/lib/time/duration";
import type { TimeEntry, TimeEntryInput, TimeProjectOption } from "@/lib/time/types";
import { formatDate } from "@/lib/utils/format";
import { formatTimeValue } from "@/lib/utils/time";

export type ProxyPerson = { id: string; name: string };

/** Vorbelegung beim Neuerfassen (Zeile des Wochenblatts, Projektakte, Vorschlag aus Termin). */
export type TimeEntryPreset = {
  projectId?: string | null;
  activityId?: string | null;
  workDate?: string;
  minutes?: number | null;
  description?: string;
  personId?: string | null;
};

const QUICK = [15, 30, 60, 120, 240];

type Props = {
  base: TimeBase;
  /** Bestehender Eintrag oder null für «neu» */
  entry: TimeEntry | null;
  preset?: TimeEntryPreset;
  /** Projekt fest (Reiter «Zeit» der Projektakte) */
  fixedProjectId?: string | null;
  /** Personen ohne Login, für die die Leitung erfassen darf (nur mit «Zeit freigeben») */
  proxyPeople?: ProxyPerson[];
  /** Id des eigenen Kontos (Erfassung für sich selbst) */
  ownUserId?: string | null;
  canTrack: boolean;
  /** Projekte, deren Zeit zuletzt erfasst wurde (zuerst in der Auswahl) */
  recentProjectIds?: string[];
  onClose: () => void;
  /** Gespeichert/gelöscht/zurückgezogen: Liste neu laden */
  onChanged: () => void;
};

function initialMode(entry: TimeEntry | null): "duration" | "span" {
  return entry?.start_time ? "span" : "duration";
}

/**
 * Dialog «Zeit erfassen» bzw. Eintrag bearbeiten (Briefs 72/73): Projekt, Tätigkeit, Datum, Dauer oder von/bis
 * mit Pause, Text, «verrechenbar». Auf dem Handy als Blatt von unten mit Schnelltasten. Eingereichte,
 * freigegebene und verrechnete Einträge sind nur lesbar (Grund im Banner); Eingereichtes lässt sich zurückziehen.
 * Keine Stoppuhr, kein Standort. Gerundet wird nur im Backend (rounded_minutes).
 */
export function TimeEntryDialog({ base, entry, preset, fixedProjectId, proxyPeople = [], ownUserId, canTrack, recentProjectIds = [], onClose, onChanged }: Props) {
  const t = useTranslations("time");
  const tCommon = useTranslations("common");
  const showToast = useToast();
  const confirm = useConfirm();
  const errorText = useTimeError();
  const isMobile = useContentIsMobile();

  const [projectId, setProjectId] = useState<string | null>(entry?.project?.id ?? fixedProjectId ?? preset?.projectId ?? null);
  const [activityId, setActivityId] = useState<string | null>(entry?.activity?.id ?? preset?.activityId ?? null);
  const [workDate, setWorkDate] = useState(entry?.work_date ?? preset?.workDate ?? localToday());
  const [mode, setMode] = useState<"duration" | "span">(initialMode(entry));
  const [durationText, setDurationText] = useState(() => {
    const minutes = entry ? entry.minutes : preset?.minutes;
    return minutes ? formatClock(minutes) : "";
  });
  const [start, setStart] = useState(formatTimeValue(entry?.start_time));
  const [end, setEnd] = useState(formatTimeValue(entry?.end_time));
  const [pauseText, setPauseText] = useState(entry?.break_minutes ? String(entry.break_minutes) : "");
  const [description, setDescription] = useState(entry?.description ?? preset?.description ?? "");
  const [billable, setBillable] = useState<boolean>(entry?.billable ?? true);
  const [billableTouched, setBillableTouched] = useState(entry !== null);
  const [personId, setPersonId] = useState<string | null>(entry ? entry.person.id : preset?.personId ?? null);
  const [busy, setBusy] = useState(false);
  const [saveError, setSaveError] = useState<string | null>(null);

  // Backend sagt, ob diese Person ändern darf (z. B. nicht den Entwurf einer anderen Person); ältere Antworten ohne Feld: Status
  const editable = entry === null || (entry.can_edit ?? isEditable(entry));
  const locked = base.isLocked(workDate) || (entry !== null && base.isLocked(entry.work_date));
  const readOnly = !editable || locked || !canTrack;
  const activeActivities = base.activities.filter((activity) => activity.archived_at === null || activity.id === activityId);
  const activity = base.activityById(activityId);

  // Standard «verrechenbar» folgt der Tätigkeit, solange niemand den Schalter selbst bewegt hat
  useEffect(() => {
    if (!billableTouched && activity) setBillable(activity.billable_default);
  }, [activity, billableTouched]);

  const projectOptions = useMemo(() => {
    const open = base.projects.filter((project) => project.open || project.id === projectId);
    const recent = recentProjectIds.map((id) => open.find((project) => project.id === id)).filter((p): p is TimeProjectOption => Boolean(p));
    return [...recent, ...open.filter((project) => !recentProjectIds.includes(project.id))];
  }, [base.projects, projectId, recentProjectIds]);

  const project = base.projectById(projectId);
  // Handy: zuletzt benutzte Projekte zuerst als Auswahl, «Alle Projekte» öffnet die Suche
  const [showAllProjects, setShowAllProjects] = useState(false);
  const recentOptions = isMobile && entry === null && !fixedProjectId
    ? projectOptions.filter((option) => recentProjectIds.includes(option.id)).slice(0, 3) : [];
  const pickRecent = recentOptions.length > 0 && !showAllProjects && (projectId === null || recentOptions.some((option) => option.id === projectId));
  const pause = pauseText.trim() === "" ? 0 : Number(pauseText);
  const minutes = mode === "duration" ? parseDuration(durationText) : Number.isInteger(pause) && pause >= 0 ? spanMinutes(start, end, pause) : null;
  const unit = base.settings?.rounding_unit ?? 15;
  // «Text ist Pflicht» (Einstellungen › Zeit): der Server prüft es selbst, hier nur Benutzerführung
  const textRequired = Boolean(base.settings?.text_required);
  const valid = Boolean(projectId && activityId && workDate && minutes) && (!textRequired || description.trim().length > 0);
  const proxyOptions: ProxyPerson[] = [{ id: "", name: t("entry.self") }, ...proxyPeople];
  const canProxy = entry === null && proxyPeople.length > 0;

  function step(delta: number) {
    const current = parseDuration(durationText) ?? 0;
    const next = Math.max(15, Math.min(1440, current + delta));
    setDurationText(formatClock(next));
  }

  function payload(): TimeEntryInput {
    const body: TimeEntryInput = {
      project_id: projectId ?? undefined,
      activity_id: activityId ?? undefined,
      work_date: workDate,
      billable,
      description: description.trim() || null,
    };
    if (mode === "duration") {
      body.minutes = minutes;
      body.start_time = null;
      body.end_time = null;
      body.break_minutes = null;
    } else {
      body.start_time = start;
      body.end_time = end;
      body.break_minutes = pause;
    }
    if (entry === null && personId && personId !== ownUserId) body.person_id = personId;
    return body;
  }

  async function save(next: boolean) {
    if (!valid || busy) return;
    setBusy(true);
    setSaveError(null);
    try {
      if (entry) await updateEntry(entry, payload());
      else await createEntry(payload());
      showToast(t("entry.saved"), "success");
      onChanged();
      if (next) {
        // «Speichern und weiter»: Projekt, Tätigkeit und Datum bleiben, Dauer und Text leer
        setDurationText("");
        setStart("");
        setEnd("");
        setPauseText("");
        setDescription("");
      } else {
        onClose();
      }
    } catch (error) {
      setSaveError(errorText(error));
    } finally {
      setBusy(false);
    }
  }

  async function remove() {
    if (!entry) return;
    const ok = await confirm({ message: t("entry.deleteConfirm"), tone: "danger", confirmLabel: t("entry.delete") });
    if (!ok) return;
    setBusy(true);
    try {
      await deleteEntry(entry.id);
      showToast(t("entry.deleted"), "success");
      onChanged();
      onClose();
    } catch (error) {
      showToast(errorText(error), "error");
    } finally {
      setBusy(false);
    }
  }

  async function withdraw() {
    if (!entry) return;
    setBusy(true);
    try {
      await batch("withdraw", [entry.id]);
      showToast(t("entry.withdrawn"), "success");
      onChanged();
      onClose();
    } catch (error) {
      showToast(errorText(error), "error");
    } finally {
      setBusy(false);
    }
  }

  const title = entry === null ? t("entry.createTitle") : readOnly ? t("entry.viewTitle") : t("entry.editTitle");
  const context = entry ? [entry.project ? `${entry.project.number} · ${entry.project.title}` : t("entry.hiddenProject"), formatDate(entry.work_date)].join(" · ") : undefined;

  const footer = (
    <div className="modal-actions time-dialog-actions">
      {entry && editable && !locked && canTrack ? (
        <button type="button" className="button-danger time-dialog-delete" onClick={() => void remove()} disabled={busy}>
          {t("entry.delete")}
        </button>
      ) : null}
      {entry?.status === "submitted" && !locked && canTrack ? (
        <button type="button" className="button-secondary time-dialog-delete" onClick={() => void withdraw()} disabled={busy}>
          {t("entry.withdraw")}
        </button>
      ) : null}
      <button type="button" className="button-ghost" onClick={onClose} disabled={busy}>
        {readOnly ? tCommon("close") : tCommon("cancel")}
      </button>
      {!readOnly && entry === null ? (
        <button type="button" className="button-secondary" onClick={() => void save(true)} disabled={!valid || busy}>
          {t("entry.saveNext")}
        </button>
      ) : null}
      {!readOnly ? (
        <button type="button" className="button-primary" onClick={() => void save(false)} disabled={!valid || busy} data-help-id="time.entry.save">
          {busy ? t("entry.saving") : t("entry.save")}
        </button>
      ) : null}
    </div>
  );

  return (
    <Modal open title={title} description={context} onClose={onClose} size={isMobile ? "sheet" : "m"} icon="calendar" footer={footer} className="time-entry-dialog">
      <div className="grid time-entry-form">
        {entry ? (
          <div className="u-flex u-gap-2 u-wrap">
            <TimeStatusBadge status={entry.status} />
            {entry.entered_by_other ? <span className="muted">{t("entry.enteredByOther")}</span> : null}
          </div>
        ) : null}
        {entry?.status === "rejected" && entry.reject_reason ? (
          <StatusBanner tone="error" message={t("entry.rejectedBanner", { reason: entry.reject_reason })} />
        ) : null}
        {entry && !editable ? <StatusBanner tone="info" message={t(`entry.readOnly.${entry.status}`)} /> : null}
        {locked ? <StatusBanner tone="info" message={t("entry.monthLocked")} /> : null}
        {entry?.corrected_at && entry.correction_reason ? (
          <StatusBanner tone="neutral" message={t("entry.corrected", { reason: entry.correction_reason })} />
        ) : null}
        {saveError ? <StatusBanner tone="error" message={saveError} /> : null}

        {canProxy ? (
          <label className="field-stack">
            <span className="field-label">{t("entry.person")}</span>
            <SearchableSelect
              options={proxyOptions}
              getId={(option) => option.id}
              getLabel={(option) => option.name}
              value={personId ?? ""}
              onChange={(option) => setPersonId(option?.id || null)}
              disabled={readOnly}
            />
            <span className="field-help">{t("entry.personHelp")}</span>
          </label>
        ) : null}

        {pickRecent ? (
          <fieldset className="field-stack time-fieldset">
            <legend className="time-recent-head">
              <span className="field-label">{t("entry.project")}</span>
              <button type="button" className="button-ghost" onClick={() => setShowAllProjects(true)}>{t("entry.allProjects")}</button>
            </legend>
            <div className="time-recent-list">
              {recentOptions.map((option) => (
                <label key={option.id} className="time-recent-option">
                  <input type="radio" name="time-recent-project" checked={projectId === option.id} onChange={() => setProjectId(option.id)} disabled={readOnly} />
                  <span className="time-recent-text">
                    <strong>{option.number} · {option.title}</strong>
                    <span className="muted">{t("entry.recentUsed")}</span>
                  </span>
                </label>
              ))}
            </div>
          </fieldset>
        ) : (
        <label className="field-stack">
          <span className="field-label">{t("entry.project")}</span>
          <SearchableSelect
            options={projectOptions}
            getId={(option) => option.id}
            getLabel={(option) => `${option.number} · ${option.title}`}
            value={projectId}
            onChange={(option) => setProjectId(option?.id ?? null)}
            placeholder={t("entry.projectPlaceholder")}
            emptyLabel={t("entry.noProjects")}
            disabled={readOnly || Boolean(fixedProjectId) || (entry !== null && entry.project === null)}
          />
          {project && !project.open ? <span className="field-help">{t("entry.projectClosed")}</span> : null}
        </label>
        )}

        <fieldset className="field-stack time-fieldset">
          <legend className="field-label">{t("entry.activity")}</legend>
          {activeActivities.length === 0 ? <p className="field-help">{t("entry.noActivities")}</p> : null}
          <div className="u-flex u-gap-2 u-wrap time-activity-chips">
            {activeActivities.map((option) => (
              <button
                key={option.id}
                type="button"
                className={option.id === activityId ? "button-pill button-pill-active" : "button-pill"}
                aria-pressed={option.id === activityId}
                onClick={() => setActivityId(option.id)}
                disabled={readOnly}
              >
                {option.name}
              </button>
            ))}
          </div>
        </fieldset>

        <label className="field-stack">
          <span className="field-label">{t("entry.date")}</span>
          <DateInput value={workDate} onChange={setWorkDate} max={localToday()} disabled={readOnly} />
        </label>

        <SegmentedControl
          options={[{ value: "duration", label: t("entry.modeDuration") }, { value: "span", label: t("entry.modeSpan") }]}
          value={mode}
          onChange={(value) => setMode(value)}
          aria-label={t("entry.modeLabel")}
        />

        {mode === "duration" ? (
          <div className="field-stack">
            <label className="field-stack">
              <span className="field-label">{t("entry.duration")}</span>
              <input
                inputMode="decimal"
                value={durationText}
                onChange={(event) => setDurationText(event.target.value)}
                onBlur={() => {
                  const parsed = parseDuration(durationText);
                  if (parsed) setDurationText(formatClock(parsed));
                }}
                aria-invalid={durationText.trim() !== "" && parseDuration(durationText) === null}
                aria-describedby="time-duration-help"
                disabled={readOnly}
              />
              <span className="field-help" id="time-duration-help">{t("entry.durationHelp")}</span>
            </label>
            {!readOnly ? (
              <div className="time-quick" role="group" aria-label={t("entry.quickLabel")}>
                {QUICK.map((value) => (
                  <button key={value} type="button" className="button-secondary time-quick-button" onClick={() => setDurationText(formatClock(value))}>
                    {formatClock(value)}
                  </button>
                ))}
                <button type="button" className="button-secondary time-quick-button" onClick={() => step(-15)} aria-label={t("entry.minus")}>−</button>
                <button type="button" className="button-secondary time-quick-button" onClick={() => step(15)} aria-label={t("entry.plus")}>+</button>
              </div>
            ) : null}
          </div>
        ) : (
          <div className="time-span">
            <label className="field-stack">
              <span className="field-label">{t("entry.from")}</span>
              <TimeInput value={start} onChange={setStart} disabled={readOnly} />
            </label>
            <label className="field-stack">
              <span className="field-label">{t("entry.to")}</span>
              <TimeInput value={end} onChange={setEnd} disabled={readOnly} />
            </label>
            <label className="field-stack">
              <span className="field-label">{t("entry.pause")}</span>
              <input inputMode="numeric" value={pauseText} onChange={(event) => setPauseText(event.target.value.replace(/[^\d]/g, ""))} disabled={readOnly} />
            </label>
          </div>
        )}

        {minutes ? (
          <p className="field-help time-result" aria-live="polite">
            {t("entry.result", { hours: formatHours(minutes), clock: formatClock(minutes) })}
            {entry && entry.minutes === minutes ? ` · ${t("entry.rounded", { hours: formatHours(entry.rounded_minutes) })}` : ""}
          </p>
        ) : null}

        <label className="field-stack">
          <span className="field-label">{textRequired ? t("entry.descriptionRequired") : t("entry.description")}</span>
          <textarea value={description} onChange={(event) => setDescription(event.target.value)} maxLength={2000} rows={3} disabled={readOnly}
            required={textRequired} aria-required={textRequired} />
        </label>

        <Switch
          checked={billable}
          onChange={(value) => {
            setBillable(value);
            setBillableTouched(true);
          }}
          label={t("entry.billable")}
          disabled={readOnly}
        />
        <p className="field-help">{t(unit === 6 ? "roundingHint6" : "roundingHint15")}</p>
      </div>
    </Modal>
  );
}
