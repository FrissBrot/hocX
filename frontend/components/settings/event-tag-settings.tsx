"use client";

// Einstellungen › Termine › «Vorgaben je Terminart» (1.19, Nutzer-Entscheid 28.12.): Oberfläche für die
// Tag-Konfiguration (`tenant.tag_config_json`, GET/PATCH /api/tag-config). Je Terminart (= Tag der Termine):
// Farbe, «wichtig», Anwesenheit/Einladungskreis/Anmeldefrist für neue Termine ohne Protokoll und die
// Erinnerungs-Übersteuerung (Issue 747). Auflösung: Termin > Sitzungsvorlage/Terminart > Organisation - sie steht
// als Hinweis über der Tabelle und bei der Erinnerung als «Ohne eigene Zeitpunkte gilt …». Ändern: wie die
// übrigen Termin-Einstellungen (settings.manage).
import { useCallback, useEffect, useMemo, useState } from "react";
import { useTranslations } from "next-intl";

import {
  MAX_REMINDER_TIMES,
  ReminderAudienceSelect,
  ReminderTimesEditor,
  type ReminderAudience,
} from "@/components/settings/reminder-times-editor";
import { ProfileSection } from "@/components/settings/profile-section";
import { Badge } from "@/components/ui/badge";
import { DataTable } from "@/components/ui/data-table";
import { Modal, ModalSaveForm } from "@/components/ui/modal";
import { SearchableSelect } from "@/components/ui/searchable-select";
import { Select } from "@/components/ui/select";
import { StatusBanner } from "@/components/ui/status-banner";
import { Switch } from "@/components/ui/switch";
import { TAG_COLORS } from "@/components/ui/tag-input";
import { useToast } from "@/contexts/toast-context";
import { browserApiFetch } from "@/lib/api/client";
import { DEADLINE_HOURS, type CircleRef } from "@/lib/attendance/api";

type Reminder = { days: number[]; audience: ReminderAudience | null };
type TagEntry = {
  color?: string;
  important?: boolean;
  attendance?: boolean;
  invitation_circle_id?: string;
  rsvp_deadline_hours?: number;
  reminder?: Reminder;
};
type TagRow = { tag: string; event_count: number; next_date: string | null };
type OrgReminders = { enabled: boolean; days: number[]; audience: ReminderAudience };

type Draft = {
  color: string;
  important: boolean;
  attendance: boolean;
  circleId: string;
  deadline: number | null;
  reminder: Reminder | null;
};

const NO_DEADLINE = "none";

function toDraft(entry: TagEntry | undefined): Draft {
  return {
    color: entry?.color ?? "",
    important: !!entry?.important,
    attendance: !!entry?.attendance,
    circleId: entry?.invitation_circle_id ?? "",
    deadline: typeof entry?.rsvp_deadline_hours === "number" && entry.rsvp_deadline_hours >= 0 ? entry.rsvp_deadline_hours : null,
    reminder: entry?.reminder ?? null,
  };
}

/** Nur geänderte Felder an das PATCH schicken: so entstehen keine leeren Einträge für unveränderte Terminarten. */
export function buildTagPatch(entry: TagEntry | undefined, draft: Draft): Record<string, unknown> {
  const before = toDraft(entry);
  const patch: Record<string, unknown> = {};
  if (draft.color !== before.color) patch.color = draft.color;
  if (draft.important !== before.important) patch.important = draft.important;
  if (draft.attendance !== before.attendance) patch.attendance = draft.attendance;
  if (draft.circleId !== before.circleId) patch.invitation_circle_id = draft.circleId;
  if (draft.deadline !== before.deadline) patch.rsvp_deadline_hours = draft.deadline ?? -1;
  if (JSON.stringify(draft.reminder) !== JSON.stringify(before.reminder)) patch.reminder = draft.reminder;
  return patch;
}

function deadlineLabel(t: ReturnType<typeof useTranslations>, hours: number): string {
  return hours === 0 ? t("deadlineStart") : t("deadlineHours", { count: hours });
}

