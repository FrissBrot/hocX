"use client";

import type { Route } from "next";
import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { RsvpControls } from "@/components/attendance/rsvp-controls";
import { ActionMenu, type ActionMenuItem } from "@/components/ui/action-menu";
import { Badge } from "@/components/ui/badge";
import { LoadState } from "@/components/ui/load-state";
import { SearchableSelect } from "@/components/ui/searchable-select";
import { Select } from "@/components/ui/select";
import { StatusBanner } from "@/components/ui/status-banner";
import { useConfirm } from "@/contexts/confirm-context";
import { useToast } from "@/contexts/toast-context";
import { browserApiFetch } from "@/lib/api/client";
import { apiErrorMessage } from "@/lib/api/error-message";
import {
  ATTENDANCE_STATUS_VALUES,
  DEADLINE_HOURS,
  countsKey,
  type AttendanceRow,
  type AttendanceStatus,
  type CircleRef,
  type EventAttendance,
  type RsvpPayload,
} from "@/lib/attendance/api";
import { formatDateTime } from "@/lib/utils/format";

/** Anwesenheit eines Termins laden (Reiter im Termin-Dialog). null = lädt, false = Fehler. */
export function useEventAttendance(eventId: string | null, enabled: boolean) {
  const [data, setData] = useState<EventAttendance | null | false>(null);
  const load = useCallback(() => {
    if (!eventId || !enabled) return;
    browserApiFetch<EventAttendance>(`/api/events/${eventId}/attendance`)
      .then((loaded) => setData(loaded))
      .catch(() => setData(false));
  }, [eventId, enabled]);
  useEffect(() => {
    setData(null);
    load();
  }, [load]);
  return { data, setData, reload: load };
}

type Props = {
  eventId: string;
  /** Tag des Termins: «Als Vorgabe für den Tag speichern» (Termine ohne Protokoll) */
  tag?: string | null;
  data: EventAttendance | null | false;
  setData: (data: EventAttendance) => void;
  reload: () => void;
};

const DEFAULT_VALUE = "default";

/**
 * Termin › Reiter «Anwesenheit» (Konzept 6.2): Schalter, Einladungskreis, Abmeldefrist, Zahlen,
 * Liste mit Rückmeldung und Status. Mit Protokoll wird die Anwesenheit dort erfasst; ohne Protokoll
 * hier (Klick setzt den Status, «Übrige auf anwesend», «Anwesenheit abschliessen»).
 */
