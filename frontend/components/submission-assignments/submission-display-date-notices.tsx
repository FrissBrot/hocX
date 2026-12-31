"use client";

import { useCallback, useEffect, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { StatusBanner } from "@/components/ui/status-banner";
import { useConfirm } from "@/contexts/confirm-context";
import { useToast } from "@/contexts/toast-context";
import { browserApiFetch } from "@/lib/api/client";
import { formatDate, formatDateTime } from "@/lib/utils/format";
import type { SubmissionDisplayDateNotice, SubmissionDisplayDateNoticeList, SubmissionDisplayDateNoticeResult } from "@/types/api";

type Action = "undo" | "confirm" | "write-capture";

type NoticeGroup = { key: string; elementRef: string; targetDate: string; notices: SubmissionDisplayDateNotice[] };

/** Offene Hinweise desselben Elements und Termin-Datums zusammen (Sammel-Rückgängig/-Bestätigen). */
export function groupPendingNotices(notices: SubmissionDisplayDateNotice[]): NoticeGroup[] {
  const groups = new Map<string, NoticeGroup>();
  for (const notice of notices) {
    if (notice.status !== "pending") continue;
    const key = `${notice.element_ref}|${notice.target_date}`;
    const group = groups.get(key) ?? { key, elementRef: notice.element_ref, targetDate: notice.target_date, notices: [] };
    group.notices.push(notice);
    groups.set(key, group);
  }
  return [...groups.values()];
}

/**
 * Hinweis im Upload-Verlauf (1.19 B++): hocX hat das Anzeigedatum der Bilder einer Einreichung auf das
 * Termin-Datum gesetzt. Aktionen «Rückgängig», «Bestätigen» und - zuletzt, optisch zurückgenommen -
 * «Aufnahmedatum auch ändern» (mit Rückfrage). Ohne Recht nur lesbar. `elementRef` grenzt auf ein
 * Element ein (Element-Dialog), ohne zeigt die Liste der ganzen Abgabe die Element-Bezeichnung.
 */
export function SubmissionDisplayDateNotices({
  assignmentId,
  elementRef,
  elementLabel,
  reloadKey,
}: {
  assignmentId: string;
  elementRef?: string;
  elementLabel?: (ref: string) => string;
  reloadKey?: unknown;
}) {
  const t = useTranslations("submissionAssignments.displayDate");
  const locale = useLocale();
  const confirm = useConfirm();
  const showToast = useToast();
  const [data, setData] = useState<SubmissionDisplayDateNoticeList | null>(null);
  const [busy, setBusy] = useState(false);
  const [expanded, setExpanded] = useState<Set<string>>(new Set());

  const load = useCallback(async () => {
    const query = elementRef ? `?element_ref=${encodeURIComponent(elementRef)}` : "";
    try {
      setData(await browserApiFetch<SubmissionDisplayDateNoticeList>(`/api/submission-assignments/${assignmentId}/display-date-notices${query}`));
    } catch {
      setData(null);
    }
  }, [assignmentId, elementRef]);

  useEffect(() => {
    void load();
  }, [load, reloadKey]);

  if (!data || data.notices.length === 0) return null;

  async function run(action: Action, notices: SubmissionDisplayDateNotice[]) {
    if (action === "write-capture") {
      const count = notices.reduce((sum, notice) => sum + notice.file_count, 0);
      // Design Nr. 87: nur im Dialog, die heikle Aktion in Rot
      const ok = await confirm({
        title: t("writeConfirmTitle"),
        message: `${t("writeConfirmSummary", { count, date: formatDate(notices[0]?.target_date) })} ${t("writeConfirmMessage", { count })}`,
        confirmLabel: t("writeConfirmLabel"),
        tone: "danger",
      });
      if (!ok) return;
    }
    setBusy(true);
    try {
      const result = await browserApiFetch<SubmissionDisplayDateNoticeResult>(
        `/api/submission-assignments/${assignmentId}/display-date-notices/${action}`,
        { method: "POST", body: JSON.stringify({ notice_ids: notices.map((notice) => notice.id) }) },
      );
      if (action === "write-capture" && result.failed > 0) {
        showToast(t("writePartial", { failed: result.failed, total: result.files + result.failed }), "error");
      } else {
        showToast(t(`${action === "write-capture" ? "write" : action}Done`, { count: notices.length }), "success");
      }
      await load();
    } catch (error) {
      showToast(error instanceof Error ? error.message : t("actionFailed"), "error");
    } finally {
      setBusy(false);
    }
  }

  function actions(notices: SubmissionDisplayDateNotice[], bulk: boolean) {
    if (!data?.can_manage) return null;
    return (
      <div className="subm-date-notice-actions">
        <button type="button" className="button-secondary" disabled={busy} onClick={() => void run("undo", notices)}>
          {bulk ? t("undoAll") : t("undo")}
        </button>
        <button type="button" className="button-secondary" disabled={busy} onClick={() => void run("confirm", notices)}>
          {bulk ? t("confirmAll") : t("confirm")}
        </button>
        {data.can_write_capture ? (
          <button type="button" className="button-ghost" disabled={busy} onClick={() => void run("write-capture", notices)}>
            {t("writeCapture")}
          </button>
        ) : null}
      </div>
    );
  }

  const groups = groupPendingNotices(data.notices);
  const decided = data.notices.filter((notice) => notice.status !== "pending");
  const where = (ref: string) => (elementLabel ? t("whereElement", { element: elementLabel(ref) }) : "");

  return (
    <div className="subm-log-list subm-date-notices" data-testid="submission-display-date-notices">
      {groups.map((group) => {
        const files = group.notices.reduce((sum, notice) => sum + notice.file_count, 0);
        const date = formatDate(group.targetDate);
        const single = group.notices.length === 1;
        const open = expanded.has(group.key);
        return (
          // Design Nr. 87: Hinweis als Info-Fläche über dem Verlauf, Aktionen gleichwertig, die heikle zuletzt
          <div key={group.key} className="subm-date-notice-banner" role="status" data-testid="submission-display-date-notice">
            <div className="subm-log-body">
              <strong className="subm-date-notice-text">
                {single ? t("noticeSingle", { count: files, date }) : t("noticeGroup", { uploads: group.notices.length, count: files, date })}
                {where(group.elementRef)}
              </strong>
              <div className="subm-log-detail">{data.can_manage ? t("noticeHint") : t("noticeHintReadOnly")}</div>
              {actions(group.notices, !single)}
              {!single ? (
                <>
                  <button
                    type="button"
                    className="button-ghost subm-date-notice-toggle"
                    aria-expanded={open}
                    onClick={() =>
                      setExpanded((current) => {
                        const next = new Set(current);
                        if (next.has(group.key)) next.delete(group.key);
                        else next.add(group.key);
                        return next;
                      })
                    }
                  >
                    {open ? t("hideUploads") : t("showUploads")}
                  </button>
                  {open ? (
                    <div className="subm-log-list">
                      {group.notices.map((notice) => (
                        <div key={notice.id} className="subm-log-entry">
                          <span className="subm-log-dot" />
                          <div className="subm-log-body">
                            <div className="subm-log-header">
                              <span>{t("uploadLine", { count: notice.file_count })}</span>
                              <span className="subm-log-time">{formatDateTime(notice.submitted_at ?? notice.created_at, locale)}</span>
                            </div>
                            {actions([notice], false)}
                          </div>
                        </div>
                      ))}
                    </div>
                  ) : null}
                </>
              ) : null}
            </div>
          </div>
        );
      })}
      {/* Teilweise fehlgeschlagen (Design Nr. 87): rote Fläche über dem Verlauf */}
      {decided.filter((notice) => notice.status === "capture_written" && notice.failed_count > 0).map((notice) => (
        <StatusBanner key={`failed-${notice.id}`} tone="error" message={t("writeFailedTitle", { failed: notice.failed_count, total: notice.file_count })} />
      ))}
      {decided.map((notice) => (
        <div key={notice.id} className="subm-log-entry" data-testid="submission-display-date-notice-done">
          <span className="subm-log-dot" />
          <div className="subm-log-body">
            <div className="subm-log-header">
              <span>{t("noticeSingle", { count: notice.file_count, date: formatDate(notice.target_date) })}{where(notice.element_ref)}</span>
            </div>
            <div className="subm-log-detail">
              {t(`done.${notice.status}`, {
                name: notice.decided_by_name ?? t("someone"),
                date: notice.decided_at ? formatDateTime(notice.decided_at, locale) : "",
              })}
              {notice.status === "capture_written" && notice.failed_count > 0
                ? ` ${t("writePartial", { failed: notice.failed_count, total: notice.file_count })}`
                : ""}
            </div>
          </div>
        </div>
      ))}
    </div>
  );
}