export function EventTagSettings() {
  const t = useTranslations("eventTagDefaults");
  const tReminder = useTranslations("eventReminders");
  const tCommon = useTranslations("common");
  const showToast = useToast();
  const [config, setConfig] = useState<Record<string, TagEntry>>({});
  const [rows, setRows] = useState<TagRow[] | null>(null);
  const [org, setOrg] = useState<OrgReminders | null>(null);
  const [circles, setCircles] = useState<CircleRef[] | null>(null);
  const [failed, setFailed] = useState(false);
  const [editing, setEditing] = useState<string | null>(null);
  const [draft, setDraft] = useState<Draft>(toDraft(undefined));
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    let active = true;
    Promise.all([
      browserApiFetch<Record<string, TagEntry>>("/api/tag-config"),
      browserApiFetch<TagRow[]>("/api/tag-config/tags"),
    ])
      .then(([cfg, tags]) => {
        if (!active) return;
        setConfig(cfg ?? {});
        setRows(tags ?? []);
      })
      .catch(() => active && setFailed(true));
    browserApiFetch<OrgReminders>("/api/event-reminder-settings").then((value) => active && setOrg(value)).catch(() => {});
    browserApiFetch<CircleRef[]>("/api/attendance/circles").then((value) => active && setCircles(value)).catch(() => {});
    return () => {
      active = false;
    };
  }, []);

  const orgSummary = useMemo(() => {
    if (!org) return "";
    if (!org.enabled) return t("orgOff");
    return t("orgOn", {
      times: org.days.map((day) => tReminder("dayOption", { count: day })).join(", "),
      audience: tReminder(`audience.${org.audience}`),
    });
  }, [org, t, tReminder]);

  const reminderText = useCallback((reminder: Reminder | undefined) => (
    reminder ? reminder.days.map((day) => tReminder("dayOption", { count: day })).join(", ") : ""
  ), [tReminder]);

  function open(tag: string) {
    setDraft(toDraft(config[tag]));
    setEditing(tag);
  }

  async function save() {
    if (editing === null) return;
    const patch = buildTagPatch(config[editing], draft);
    if (Object.keys(patch).length === 0) {
      setEditing(null);
      return;
    }
    setSaving(true);
    try {
      const saved = await browserApiFetch<Record<string, TagEntry>>("/api/tag-config", {
        method: "PATCH",
        body: JSON.stringify({ [editing]: patch }),
      });
      setConfig(saved ?? {});
      showToast(t("saved"), "success");
      setEditing(null);
    } catch (error) {
      showToast(error instanceof Error && error.message ? error.message : t("saveFailed"), "error");
    } finally {
      setSaving(false);
    }
  }

  const editedRow = rows?.find((row) => row.tag === editing);
  const selectedCircle = circles?.find((circle) => circle.id === draft.circleId) ?? null;
  const dirty = editing !== null && Object.keys(buildTagPatch(config[editing], draft)).length > 0;

  return (
    <ProfileSection id="event-tags" title={t("title")} description={t("description")}>
      <div className="field-stack" data-help-id="settings.event_tag_defaults">
        <span className="field-label">{t("resolution.title")}</span>
        <ol className="event-tag-resolution">
          <li>{t("resolution.event")}</li>
          <li>{t("resolution.type")}</li>
          <li>{t("resolution.org")}</li>
        </ol>
      </div>
      {failed ? <StatusBanner tone="error" message={t("loadFailed")} /> : null}
      <DataTable
        className="event-tag-table"
        columns={[
          { key: "type", label: t("columnType") },
          { key: "events", label: t("columnEvents"), numeric: true },
          { key: "attendance", label: t("columnAttendance") },
          { key: "reminder", label: t("columnReminder") },
          { key: "actions", label: t("columnActions") },
        ]}
        emptyMessage={rows === null ? (failed ? "" : t("loading")) : t("empty")}
      >
        {(rows ?? []).map((row) => {
          const entry = config[row.tag];
          return (
            <tr key={row.tag}>
              <td className="event-tag-name" data-label={t("columnType")}>
                {entry?.color ? <span className="tag-color-dot" style={{ background: entry.color }} aria-hidden="true" /> : null}
                <span>{row.tag}</span>
                {entry?.important ? <Badge variant="warning">{t("important")}</Badge> : null}
              </td>
              <td className="num num-end" data-label={t("columnEvents")}>{row.event_count}</td>
              <td data-label={t("columnAttendance")}>
                {entry?.attendance === undefined ? <span className="muted">{t("unset")}</span> : (
                  <Badge variant={entry.attendance ? "success" : "neutral"}>{entry.attendance ? t("attendanceOn") : t("attendanceOff")}</Badge>
                )}
              </td>
              <td data-label={t("columnReminder")}>
                {entry?.reminder ? <Badge variant="info">{reminderText(entry.reminder)}</Badge> : <span className="muted">{t("fromOrg")}</span>}
              </td>
              <td data-label={t("columnActions")}>
                <button type="button" className="button-secondary" onClick={() => open(row.tag)} aria-label={t("editFor", { tag: row.tag })}>
                  {tCommon("edit")}
                </button>
              </td>
            </tr>
          );
        })}
      </DataTable>
      <span className="field-help">{t("help")}</span>

      <Modal
        open={editing !== null}
        size="m"
        title={t("dialogTitle", { tag: editing ?? "" })}
        description={editedRow ? t("dialogContext", { count: editedRow.event_count }) : undefined}
        onClose={() => setEditing(null)}
        footerStart={dirty ? <span className="muted" role="status">{t("unsaved")}</span> : undefined}
        footer={
          <div className="modal-actions">
            <button type="button" className="button-ghost" onClick={() => setEditing(null)}>{tCommon("cancel")}</button>
            <button type="submit" form="event-tag-form" className="button-primary" disabled={saving || !dirty}>{t("save")}</button>
          </div>
        }
      >
        <ModalSaveForm id="event-tag-form" className="grid" onSubmit={(event) => { event.preventDefault(); return save(); }}>
          <fieldset className="field-stack">
            <legend className="field-label">{t("appearance")}</legend>
            <div className="tag-color-swatches" role="group" aria-label={t("colorLabel")}>
              {TAG_COLORS.map((hex) => (
                <button
                  key={hex}
                  type="button"
                  className={`tag-color-swatch${draft.color === hex ? " tag-color-swatch-active" : ""}`}
                  style={{ background: hex }}
                  onClick={() => setDraft({ ...draft, color: hex })}
                  title={hex}
                  aria-label={hex}
                  aria-pressed={draft.color === hex}
                />
              ))}
              <button
                type="button"
                className="tag-color-swatch tag-color-swatch-none"
                onClick={() => setDraft({ ...draft, color: "" })}
                title={t("noColor")}
                aria-label={t("noColor")}
                aria-pressed={draft.color === ""}
              >
                <span aria-hidden="true">✕</span>
              </button>
            </div>
            <Switch checked={draft.important} onChange={(important) => setDraft({ ...draft, important })} label={t("importantLabel")} />
            <span className="field-help">{t("importantHelp")}</span>
          </fieldset>

          <fieldset className="field-stack">
            <legend className="field-label">{t("attendanceTitle")}</legend>
            <span className="field-help">{t("attendanceHelp")}</span>
            <Switch checked={draft.attendance} onChange={(attendance) => setDraft({ ...draft, attendance })} label={t("attendanceLabel")} />
            <div className="field-stack">
              <span className="field-label" id="event-tag-circle-label">{t("circleLabel")}</span>
              <SearchableSelect
                options={circles ?? []}
                getId={(circle) => circle.id}
                getLabel={(circle) => circle.name}
                value={draft.circleId || null}
                selectedOption={selectedCircle}
                onChange={(circle) => setDraft({ ...draft, circleId: circle ? circle.id : "" })}
                nullLabel={t("circleNone")}
                disabled={circles === null}
                triggerProps={{ "aria-labelledby": "event-tag-circle-label" }}
              />
            </div>
            <div className="field-stack">
              <label className="field-label" htmlFor="event-tag-deadline">{t("deadlineLabel")}</label>
              <Select
                id="event-tag-deadline"
                value={draft.deadline === null ? NO_DEADLINE : String(draft.deadline)}
                onChange={(event) => setDraft({ ...draft, deadline: event.target.value === NO_DEADLINE ? null : Number(event.target.value) })}
              >
                <option value={NO_DEADLINE}>{t("deadlineNone")}</option>
                {DEADLINE_HOURS.map((hours) => (
                  <option key={hours} value={String(hours)}>{deadlineLabel(t, hours)}</option>
                ))}
              </Select>
            </div>
          </fieldset>

          <fieldset className="field-stack">
            <legend className="field-label">{t("reminderTitle")}</legend>
            <Select
              id="event-tag-reminder-mode"
              aria-label={t("modeLabel")}
              value={draft.reminder ? "own" : "org"}
              onChange={(event) => setDraft({ ...draft, reminder: event.target.value === "own" ? { days: [2], audience: null } : null })}
            >
              <option value="org">{tReminder("override.org")}</option>
              <option value="own">{tReminder("override.own")}</option>
            </Select>
            {draft.reminder ? (
              <>
                <span className="field-help">{t("ownHelp")}</span>
                <ReminderTimesEditor
                  id="event-tag-reminder"
                  days={draft.reminder.days}
                  onChange={(days) => draft.reminder && setDraft({ ...draft, reminder: { ...draft.reminder, days: days.slice(0, MAX_REMINDER_TIMES) } })}
                />
                <ReminderAudienceSelect
                  id="event-tag-reminder-audience"
                  value={draft.reminder.audience}
                  inherit
                  onChange={(audience) => draft.reminder && setDraft({ ...draft, reminder: { ...draft.reminder, audience } })}
                />
              </>
            ) : (
              <span className="field-help">{t("reminderOrgHelp", { summary: orgSummary })}</span>
            )}
            {org && !org.enabled ? <StatusBanner tone="info" message={t("orgOffBanner")} /> : null}
          </fieldset>
        </ModalSaveForm>
      </Modal>
    </ProfileSection>
  );
}