export function EventAttendanceTab({ eventId, tag = null, data, setData, reload }: Props) {
  const t = useTranslations("events.attendance");
  const locale = useLocale();
  const showToast = useToast();
  const confirm = useConfirm();
  const [circles, setCircles] = useState<CircleRef[] | null>(null);
  const [guests, setGuests] = useState<CircleRef[] | null>(null);
  const [busy, setBusy] = useState(false);

  const canManage = data ? data.can_manage : false;
  useEffect(() => {
    if (!canManage) return;
    browserApiFetch<CircleRef[]>("/api/attendance/circles").then(setCircles).catch(() => setCircles([]));
  }, [canManage]);

  if (data === null) return <LoadState failed={false} onRetry={reload} />;
  if (data === false) return <LoadState failed onRetry={reload} />;

  const base = `/api/events/${eventId}/attendance`;
  const hasProtocol = data.protocols.length > 0 || (data.default_source === "template");
  const editable = canManage && !data.closed;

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

  const deadlineLabel = (hours: number | null) =>
    hours === null ? t("deadlineNone") : hours === 0 ? t("deadlineStart") : t("deadlineHours", { count: hours });
  const defaultLabel = data.default_source === "template"
    ? t("defaultTemplate", { name: data.default_label ?? "" })
    : data.default_source === "tag" ? t("defaultTag", { name: data.default_label ?? "" }) : t("defaultNone");

  const counts = countsKey(data.counts, data.closed);

  function rowActions(row: AttendanceRow): ActionMenuItem[] {
    if (!row.participant_id || !editable) return [];
    const id = row.participant_id;
    const items: ActionMenuItem[] = [];
    if (row.rsvp !== "accepted") items.push({ label: t("actions.accept"), onClick: () => quiet(call(`${base}/${id}/rsvp`, { method: "POST", body: { rsvp: "accepted" } })) });
    if (row.rsvp !== "declined") items.push({ label: t("actions.decline"), onClick: () => quiet(call(`${base}/${id}/rsvp`, { method: "POST", body: { rsvp: "declined" } })) });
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

  function rsvpBadge(row: AttendanceRow) {
    if (row.rsvp === "accepted") return <Badge variant="success">{t("rsvpAccepted")}</Badge>;
    if (row.rsvp === "declined") return <Badge variant="warning">{row.rsvp_late ? t("rsvpDeclinedLate") : t("rsvpDeclined")}</Badge>;
    return <Badge variant="neutral">{t("rsvpOpen")}</Badge>;
  }

  return (
    <div className="event-attendance grid">
      {canManage ? (
        <section className="event-attendance-settings" aria-label={t("settingsLabel")}>
          <label className="checkbox-row">
            <input
              type="checkbox"
              checked={data.attendance_enabled}
              disabled={busy || data.closed}
              onChange={(event) => saveSettings({ attendance_enabled: event.target.checked })}
            />
            <span>{t("enabled")}</span>
          </label>
          <span className="field-help">{defaultLabel}</span>
          {tag && data.protocols.length === 0 && data.default_source !== "template" ? (
            <div>
              <button
                type="button"
                className="button-secondary button-ghost"
                disabled={busy}
                onClick={() => quiet((async () => {
                  setBusy(true);
                  try {
                    // Vorgabe des Tags (Q3) für neue Termine mit diesem Tag; -1 bzw. "" = keine
                    await browserApiFetch("/api/tag-config", {
                      method: "PATCH",
                      body: JSON.stringify({ [tag]: {
                        attendance: data.attendance_enabled,
                        invitation_circle_id: data.invitation_circle?.id ?? data.effective_circle?.id ?? "",
                        rsvp_deadline_hours: data.effective_deadline_hours ?? -1,
                      } }),
                    });
                    showToast(t("tagDefaultSaved", { tag }), "success");
                  } catch (error) {
                    showToast(apiErrorMessage(error, t, "apiErrors", t("tagDefaultFailed")), "error");
                  } finally {
                    setBusy(false);
                  }
                })())}
              >
                {t("saveAsTagDefault", { tag })}
              </button>
            </div>
          ) : null}
          {data.attendance_enabled ? (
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
                  disabled={busy || data.closed || circles === null}
                  triggerProps={{ "aria-labelledby": "event-attendance-circle-label" }}
                />
                <span className="field-help">{hasProtocol ? t("circleHelpProtocol") : t("circleHelp")}</span>
              </div>
              <label className="field-stack">
                <span className="field-label">{t("deadlineLabel")}</span>
                <Select
                  value={data.rsvp_deadline_hours === null ? DEFAULT_VALUE : String(data.rsvp_deadline_hours)}
                  disabled={busy || data.closed}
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
          ) : null}
        </section>
      ) : null}

      {!data.attendance_enabled ? (
        <StatusBanner tone="neutral" message={t("disabledHint")} />
      ) : (
        <>
          {data.me ? (
            <section className="event-attendance-me" aria-label={t("meLabel")}>
              <span className="field-label">{t("meLabel")}</span>
              <RsvpControls
                rsvp={data.me.rsvp}
                rsvpLate={data.me.rsvp_late}
                canRespond={!data.closed && !data.me.no_longer_invited}
                deadlineAt={data.deadline_at}
                onSubmit={async (payload: RsvpPayload) => {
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
                }}
              />
            </section>
          ) : null}

          <div className="u-flex u-wrap u-between u-gap-2 u-center">
            <p className="event-attendance-counts num">{t(`counts.${counts.key}`, counts.values)}</p>
            {data.closed ? <Badge variant="info">{t("closedBadge")}</Badge> : null}
          </div>

          {data.protocols.length > 0 ? (
            <p className="field-help">
              {t("inProtocol")}{" "}
              {data.protocols.map((protocol) => (
                <Link key={protocol.id} href={`/protocols/${protocol.id}` as Route}>{protocol.title || t("protocolFallback")}</Link>
              ))}
            </p>
          ) : null}

          {data.list_visible ? (
            data.rows.length === 0 ? (
              <p className="muted">{t("empty")}</p>
            ) : (
              <ul className="event-attendance-list">
                {data.rows.map((row) => (
                  <li key={row.participant_id ?? row.name} className="event-attendance-row">
                    <span className="event-attendance-name">
                      {row.name}
                      {row.expected === "guest" ? <span className="muted"> · {t("guest")}</span> : null}
                      {row.no_longer_invited ? <span className="muted"> · {t("noLongerInvited")}</span> : null}
                    </span>
                    <span className="event-attendance-rsvp">
                      {rsvpBadge(row)}
                      {row.rsvp_channel === "leitung" ? <span className="field-help">{t("byLeader")}</span> : null}
                      {row.reason ? (
                        <span className="field-help">
                          {t(`reasons.${row.reason.category}`)}{row.reason.note ? ` – ${row.reason.note}` : ""}
                        </span>
                      ) : null}
                    </span>
                    <span className="event-attendance-status">
                      {editable && data.protocols.length === 0 && row.participant_id ? (
                        <Select
                          value={row.status ?? ""}
                          aria-label={t("statusFor", { name: row.name })}
                          disabled={busy}
                          onChange={(event) => quiet(call(`${base}/${row.participant_id}/status`, {
                            method: "POST",
                            body: { status: event.target.value === "" ? null : (event.target.value as AttendanceStatus) },
                          }))}
                        >
                          <option value="">{t("statusOpen")}</option>
                          {ATTENDANCE_STATUS_VALUES.map((value) => (
                            <option key={value} value={value}>{t(`status.${value}`)}</option>
                          ))}
                        </Select>
                      ) : row.status ? (
                        <span>{t(`status.${row.status}`)}</span>
                      ) : null}
                    </span>
                    {rowActions(row).length > 0 ? <ActionMenu items={rowActions(row)} ariaLabel={t("rowActions", { name: row.name })} /> : <span />}
                  </li>
                ))}
              </ul>
            )
          ) : (
            <p className="muted">{t("listHidden")}</p>
          )}

          {editable ? (
            <div className="event-attendance-actions u-flex u-wrap u-gap-2">
              <div className="event-attendance-guest">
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
              {data.protocols.length === 0 ? (
                <>
                  <button type="button" className="button-secondary" disabled={busy || data.counts.open + data.counts.accepted === 0}
                    onClick={() => quiet(call(`${base}/mark-present`, { method: "POST" }))}>
                    {t("markPresent")}
                  </button>
                  <button type="button" className="button-secondary" disabled={busy}
                    onClick={() => quiet((async () => {
                      const ok = await confirm({ message: t("closeConfirm"), confirmLabel: t("close") });
                      if (ok) await call(`${base}/close`, { method: "POST" }, t("closed"));
                    })())}>
                    {t("close")}
                  </button>
                </>
              ) : null}
            </div>
          ) : null}
          {canManage && data.closed && data.protocols.length === 0 ? (
            <div>
              <button type="button" className="button-ghost" disabled={busy} onClick={() => quiet(call(`${base}/reopen`, { method: "POST" }))}>
                {t("reopen")}
              </button>
            </div>
          ) : null}
        </>
      )}
    </div>
  );
}
