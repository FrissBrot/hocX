"use client";

import type { Route } from "next";
import Link from "next/link";
import { useEffect, useState, type CSSProperties } from "react";
import { useLocale, useTranslations } from "next-intl";

import { DeclineDialog, RsvpControls } from "@/components/attendance/rsvp-controls";
import { eventStartsAt } from "@/components/events/event-attendance-data";
import { ActionMenu, type ActionMenuItem } from "@/components/ui/action-menu";
import { Badge } from "@/components/ui/badge";
import { DateInput } from "@/components/ui/date-input";
import { FilterTabs } from "@/components/ui/filter-tabs";
import { LoadState } from "@/components/ui/load-state";
import { SearchInput } from "@/components/ui/search-input";
import { SearchableSelect } from "@/components/ui/searchable-select";
import { Select } from "@/components/ui/select";
import { StatusBanner } from "@/components/ui/status-banner";
import { TimeInput } from "@/components/ui/time-input";
import { useConfirm } from "@/contexts/confirm-context";
import { useToast } from "@/contexts/toast-context";
import { rovingKeyDown } from "@/lib/a11y/roving";
import { browserApiFetch } from "@/lib/api/client";
import { apiErrorMessage } from "@/lib/api/error-message";
import {
  ATTENDANCE_STATUS_VALUES,
  DEADLINE_HOURS,
  type AttendanceRow,
  type AttendanceStatus,
  type CircleRef,
  type EventAttendance,
  type RsvpPayload,
} from "@/lib/attendance/api";
import { avatarTone, participantInitials } from "@/lib/utils/avatar";
import { formatDateTime, formatWeekdayDate } from "@/lib/utils/format";
import { formatTimeValue } from "@/lib/utils/time";

// Helfer liegen in event-attendance-data.ts (der Termin-Dialog lädt diesen Reiter erst nach)
export { attendancePresentCount, attendanceTabCount, eventStartsAt, useEventAttendance } from "@/components/events/event-attendance-data";

type Props = {
  eventId: string;
  /** Tag des Termins: «Als Vorgabe für den Tag speichern» (Termine ohne Protokoll) */
  tag?: string | null;
  data: EventAttendance | null | false;
  setData: (data: EventAttendance) => void;
  reload: () => void;
};

type Filter = "all" | "accepted" | "declined" | "open" | "unrecorded" | "recorded";

const DEFAULT_VALUE = "default";
/** So viele Zeilen zeigt die Liste, bevor «Alle anzeigen» erscheint. */
const COLLAPSED_ROWS = 10;
const STATUS_TONE: Record<AttendanceStatus, string> = { present: "ok", late: "late", excused: "exc", absent: "abs" };

/**
 * Termin › Reiter «Anwesenheit» (Konzept 6.2, Design «Termin-Dialog» 1.17). Aus: Karte mit Schalter,
 * drei Schritten und Vorgabe. An: Zusammenfassung der Einstellungen (aufklappbar), Zahlen mit Balken,
 * eigene Rückmeldung, Liste mit Filter und Suche, Aktionen unten. Ab Beginn (ohne Protokoll) Status
 * als vier Knöpfe je Zeile; abgeschlossen nur lesend. Mit Protokoll wird dort erfasst.
 */
