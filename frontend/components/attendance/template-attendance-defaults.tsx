"use client";

import { useTranslations } from "next-intl";

import { ReminderAudienceSelect, ReminderTimesEditor } from "@/components/settings/reminder-times-editor";
import { SearchableSelect } from "@/components/ui/searchable-select";
import { Select } from "@/components/ui/select";
import { DEADLINE_HOURS, type CircleRef, type TemplateAttendanceDefaults } from "@/lib/attendance/api";

const NONE = "none";

/** Vorgaben der Sitzungsvorlage für die Anwesenheit (1.16, Q3): gelten für die Termine ihrer
 * Protokolle, am Termin übersteuerbar. Gespeichert mit «Speichern» der Vorlageneinstellungen. */
export function TemplateAttendanceDefaultsFields({ value, circles, onChange }: {
  value: TemplateAttendanceDefaults;
  circles: CircleRef[] | null;
  onChange: (next: TemplateAttendanceDefaults) => void;
}) {
  const t = useTranslations("templates.attendanceDefaults");
  const tReminder = useTranslations("tenantSettings.eventReminders");
  const selected = circles?.find((circle) => circle.id === value.default_invitation_circle_id) ?? null;
  return (
    <fieldset className="field-stack">
      <legend className="field-label">{t("title")}</legend>
      <label className="checkbox-row">
        <input
          type="checkbox"
          checked={value.attendance_enabled_default}
          onChange={(event) => onChange({ ...value, attendance_enabled_default: event.target.checked })}
        />
        <span>{t("enabled")}</span>
      </label>
      <span className="field-help">{t("enabledHelp")}</span>
      <div className="two-col">
        <div className="field-stack">
          <span className="field-label" id="template-invitation-circle-label">{t("circleLabel")}</span>
          <SearchableSelect
            options={circles ?? []}
            getId={(circle) => circle.id}
            getLabel={(circle) => circle.name}
            value={value.default_invitation_circle_id}
            selectedOption={selected}
            onChange={(circle) => onChange({ ...value, default_invitation_circle_id: circle ? circle.id : null })}
            nullLabel={t("circleNone")}
            disabled={circles === null}
            triggerProps={{ "aria-labelledby": "template-invitation-circle-label" }}
          />
          <span className="field-help">{t("circleHelp")}</span>
        </div>
        <label className="field-stack">
          <span className="field-label">{t("deadlineLabel")}</span>
          <Select
            value={value.rsvp_deadline_hours === null ? NONE : String(value.rsvp_deadline_hours)}
            onChange={(event) => onChange({ ...value, rsvp_deadline_hours: event.target.value === NONE ? null : Number(event.target.value) })}
          >
            <option value={NONE}>{t("deadlineNone")}</option>
            {DEADLINE_HOURS.map((hours) => (
              <option key={hours} value={String(hours)}>
                {hours === 0 ? t("deadlineStart") : t("deadlineHours", { count: hours })}
              </option>
            ))}
          </Select>
        </label>
      </div>
      <div className="field-stack">
        <label className="field-label" htmlFor="template-reminder-mode">{tReminder("override.label")}</label>
        <Select
          id="template-reminder-mode"
          value={value.reminder ? "own" : "org"}
          onChange={(event) => onChange({ ...value, reminder: event.target.value === "own" ? { days: [2], audience: null } : null })}
        >
          <option value="org">{tReminder("override.org")}</option>
          <option value="own">{tReminder("override.own")}</option>
        </Select>
        <span className="field-help">{value.reminder ? tReminder("override.ownHelp") : tReminder("override.orgHelp")}</span>
        {value.reminder ? (
          <>
            <ReminderTimesEditor
              id="template-reminder"
              days={value.reminder.days}
              onChange={(days) => onChange({ ...value, reminder: { days, audience: value.reminder?.audience ?? null } })}
            />
            <ReminderAudienceSelect
              id="template-reminder-audience"
              inherit
              value={value.reminder.audience}
              onChange={(audience) => onChange({ ...value, reminder: { days: value.reminder?.days ?? [2], audience } })}
            />
          </>
        ) : null}
      </div>
    </fieldset>
  );
}