export function EventAttendanceTab({ eventId, tag = null, data, setData, reload }: Props) {
  const t = useTranslations("events.attendance");
  const locale = useLocale();
  const showToast = useToast();
  const confirm = useConfirm();
  const [circles, setCircles] = useState<CircleRef[] | null>(null);
  const [guests, setGuests] = useState<CircleRef[] | null>(null);
  const [busy, setBusy] = useState(false);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [filter, setFilter] = useState<Filter>("all");
  const [search, setSearch] = useState("");
  const [showAll, setShowAll] = useState(false);
  const [declineRow, setDeclineRow] = useState<AttendanceRow | null>(null);
  // Zeitpunkt beim Öffnen: «ab Beginn» wechselt die Liste in die Erfassung
  const [now] = useState(() => Date.now());

  const canManage = data ? data.can_manage : false;
  useEffect(() => {
    if (!canManage) return;
    browserApiFetch<CircleRef[]>("/api/attendance/circles").then(setCircles).catch(() => setCircles([]));
  }, [canManage]);

  if (data === null) return <LoadState failed={false} onRetry={reload} />;
  if (data === false) return <LoadState failed onRetry={reload} />;

  const base = `/api/events/${eventId}/attendance`;
  const inProtocol = data.protocols.length > 0;
  const hasProtocol = inProtocol || data.default_source === "template";
  const editable = canManage && !data.closed;
  const startsAt = eventStartsAt(data.event_date, data.start_time);
  const started = now >= startsAt;
  // Erfassen: ohne Protokoll ab Beginn (oder sobald schon jemand erfasst ist); abgeschlossen = lesen
  const recording = canManage && !inProtocol && (started || data.closed || data.rows.some((row) => row.status !== null));
  const startLabel = data.start_time
    ? t("startAt", { date: formatWeekdayDate(data.event_date, locale), time: formatTimeValue(data.start_time) })
    : formatWeekdayDate(data.event_date, locale);

  async function call(path: string, init: { method: string; body?: unknown }, success?: string) {
    setBusy(true);
    try {
      const next = await browserApiFetch<EventAttendance>(path, {
        method: init.method,
        body: init.body === undefined ? undefined : JSON.stringify(init.body),
      });
      setData(next);
      if (success) showToast(success, "success");
    } catch (error) {
      showToast(apiErrorMessage(error, t, "apiErrors", t("saveFailed")), "error");
      throw error;
    } finally {
      setBusy(false);
    }
  }

  const quiet = (promise: Promise<void>) => void promise.catch(() => undefined);
  const saveSettings = (body: Record<string, unknown>) => quiet(call(`${base}/settings`, { method: "PUT", body }));

  // Anmeldeschluss (Entscheid 1, 1.18): Datum + Uhrzeit; ohne Uhrzeit bis Tagesende (23:59), ohne
  // Datum kein Schluss. Der Server speichert ihn in Europe/Zurich (localize_deadline).
  const deadlineAtDate = data.rsvp_deadline_at ? data.rsvp_deadline_at.slice(0, 10) : "";
  const deadlineAtTime = data.rsvp_deadline_at ? data.rsvp_deadline_at.slice(11, 16) : "";
  const saveDeadlineAt = (date: string, time: string) =>
    saveSettings({ rsvp_deadline_at: date ? `${date}T${time || "23:59"}:00` : null });

  const deadlineLabel = (hours: number | null) =>
    hours === null ? t("deadlineNone") : hours === 0 ? t("deadlineStart") : t("deadlineHours", { count: hours });
  const defaultLabel = data.default_source === "template"
    ? t("defaultTemplate", { name: data.default_label ?? "" })
    : data.default_source === "tag" ? t("defaultTag", { name: data.default_label ?? "" }) : t("defaultNone");
  const defaultShort = data.default_source === "template"
    ? t("defaultTemplateShort", { name: data.default_label ?? "" })
    : data.default_source === "tag" ? t("defaultTagShort", { name: data.default_label ?? "" }) : t("defaultNoneShort");
  const canSaveTagDefault = !!tag && !inProtocol && data.default_source !== "template";

  async function saveTagDefault() {
    if (!tag) return;
    setBusy(true);
    try {
      // Vorgabe des Tags (Q3) für neue Termine mit diesem Tag; -1 bzw. "" = keine
      await browserApiFetch("/api/tag-config", {
        method: "PATCH",
        body: JSON.stringify({ [tag]: {
          attendance: data ? data.attendance_enabled : false,
          invitation_circle_id: (data && (data.invitation_circle?.id ?? data.effective_circle?.id)) ?? "",
          rsvp_deadline_hours: (data && data.effective_deadline_hours) ?? -1,
        } }),
      });
      showToast(t("tagDefaultSaved", { tag }), "success");
    } catch (error) {
      showToast(apiErrorMessage(error, t, "apiErrors", t("tagDefaultFailed")), "error");
    } finally {
      setBusy(false);
    }
  }

  const tagDefaultButton = canSaveTagDefault ? (
    <button type="button" className="event-dialog-link" disabled={busy} onClick={() => void saveTagDefault()}>
      {t("saveAsTagDefault", { tag: tag ?? "" })}
    </button>
  ) : null;

  const enabledSwitch = (
    <button
      type="button"
      role="switch"
      className={`event-att-switch${data.attendance_enabled ? " event-att-switch-on" : ""}`}
      aria-checked={data.attendance_enabled}
      aria-label={t("enabled")}
      disabled={busy || data.closed}
      onClick={() => saveSettings({ attendance_enabled: !data.attendance_enabled })}
    />
  );

  // An-/Abmelden per Link (1.19 D1, R1): Schalter je Termin, vertrauliche Termine nie; «Links
  // zurückziehen» macht alle persönlichen Links des Termins ungültig (neue kommen mit der nächsten Mail)
  async function revokeRsvpLinks() {
    const ok = await confirm({
      title: t("rsvpLink.revokeTitle", { count: (data && data.rsvp_link_active) || 0 }),
      message: t("rsvpLink.revokeConfirm", { count: (data && data.counts.via_link) || 0 }),
      confirmLabel: t("rsvpLink.revoke"),
    });
    if (!ok) return;
    await call(`${base}/rsvp-links/revoke`, { method: "POST" }, t("rsvpLink.revoked")).catch(() => undefined);
  }

  const rsvpLinkOn = data.rsvp_link_enabled && !data.rsvp_link_confidential;
  const rsvpLinkSection = (
    <div className="field-stack event-att-link" data-help-id="events.attendance.rsvp_link">
      <h3 className="event-att-link-title">{t("rsvpLink.title")}</h3>
      <div className="event-att-toggle">
        <span>
          <strong id="event-attendance-link-label">{t("rsvpLink.label")}</strong>
          <small>{data.rsvp_link_confidential ? t("rsvpLink.confidential") : t("rsvpLink.help")}</small>
        </span>
        <button
          type="button"
          role="switch"
          className={`event-att-switch${rsvpLinkOn ? " event-att-switch-on" : ""}`}
          aria-checked={rsvpLinkOn}
          aria-labelledby="event-attendance-link-label"
          disabled={busy || data.rsvp_link_confidential}
          onClick={() => saveSettings({ rsvp_link_enabled: !data.rsvp_link_enabled })}
        />
      </div>
      {rsvpLinkOn ? (
        <div className="event-att-link-foot">
          <span className="field-help">
            <strong>{t("rsvpLink.active", { count: data.rsvp_link_active ?? 0 })}</strong>
            {" · "}
            {t("rsvpLink.answered", { count: data.counts.via_link ?? 0 })}
          </span>
          {(data.rsvp_link_active ?? 0) > 0 ? (
            <button type="button" className="button-secondary" disabled={busy} onClick={() => void revokeRsvpLinks()}>
              {t("rsvpLink.revoke")}
            </button>
          ) : null}
        </div>
      ) : null}
    </div>
  );

  // ── Aus: Karte mit Schalter, drei Schritten und Vorgabe ─────────────
  if (!data.attendance_enabled) {
    if (!canManage) return <StatusBanner tone="neutral" message={t("disabledHint")} />;
    return (
      <div className="event-att-off">
        <section className="event-att-off-card" aria-label={t("settingsLabel")}>
          <div className="event-att-toggle event-att-toggle-big">
            <span>
              <strong>{t("enabled")}</strong>
              <small>{defaultLabel}</small>
            </span>
            {enabledSwitch}
          </div>
          <ol className="event-att-steps">
            {(["invite", "respond", "record"] as const).map((step, index) => (
              <li key={step}>
                <span aria-hidden="true">{index + 1}</span>
                <strong>{t(`steps.${step}Title`)}</strong>
                <small>{t(`steps.${step}Text`)}</small>
              </li>
            ))}
          </ol>
          {tagDefaultButton ? (
            <div className="event-att-setfoot">
              <span>{t("tagDefaultQuestion", { tag: tag ?? "" })}</span>
              {tagDefaultButton}
            </div>
          ) : null}
        </section>
      </div>
    );
  }

  const counts = data.counts;
  const recorded = counts.present + counts.late + counts.excused + counts.absent;
  const unrecorded = Math.max(0, counts.invited - recorded);

  // ── Zahlen mit Balken ───────────────────────────────────────────────
  type Segment = { key: string; tone: string; label: string; value: number };
  const segments: Segment[] = recording
    ? [
      ...ATTENDANCE_STATUS_VALUES.map((status) => ({ key: status, tone: STATUS_TONE[status], label: t(`status.${status}`), value: counts[status] })),
      ...(data.closed ? [] : [{ key: "open", tone: "open", label: t("statusOpen"), value: unrecorded }]),
    ]
    : [
      { key: "accepted", tone: "ok", label: t("rsvpAccepted"), value: counts.accepted },
      { key: "declined", tone: "dec", label: t("rsvpDeclined"), value: counts.declined },
      { key: "open", tone: "open", label: t("rsvpOpen"), value: counts.open },
    ];
  const bigValue = data.closed ? counts.present + counts.late : recording ? recorded : counts.accepted;
  const bigText = data.closed
    ? t("bigPresent", { invited: counts.invited })
    : recording ? t("bigRecorded", { invited: counts.invited }) : t("bigAccepted", { invited: counts.invited });
  const countsCard = (
    <div className="event-att-counts">
      <div className="event-att-big num">
        <b>{bigValue}</b>
        <span>{bigText}</span>
      </div>
      <div className="event-att-bar" aria-hidden="true">
        {segments.filter((segment) => segment.value > 0).map((segment) => (
          <i key={segment.key} className={`event-att-k-${segment.tone}`} style={{ flexGrow: segment.value } as CSSProperties} />
        ))}
      </div>
      <div className="event-att-legend">
        {segments.map((segment) => (
          <span key={segment.key}>
            <i className={`event-att-k-${segment.tone}`} aria-hidden="true" />
            {segment.label} <span className="num">{segment.value}</span>
          </span>
        ))}
      </div>
    </div>
  );

  async function submitOwnRsvp(payload: RsvpPayload) {
    setBusy(true);
    try {
      await browserApiFetch(`/api/my/events/${eventId}/rsvp`, { method: "POST", body: JSON.stringify(payload) });
      reload();
    } catch (error) {
      showToast(apiErrorMessage(error, t, "apiErrors", t("saveFailed")), "error");
      throw error;
    } finally {
      setBusy(false);
    }
  }

  // Anmeldeschluss überschritten (Entscheid 1, 1.18): normale Eingeladene können dann nicht mehr
  // an-/abmelden (die Leitung trägt weiter nach, daher nur ohne can_manage). Statt der Knöpfe die
  // Zeile «Rückmeldung nicht mehr möglich · Anmeldeschluss war … · Fragen an …» mit der Leitung.
  const registrationClosed = !canManage && !!data.rsvp_deadline_at && now > Date.parse(data.rsvp_deadline_at);
  const ownRsvp = data.me ? (
    <RsvpControls
      rsvp={data.me.rsvp}
      rsvpLate={data.me.rsvp_late}
      canRespond={!data.closed && !data.me.no_longer_invited && !registrationClosed}
      deadlineAt={data.deadline_at}
      closedDeadlineAt={registrationClosed && !data.me.no_longer_invited ? data.rsvp_deadline_at : null}
      contact={data.contact}
      onSubmit={submitOwnRsvp}
    />
  ) : null;

  const filterOptions: { value: Filter; label: string; count: number }[] = recording
    ? [
      { value: "all", label: t("filterAll"), count: data.rows.length },
      { value: "unrecorded", label: t("filterUnrecorded"), count: data.rows.filter((row) => row.status === null).length },
      { value: "recorded", label: t("filterRecorded"), count: data.rows.filter((row) => row.status !== null).length },
    ]
    : [
      { value: "all", label: t("filterAll"), count: data.rows.length },
      { value: "accepted", label: t("rsvpAccepted"), count: data.rows.filter((row) => row.rsvp === "accepted").length },
      { value: "declined", label: t("rsvpDeclined"), count: data.rows.filter((row) => row.rsvp === "declined").length },
      { value: "open", label: t("rsvpOpen"), count: data.rows.filter((row) => row.rsvp === null).length },
    ];
  // Filter passt nach dem Wechsel in die Erfassung nicht mehr: zurück auf «Alle»
  const activeFilter = filterOptions.some((option) => option.value === filter) ? filter : "all";

  // ── Ansicht Mitglied: eigene Rückmeldung, Zahlen, Liste nur wenn sichtbar ──
  if (!canManage) {
    return (
      <div className="event-att event-att-member">
        {data.me ? (
          <section className="event-att-member-card" aria-label={t("meLabel")}>
            <small className="event-att-eyebrow">{t("meLabel")}</small>
            <strong>{t("memberQuestion", { title: data.title })}</strong>
            {ownRsvp}
          </section>
        ) : null}
        {data.list_visible ? countsCard : null}
        {data.list_visible ? renderList() : <p className="field-help">{t("listHidden")}</p>}
      </div>
    );
  }

  // ── Liste ───────────────────────────────────────────────────────────
  function rowActions(row: AttendanceRow): ActionMenuItem[] {
    if (!row.participant_id || !editable) return [];
    const id = row.participant_id;
    const items: ActionMenuItem[] = [];
    if (row.rsvp !== "accepted") items.push({ label: t("actions.accept"), onClick: () => quiet(call(`${base}/${id}/rsvp`, { method: "POST", body: { rsvp: "accepted" } })) });
    if (row.rsvp !== "declined") items.push({ label: t("actions.decline"), onClick: () => setDeclineRow(row) });
    if (row.rsvp !== null) items.push({ label: t("actions.reset"), onClick: () => quiet(call(`${base}/${id}/rsvp`, { method: "POST", body: { rsvp: null } })) });
    if (row.expected === "guest") {
      items.push({
        label: t("actions.removeGuest"),
        danger: true,
        separatorBefore: true,
        onClick: () => quiet((async () => {
          const ok = await confirm({ message: t("removeGuestConfirm", { name: row.name }), tone: "danger", confirmLabel: t("actions.removeGuest") });
          if (ok) await call(`${base}/guests/${id}`, { method: "DELETE" });
        })()),
      });
    }
    return items;
  }

  function setStatus(row: AttendanceRow, status: AttendanceStatus | null) {
    if (!row.participant_id) return;
    quiet(call(`${base}/${row.participant_id}/status`, { method: "POST", body: { status } }));
  }

  function renderList() {
    if (!data) return null;
    const needle = search.trim().toLowerCase();
    const filtered = data.rows.filter((row) => {
      if (needle && !row.name.toLowerCase().includes(needle)) return false;
      switch (activeFilter) {
        case "accepted": return row.rsvp === "accepted";
        case "declined": return row.rsvp === "declined";
        case "open": return row.rsvp === null;
        case "unrecorded": return row.status === null;
        case "recorded": return row.status !== null;
        default: return true;
      }
    });
    if (data.rows.length === 0) return <p className="muted">{t("empty")}</p>;
    const visible = showAll || needle || activeFilter !== "all" ? filtered : filtered.slice(0, COLLAPSED_ROWS);
    const withStatus = recording;
    const statusEditable = recording && editable;
    return (
      <>
        <div className={`event-att-list${withStatus ? " event-att-list-status" : ""}`}>
          <div className="event-att-head" aria-hidden="true">
            <span>{t("colPerson")}</span>
            <span>{t("colRsvp")}</span>
            {withStatus ? <span>{t("tab")}</span> : null}
            <span />
          </div>
          {visible.length === 0 ? <p className="muted event-att-empty">{t("noResults")}</p> : null}
          <ul>
            {visible.map((row) => {
              const actions = rowActions(row);
              return (
                <li key={row.participant_id ?? row.name} className="event-att-row">
                  <span className="event-att-name">
                    <span className={`participant-avatar participant-avatar-tone-${avatarTone(row.participant_id ?? row.name)} event-att-avatar`} aria-hidden="true">
                      {participantInitials({ display_name: row.name })}
                    </span>
                    <span>
                      {row.name}
                      {row.expected === "guest" ? <span className="event-att-guest">{t("guest")}</span> : null}
                      {row.no_longer_invited ? <span className="muted"> · {t("noLongerInvited")}</span> : null}
                    </span>
                  </span>
                  <span className="event-att-rsvp">
                    {row.rsvp === "accepted" ? <Badge variant="success">{t("rsvpAccepted")}</Badge>
                      : row.rsvp === "declined" ? <Badge variant="warning">{row.rsvp_late ? t("rsvpDeclinedLate") : t("rsvpDeclined")}</Badge>
                        : <Badge variant="neutral">{t("rsvpOpen")}</Badge>}
                    {row.reason ? (
                      <small>{t(`reasons.${row.reason.category}`)}{row.reason.note ? ` – ${row.reason.note}` : ""}</small>
                    ) : null}
                    {row.rsvp_channel === "leitung" ? <small>{t("byLeader")}</small> : null}
                    {row.rsvp_channel === "link" && row.rsvp ? <small>{t("byLink")}</small> : null}
                  </span>
                  {withStatus ? (
                    <span className="event-att-status-cell">
                      {statusEditable && row.participant_id ? (
                        <StatusButtons row={row} disabled={busy} onChange={(status) => setStatus(row, status)} />
                      ) : row.status ? (
                        <span className={`event-att-badge event-att-k-${STATUS_TONE[row.status]}`}>{t(`status.${row.status}`)}</span>
                      ) : null}
                    </span>
                  ) : null}
                  <span className="event-att-actions">
                    {actions.length > 0 ? <ActionMenu items={actions} ariaLabel={t("rowActions", { name: row.name })} /> : null}
                  </span>
                </li>
              );
            })}
          </ul>
        </div>
        {!showAll && !needle && activeFilter === "all" && filtered.length > COLLAPSED_ROWS ? (
          <button type="button" className="event-dialog-link event-att-showall" onClick={() => setShowAll(true)}>
            {t("showAll", { count: filtered.length })}
          </button>
        ) : null}
      </>
    );
  }


  const circleName = data.invitation_circle?.name ?? data.effective_circle?.name ?? null;
  const deadlineHours = data.rsvp_deadline_hours ?? data.effective_deadline_hours;

  return (
    <div className="event-att">
      {inProtocol ? (
        <div className="event-att-note">
          <span>
            <strong>{t("inProtocolTitle")}</strong>
            <small>{t("inProtocolText")}</small>
          </span>
          <span className="event-att-note-links">
            {data.protocols.map((protocol) => (
              <Link key={protocol.id} className="event-dialog-link" href={`/protocols/${protocol.id}` as Route}>{protocol.title || t("protocolFallback")}</Link>
            ))}
          </span>
        </div>
      ) : null}

      {data.closed ? (
        <div className="event-att-note">
          <span>
            <strong>{t("closed")}</strong>
            <small>{t("closedText")}</small>
          </span>
          {!inProtocol ? (
            <button type="button" className="button-secondary" disabled={busy} onClick={() => quiet(call(`${base}/reopen`, { method: "POST" }))}>
              {t("reopen")}
            </button>
          ) : null}
        </div>
      ) : settingsOpen ? (
        <section className="event-att-settings" aria-label={t("settingsLabel")}>
          <div className="event-att-settings-head">
            <strong>{t("settingsLabel")}</strong>
            <button type="button" className="event-dialog-link" onClick={() => setSettingsOpen(false)}>{t("settingsDone")}</button>
          </div>
          <div className="event-att-toggle">
            <span>
              <strong>{t("enabled")}</strong>
              <small>{defaultLabel}</small>
            </span>
            {enabledSwitch}
          </div>
          <div className="two-col">
            <div className="field-stack">
              <span className="field-label" id="event-attendance-circle-label">{t("circleLabel")}</span>
              <SearchableSelect
                options={circles ?? []}
                getId={(circle) => circle.id}
                getLabel={(circle) => circle.name}
                value={data.invitation_circle?.id ?? null}
                selectedOption={data.invitation_circle}
                onChange={(circle) => saveSettings({ invitation_circle_id: circle ? circle.id : null })}
                nullLabel={data.effective_circle && !data.invitation_circle ? t("circleDefault", { name: data.effective_circle.name }) : t("circleNone")}
                disabled={busy || circles === null}
                triggerProps={{ "aria-labelledby": "event-attendance-circle-label" }}
              />
              <span className="field-help">{hasProtocol ? t("circleHelpProtocol") : t("circleHelp")}</span>
            </div>
            <label className="field-stack">
              <span className="field-label">{t("deadlineLabel")}</span>
              <Select
                value={data.rsvp_deadline_hours === null ? DEFAULT_VALUE : String(data.rsvp_deadline_hours)}
                disabled={busy}
                onChange={(event) => saveSettings({ rsvp_deadline_hours: event.target.value === DEFAULT_VALUE ? null : Number(event.target.value) })}
              >
                <option value={DEFAULT_VALUE}>{t("deadlineDefault", { value: deadlineLabel(data.rsvp_deadline_hours === null ? data.effective_deadline_hours : null) })}</option>
                {DEADLINE_HOURS.map((hours) => (
                  <option key={hours} value={String(hours)}>{deadlineLabel(hours)}</option>
                ))}
              </Select>
              {data.deadline_at ? <span className="field-help">{t("deadlineAt", { at: formatDateTime(data.deadline_at, locale) })}</span> : null}
            </label>
          </div>
          <div className="two-col">
            <div className="field-stack">
              <span className="field-label" id="event-attendance-deadline-at-label">{t("deadlineAtLabel")}</span>
              <div className="event-att-deadline-at">
                <DateInput
                  value={deadlineAtDate}
                  onChange={(value) => saveDeadlineAt(value, deadlineAtTime)}
                  disabled={busy}
                  aria-labelledby="event-attendance-deadline-at-label"
                />
                <TimeInput
                  value={deadlineAtTime}
                  onChange={(value) => saveDeadlineAt(deadlineAtDate, value)}
                  disabled={busy || !deadlineAtDate}
                  aria-label={t("deadlineAtTime")}
                />
                {deadlineAtDate ? (
                  <button type="button" className="event-dialog-link" disabled={busy} onClick={() => saveDeadlineAt("", "")}>
                    {t("deadlineAtClear")}
                  </button>
                ) : null}
              </div>
              <span className="field-help">{t("deadlineAtHelp")}</span>
            </div>
            <div className="field-stack">
              <span className="field-label event-att-vis-label" id="event-attendance-visible-label">
                <span>{t("listVisibleLabel")}</span>
                {data.attendance_list_visible !== null ? <Badge variant="warning">{t("listVisibleOverridden")}</Badge> : null}
              </span>
              <div className="event-att-toggle event-att-toggle-vis">
                <span>
                  <small>{data.attendance_list_visible_effective ? t("listVisibleOn") : t("listVisibleOff")}</small>
                </span>
                <button
                  type="button"
                  role="switch"
                  className={`event-att-switch${data.attendance_list_visible_effective ? " event-att-switch-on" : ""}`}
                  aria-checked={data.attendance_list_visible_effective}
                  aria-labelledby="event-attendance-visible-label"
                  disabled={busy}
                  onClick={() => saveSettings({ attendance_list_visible: !data.attendance_list_visible_effective })}
                />
              </div>
              <span className="field-help">{data.attendance_list_visible === null ? t("listVisibleDefault") : t("listVisibleHelp")}</span>
            </div>
            <div className="field-stack" data-help-id="events.reminder">
              <span className="field-label" id="event-attendance-reminder-label">{t("reminder.label")}</span>
              <div className="event-att-toggle">
                <span>
                  <small>{data.reminders_off ? t("reminder.off") : t("reminder.on")}</small>
                </span>
                <button
                  type="button"
                  role="switch"
                  className={`event-att-switch${data.reminders_off ? "" : " event-att-switch-on"}`}
                  aria-checked={!data.reminders_off}
                  aria-labelledby="event-attendance-reminder-label"
                  disabled={busy || data.reminder_state === "org_off"}
                  onClick={() => saveSettings({ reminders_off: !data.reminders_off })}
                />
              </div>
              <span className="field-help">
                {data.reminder_state === "org_off"
                  ? t("reminder.orgOff")
                  : data.reminder_state === "on"
                    ? data.reminder_next
                      ? t("reminder.next", { days: (data.reminder_days ?? []).join(", "), date: formatWeekdayDate(data.reminder_next, locale) })
                      : t("reminder.noneLeft", { days: (data.reminder_days ?? []).join(", ") })
                    : data.reminder_state === "event_off"
                      ? t("reminder.eventOff")
                      : t("reminder.none")}
              </span>
              {data.reminder_state === "on" ? (
                <span className="field-help">
                  {t(`reminder.audience.${data.reminder_audience ?? "invited"}`)} {t(`reminder.source.${data.reminder_source ?? "org"}`)}
                </span>
              ) : null}
            </div>
          </div>
          {rsvpLinkSection}
          <div className="event-att-setfoot">
            <span>{t("onlyThisEvent")}</span>
            {tagDefaultButton}
          </div>
        </section>
      ) : (
        <div className="event-att-summary">
          <span className="event-att-summary-item">
            <small>{t("circleLabel")}</small>
            {circleName
              ? t("summaryCircle", { name: circleName, count: counts.invited })
              : t("summaryPeople", { count: counts.invited })}
          </span>
          <span className="event-att-summary-item">
            <small>{t("deadlineLabel")}</small>
            {data.deadline_at
              ? t("summaryDeadline", { deadline: deadlineLabel(deadlineHours), at: formatDateTime(data.deadline_at, locale) })
              : deadlineLabel(deadlineHours)}
          </span>
          {data.rsvp_deadline_at ? (
            <span className="event-att-summary-item">
              <small>{t("deadlineAtLabel")}</small>
              {formatDateTime(data.rsvp_deadline_at, locale)}
            </span>
          ) : null}
          <span className="event-att-summary-item">
            <small>{t("rsvpLink.summaryLabel")}</small>
            {data.rsvp_link_confidential ? t("rsvpLink.summaryConfidential") : data.rsvp_link_enabled ? t("rsvpLink.summaryOn") : t("rsvpLink.summaryOff")}
          </span>
          <span className="event-att-summary-item">
            <small>{t("summaryDefault")}</small>
            {defaultShort}
          </span>
          <button type="button" className="event-dialog-link event-att-summary-button" aria-expanded={false} onClick={() => setSettingsOpen(true)}>
            {t("settingsButton")}
          </button>
        </div>
      )}

      <div className={data.me ? "event-att-top" : undefined}>
        {data.list_visible ? countsCard : null}
        {data.me ? (
          <section className="event-att-me" aria-label={t("meLabel")}>
            <small className="event-att-eyebrow">{t("meLabel")}</small>
            {ownRsvp}
          </section>
        ) : null}
      </div>
      {recording && !data.closed ? <p className="field-help">{t("recordHint")}</p> : null}

      {data.list_visible ? (
        <>
          <div className="event-att-toolbar">
            <FilterTabs options={filterOptions} value={activeFilter} onChange={(value) => { setFilter(value); setShowAll(false); }} ariaLabel={t("filterLabel")} />
            <SearchInput value={search} onChange={setSearch} placeholder={t("searchPlaceholder")} aria-label={t("searchPlaceholder")} />
          </div>
          {renderList()}
        </>
      ) : (
        <p className="field-help">{t("listHidden")}</p>
      )}

      {editable ? (
        <div className="event-att-foot">
          <div className="event-att-guest-pick">
            <SearchableSelect
              options={guests ?? []}
              getId={(person) => person.id}
              getLabel={(person) => person.name}
              value={null}
              placeholder={t("addGuest")}
              loadOptions={async () => {
                if (guests) return guests;
                const loaded = await browserApiFetch<CircleRef[]>(`/api/attendance/people?event_id=${eventId}`);
                setGuests(loaded);
                return loaded;
              }}
              onChange={(person) => {
                if (person) quiet(call(`${base}/guests`, { method: "POST", body: { participant_id: person.id } }, t("guestAdded")));
              }}
              disabled={busy}
            />
          </div>
          {recording ? (
            <div className="event-att-foot-actions">
              <button type="button" className="button-secondary" disabled={busy || counts.open + counts.accepted === 0}
                onClick={() => quiet(call(`${base}/mark-present`, { method: "POST" }))}>
                {t("markPresent")}
              </button>
              <button type="button" className="button-primary" disabled={busy}
                onClick={() => quiet((async () => {
                  const ok = await confirm({ message: t("closeConfirm"), confirmLabel: t("close") });
                  if (ok) await call(`${base}/close`, { method: "POST" }, t("closed"));
                })())}>
                {t("close")}
              </button>
            </div>
          ) : !inProtocol ? (
            <span className="field-help">{t("startHint", { at: startLabel })}</span>
          ) : null}
        </div>
      ) : null}

      <DeclineDialog
        open={declineRow !== null}
        onClose={() => setDeclineRow(null)}
        title={t("rsvp.declineTitleFor", { name: declineRow?.name ?? "" })}
        description={`${data.title} · ${startLabel}`}
        busy={busy}
        forOther
        onConfirm={async (category, note) => {
          const row = declineRow;
          if (!row?.participant_id) return;
          try {
            await call(`${base}/${row.participant_id}/rsvp`, { method: "POST", body: { rsvp: "declined", reason_category: category, reason_note: note } });
            setDeclineRow(null);
          } catch {
            // Toast zeigt call()
          }
        }}
      />
    </div>
  );
}

/**
 * Status einer Person als vier Knöpfe (Design «Termin-Dialog»): ein Tab-Halt je Zeile, Pfeile wandern,
 * Enter/Leertaste setzt; ein Klick auf den gewählten Status setzt ihn wieder auf «offen». Schmal zeigen
 * die Knöpfe Kürzel, der volle Name steht im Namen des Knopfs.
 */
function StatusButtons({ row, disabled, onChange }: { row: AttendanceRow; disabled: boolean; onChange: (status: AttendanceStatus | null) => void }) {
  const t = useTranslations("events.attendance");
  const focusValue = row.status ?? ATTENDANCE_STATUS_VALUES[0];
  return (
    <div
      className="event-att-status"
      role="group"
      aria-label={t("statusFor", { name: row.name })}
      onKeyDown={(event) => rovingKeyDown(event, { itemSelector: "button" })}
    >
      {ATTENDANCE_STATUS_VALUES.map((status) => {
        const active = row.status === status;
        return (
          <button
            key={status}
            type="button"
            className={`event-att-k-${STATUS_TONE[status]}${active ? " event-att-status-on" : ""}`}
            aria-pressed={active}
            aria-label={t(`status.${status}`)}
            title={t(`status.${status}`)}
            tabIndex={status === focusValue ? 0 : -1}
            aria-disabled={disabled || undefined}
            onClick={() => {
              // Nicht «disabled»: sonst verliert der Knopf beim Speichern den Tastaturfokus
              if (!disabled) onChange(active ? null : status);
            }}
          >
            <span className="event-att-status-long" aria-hidden="true">{t(`status.${status}`)}</span>
            <span className="event-att-status-short" aria-hidden="true">{t(`statusShort.${status}`)}</span>
          </button>
        );
      })}
    </div>
  );
}
