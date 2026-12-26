"use client";

import { redirectIfEncryptionRequired } from "@/lib/protected-download";
import { useEffect, useRef, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { ActionIcon } from "@/components/ui/action-icons";
import { ActionMenu } from "@/components/ui/action-menu";
import { Badge, BadgeVariant } from "@/components/ui/badge";
import { ClassificationBadge } from "@/components/ui/classification-badge";
import { ClassificationDialog } from "@/components/classification/classification-dialog";
import { DataTable } from "@/components/ui/data-table";
import { FilterTabs } from "@/components/ui/filter-tabs";
import { Modal } from "@/components/ui/modal";
import { StatusBanner } from "@/components/ui/status-banner";
import { Tabs } from "@/components/ui/tabs";
import { useConfirm } from "@/contexts/confirm-context";
import { useToast } from "@/contexts/toast-context";
import { browserApiFetch } from "@/lib/api/client";
import { useEventFieldConfig } from "@/lib/hooks/use-event-field-config";
import {
  assignmentAudience,
  assignmentTiming,
  doneNoun,
  doneTotal,
  elementFilterCounts,
  elementFilterKind,
  type ElementFilter,
} from "@/lib/submissions/display";
import { cannotSubmitText, dayMonthShort, elementOutstanding, elementStateKind, swissTodayIso } from "@/lib/submissions/outstanding";
import { responsibleNameList } from "@/lib/submissions/responsible-names";
import { formatDate, formatDateTime } from "@/lib/utils/format";
import {
  SectionKey,
  initials,
  singleParticipantEventFields,
} from "@/components/submission-assignments/submission-assignment-form";
import { AssignmentKindIcon, SubmissionProgress } from "@/components/submission-assignments/submission-assignment-card";
import { assignmentPreferredLink, assignmentPublicUrl } from "@/components/submission-assignments/submission-share-link";
import { SubmissionShareModal } from "@/components/submission-assignments/submission-qr";
import { SubmissionDisplayDateNotices } from "@/components/submission-assignments/submission-display-date-notices";
import type {
  AssignmentSummary,
  ParticipantSummary,
  StructuredListDefinition,
  SubmissionAssignment,
  SubmissionElementStatusEntry,
  SubmissionFile,
  SubmissionLink,
  SubmissionUploadLogEntry,
} from "@/types/api";

type TFunc = (key: string, values?: Record<string, string | number | Date>) => string;

const LOG_STATUS_KEYS: Record<string, string> = {
  upload_received: "logUploadReceived",
  quarantined: "logQuarantined",
  moved_to_storage: "logMovedToStorage",
  submitted: "logSubmitted",
  captcha_failed: "logCaptchaFailed",
  validation_failed: "logValidationFailed",
  element_closed: "logElementClosed",
  upload_error: "logUploadError",
  scan_clean: "logScanClean",
  scan_pending: "logScanPending",
  scan_infected: "logScanInfected",
  rescan_clean: "logRescanClean",
  rescan_infected: "logRescanInfected",
  rescan_pending: "logRescanPending",
};

const LOG_STATUS_VARIANT: Record<string, BadgeVariant> = {
  upload_received: "neutral",
  quarantined: "warning",
  moved_to_storage: "success",
  submitted: "success",
  captcha_failed: "warning",
  validation_failed: "warning",
  element_closed: "warning",
  upload_error: "danger",
  scan_clean: "success",
  scan_pending: "warning",
  scan_infected: "danger",
  rescan_clean: "success",
  rescan_infected: "danger",
  rescan_pending: "warning",
};

const SCAN_STATUS_KEYS: Record<string, string> = { clean: "scanClean", pending: "scanPending", error: "scanError", infected: "scanInfected" };
const SCAN_STATUS_VARIANT: Record<string, BadgeVariant> = { clean: "success", pending: "warning", error: "danger", infected: "danger" };

function logLabel(status: string, t: TFunc): string {
  return LOG_STATUS_KEYS[status] ? t(LOG_STATUS_KEYS[status]) : status;
}

/** Status-Text je Abgabefeld (1.14): Noch nicht offen / Öffnet am …, Offen, noch nichts,
 * Eingereicht, Geschlossen, Überfällig; Scan-Zustände gehen vor. */
function statusLabel(element: SubmissionElementStatusEntry, t: TFunc, todayIso: string, keepOpen: boolean): string {
  if (element.status === "submitted") {
    if (element.files.some((f) => f.scan_status === "error")) return t("scanError");
    if (element.files.some((f) => f.scan_status === "pending")) return t("statusInQuarantine");
  }
  const kind = elementStateKind(element, todayIso, keepOpen);
  if (kind === "upcoming" && element.window_start) return t("elementState.opensOn", { date: dayMonthShort(element.window_start) });
  return t(`elementState.${kind}`);
}

// Grün = abgegeben, gelb = in Prüfung bzw. offen ohne Einreichung, grau = noch nicht offen oder ohne
// Abgabe geschlossen, rot = Frist vorbei ohne Abgabe bzw. Scanfehler (wie im Design «Abgaben neu»).
function statusVariant(element: SubmissionElementStatusEntry, todayIso: string, keepOpen: boolean): BadgeVariant {
  if (element.files.some((f) => f.scan_status === "error")) return "danger";
  if (element.files.some((f) => f.scan_status === "pending")) return "warning";
  if (element.status === "submitted") return "success";
  if (element.status === "closed") return element.files.length ? "success" : "neutral";
  const kind = elementOutstanding(element, todayIso, keepOpen);
  if (kind === "overdue") return "danger";
  if (kind === "upcoming") return "neutral";
  return "warning";
}

function DownloadIcon() {
  return (
    <svg viewBox="0 0 24 24" aria-hidden="true" width="14" height="14">
      <path d="M12 3v12m0 0 4.5-4.5M12 15l-4.5-4.5" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" />
      <path d="M4 17v2a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-2" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}

function FileIcon() {
  return (
    <svg viewBox="0 0 24 24" aria-hidden="true" width="14" height="14">
      <path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8l-5-5z" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinejoin="round" />
      <path d="M14 3v5h5" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinejoin="round" />
    </svg>
  );
}

function LinkIcon() {
  return (
    <svg viewBox="0 0 24 24" aria-hidden="true" width="18" height="18">
      <path d="M10 14a4 4 0 0 0 5.66 0l3-3a4 4 0 0 0-5.66-5.66l-1 1" fill="none" stroke="currentColor" strokeWidth="1.75" strokeLinecap="round" />
      <path d="M14 10a4 4 0 0 0-5.66 0l-3 3a4 4 0 0 0 5.66 5.66l1-1" fill="none" stroke="currentColor" strokeWidth="1.75" strokeLinecap="round" />
    </svg>
  );
}

function QrIcon() {
  return (
    <svg viewBox="0 0 24 24" aria-hidden="true" width="18" height="18">
      <path d="M4 4h6v6H4zM14 4h6v6h-6zM4 14h6v6H4z" fill="none" stroke="currentColor" strokeWidth="1.75" strokeLinejoin="round" />
      <path d="M14 14h2v2h-2zM18 18h2v2h-2zM14 18h2M18 14h2" fill="none" stroke="currentColor" strokeWidth="1.75" strokeLinecap="round" />
    </svg>
  );
}

async function downloadBlob(url: string, filename: string) {
  const { browserApiBaseUrl } = await import("@/lib/api/client");
  const absoluteUrl = url.startsWith("http") ? url : `${browserApiBaseUrl}${url}`;
  const res = await fetch(absoluteUrl, { credentials: "include" });
  // Klassifizierung K8: vertraulich -> Passwort-Seite statt Fehler
  if (!res.ok && (await redirectIfEncryptionRequired(res))) return;
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  const blob = await res.blob();
  const blobUrl = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = blobUrl;
  a.download = filename;
  a.click();
  URL.revokeObjectURL(blobUrl);
}

type DetailTab = "submissions" | "files" | "settings" | "history";

type Props = {
  assignment: SubmissionAssignment;
  summary: AssignmentSummary | undefined;
  links: SubmissionLink[];
  availableParticipants: ParticipantSummary[];
  availableLists: StructuredListDefinition[];
  canManage: boolean;
  canReview: boolean;
  /** Filter beim Öffnen (z. B. «Fehlt» aus einem Hinweis der Übersicht) */
  initialFilter?: ElementFilter;
  onBack: () => void;
  onEdit: (section?: SectionKey | null) => void;
  onDelete: () => void;
  onManageLinks: () => void;
  onSummaryChange: (summary: AssignmentSummary) => void;
  onCompletedChange: (completedAt: string | null) => void;
};

/**
 * Detailseite einer Abgabe (Design «hocX Abgaben neu», 1.15): Kopf mit Satz, Zahl und Link für
 * Einreichende, Reiter Einreichungen / Dateien / Einstellungen / Verlauf. Ein Abgabefeld öffnet
 * sich als Dialog mit Dateien, Schliessen/Wieder öffnen und Protokoll.
 */
export function SubmissionAssignmentDetail({
  assignment,
  summary,
  links,
  availableParticipants,
  availableLists,
  canManage,
  canReview,
  initialFilter = "all",
  onBack,
  onEdit,
  onDelete,
  onManageLinks,
  onSummaryChange,
  onCompletedChange,
}: Props) {
  const t = useTranslations("submissionAssignments");
  const locale = useLocale();
  const showToast = useToast();
  const confirm = useConfirm();
  const eventFields = useEventFieldConfig();
  // Klassifizierung (1.16, K5): Stufe des Auftrags, Abgabe-Dateien erben sie
  const tClass = useTranslations("files.classification");
  const [classification, setClassification] = useState(assignment.classification ?? 1);
  const classificationLevel = Math.max(classification, assignment.classification_min ?? 0);
  const [classifying, setClassifying] = useState(false);
  const [elements, setElements] = useState<SubmissionElementStatusEntry[]>([]);
  const [loading, setLoading] = useState(true);
  const [loadFailed, setLoadFailed] = useState(false);
  const [filter, setFilter] = useState<ElementFilter>(initialFilter);
  const [tab, setTab] = useState<DetailTab>("submissions");
  const [elementModal, setElementModal] = useState<SubmissionElementStatusEntry | null>(null);
  const [elementLog, setElementLog] = useState<SubmissionUploadLogEntry[]>([]);
  const [elementLogLoading, setElementLogLoading] = useState(false);
  const [history, setHistory] = useState<SubmissionUploadLogEntry[] | null>(null);
  const [historyFailed, setHistoryFailed] = useState(false);
  const [clamav, setClamav] = useState<"online" | "offline" | "unknown">("unknown");
  const [zipLoading, setZipLoading] = useState(false);
  const [shareOpen, setShareOpen] = useState(false);
  const rescanTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const assignmentId = assignment.id;

  const todayIso = swissTodayIso();
  const keepOpen = Boolean(assignment.keep_open_after_end);
  const isInternal = assignment.access_mode === "internal";
  const publicUrl = isInternal ? null : assignmentPublicUrl(assignment, links);
  const preferredLink = isInternal ? null : assignmentPreferredLink(assignment, links);

  function clearRescanTimer() {
    if (rescanTimerRef.current !== null) {
      clearTimeout(rescanTimerRef.current);
      rescanTimerRef.current = null;
    }
  }

  async function refreshElements(): Promise<SubmissionElementStatusEntry[]> {
    const data = await browserApiFetch<SubmissionElementStatusEntry[]>(`/api/submission-assignments/${assignmentId}/elements`);
    setElements(data);
    void browserApiFetch<{ status: string }>("/api/clamav/status").then(
      (d) => setClamav(d.status === "online" ? "online" : "offline"),
      () => setClamav("offline"),
    );
    void browserApiFetch<AssignmentSummary>(`/api/submission-assignments/${assignmentId}/summary`).then(onSummaryChange).catch(() => {});
    // «Abgeschlossen» kann sich nach Schliessen/Wiederöffnen ändern
    void browserApiFetch<SubmissionAssignment[]>("/api/submission-assignments")
      .then((fresh) => {
        const current = fresh.find((item) => item.id === assignmentId);
        if (current) onCompletedChange(current.completed_at ?? null);
      })
      .catch(() => {});
    return data;
  }

  function scheduleAutoRescan(delayMs: number) {
    clearRescanTimer();
    rescanTimerRef.current = setTimeout(async () => {
      try {
        const result = await browserApiFetch<{ scanned: number; clean: number; infected: number; still_pending: number }>(
          `/api/submission-assignments/${assignmentId}/rescan-pending`,
          { method: "POST" },
        );
        const data = await refreshElements();
        if (data.some((el) => el.files.some((f) => f.scan_status === "pending"))) scheduleAutoRescan(30000);
        if (result.clean > 0 || result.infected > 0) {
          showToast(
            result.infected > 0 ? t("virusScanInfectedFound", { count: result.infected }) : t("virusScanClean", { count: result.clean }),
            result.infected > 0 ? "error" : "success",
          );
        }
      } catch {
        scheduleAutoRescan(30000);
      }
    }, delayMs);
  }

  async function load() {
    setLoading(true);
    setLoadFailed(false);
    try {
      const data = await refreshElements();
      // Nachscannen ist eine Verwaltungsaktion (POST …/rescan-pending verlangt submissions.manage)
      if (canManage && data.some((el) => el.files.some((f) => f.scan_status === "pending"))) scheduleAutoRescan(5000);
    } catch (error) {
      setLoadFailed(true);
      showToast(error instanceof Error ? error.message : t("elementsLoadFailed"), "error");
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    setElements([]);
    setHistory(null);
    setTab("submissions");
    setFilter(initialFilter);
    void load();
    return () => clearRescanTimer();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [assignmentId]);

  async function loadHistory() {
    setHistoryFailed(false);
    try {
      setHistory(await browserApiFetch<SubmissionUploadLogEntry[]>(`/api/submission-assignments/${assignmentId}/upload-log`));
    } catch {
      setHistoryFailed(true);
    }
  }

  function selectTab(id: string) {
    const next = id as DetailTab;
    setTab(next);
    if (next === "history" && history === null) void loadHistory();
  }

  async function copyLink() {
    if (!publicUrl) return;
    try {
      await navigator.clipboard.writeText(publicUrl);
      showToast(t("cards.linkCopied"), "success");
    } catch {
      showToast(t("cards.copyFailed"), "error");
    }
  }

  async function openElement(element: SubmissionElementStatusEntry) {
    setElementModal(element);
    setElementLog([]);
    setElementLogLoading(true);
    try {
      setElementLog(
        await browserApiFetch<SubmissionUploadLogEntry[]>(
          `/api/submission-assignments/${assignmentId}/upload-log?element_ref=${encodeURIComponent(element.element_ref)}`,
        ),
      );
    } catch {
      showToast(t("logLoadFailed"), "error");
    } finally {
      setElementLogLoading(false);
    }
  }

  async function elementAction(element: SubmissionElementStatusEntry, action: "close" | "reopen" | "restore-withdrawn") {
    const toast = { close: ["elementClosedToast", "elementCloseFailed"], reopen: ["elementReopenedToast", "elementReopenFailed"], "restore-withdrawn": ["withdrawnRestoredToast", "withdrawnRestoreFailed"] }[action];
    try {
      const updated = await browserApiFetch<SubmissionElementStatusEntry>(
        `/api/submission-assignments/${assignmentId}/elements/${element.element_ref}/${action}`,
        { method: "POST" },
      );
      setElements((current) => current.map((el) => (el.element_ref === element.element_ref ? updated : el)));
      setElementModal((current) => (current?.element_ref === element.element_ref ? updated : current));
      setHistory(null);
      void browserApiFetch<AssignmentSummary>(`/api/submission-assignments/${assignmentId}/summary`).then(onSummaryChange).catch(() => {});
      showToast(t(toast[0]), "success");
    } catch (error) {
      showToast(error instanceof Error ? error.message : t(toast[1]), "error");
    }
  }

  // Eine eingereichte Datei endgültig löschen, z. B. auf Wunsch der einreichenden Person (PRIV-003).
  async function deleteFile(file: SubmissionFile) {
    const ok = await confirm({ message: t("deleteFileConfirm", { name: file.original_name }), tone: "danger", confirmLabel: t("delete") });
    if (!ok) return;
    try {
      await browserApiFetch(file.content_url.replace(/\/content$/, ""), { method: "DELETE" });
      const data = await refreshElements();
      setElementModal((current) => (current ? data.find((el) => el.element_ref === current.element_ref) ?? null : null));
      showToast(t("fileDeletedToast"), "success");
    } catch (error) {
      showToast(error instanceof Error ? error.message : t("fileDeleteFailed"), "error");
    }
  }

  async function downloadZip() {
    setZipLoading(true);
    try {
      await downloadBlob(`/api/submission-assignments/${assignmentId}/download-zip`, `${assignment.title || "abgaben"}.zip`);
    } catch (error) {
      showToast(error instanceof Error ? error.message : t("downloadFailed"), "error");
    } finally {
      setZipLoading(false);
    }
  }

  async function downloadFile(file: SubmissionFile) {
    try {
      // download=true: Speichern (vertraulich -> Passwort-Seite, K8)
      await downloadBlob(`${file.content_url}?download=true`, file.original_name);
    } catch (error) {
      showToast(error instanceof Error ? error.message : t("downloadFailed"), "error");
    }
  }

  // Verantwortlich: Terminfeld (mit Alias) bzw. Personenspalte der Liste
  const responsibleSource = assignment.responsible_participant_source;
  const responsibleLabel = !responsibleSource
    ? null
    : assignment.source_type === "list"
      ? availableLists.find((list) => list.id === assignment.list_definition_id)?.columns.find((column) => column.id === responsibleSource)?.title ?? null
      : assignment.source_type === "events"
        ? eventFields.label(responsibleSource, singleParticipantEventFields(t).find((field) => field.value === responsibleSource)?.label ?? responsibleSource)
        : null;
  const listName = availableLists.find((list) => list.id === assignment.list_definition_id)?.name ?? assignment.list_name ?? null;
  const sentence = [
    assignmentAudience(assignment, t, { listName }),
    assignmentTiming(assignment, t),
    responsibleLabel ? t("display.responsible", { name: responsibleLabel }) : null,
  ].filter(Boolean).join(". ");

  const counts = doneTotal(summary);
  const fileCount = elements.reduce((sum, element) => sum + element.files.length, 0);
  const filterCounts = elementFilterCounts(elements, todayIso, keepOpen);
  const visibleElements = filter === "all" ? elements : elements.filter((el) => elementFilterKind(el, todayIso, keepOpen) === filter);
  const hasPendingFiles = elements.some((el) => el.files.some((f) => f.scan_status === "pending"));
  const responsibleNames = (element: SubmissionElementStatusEntry) =>
    responsibleNameList(element, availableParticipants).map((name) => name ?? t("unknownParticipant")).join(", ");
  const elementColumnLabel = t("detail.elementColumn", { source: assignment.source_type });
  const elementLabelByRef = new Map(elements.map((element) => [element.element_ref, element.label]));
  const allFiles = elements.flatMap((element) => element.files.map((file) => ({ file, element })));
  const cannot = isInternal && canManage ? summary?.cannot_submit ?? 0 : 0;

  const menuItems = canManage
    ? [
        { label: t("detail.downloadZip"), onClick: () => void downloadZip(), disabled: zipLoading || fileCount === 0 },
        { label: t("manageLinksAction"), onClick: onManageLinks },
        { label: tClass("assignmentAction"), onClick: () => setClassifying(true) },
        { label: t("delete"), onClick: onDelete, danger: true, separatorBefore: true },
      ]
    : [{ label: t("detail.downloadZip"), onClick: () => void downloadZip(), disabled: zipLoading || fileCount === 0 }];

  const submissionsTab = (
    <div className="grid subm-detail-tab">
      {hasPendingFiles ? <StatusBanner tone="warning" message={t("filesInQuarantine")} /> : null}
      <FilterTabs
        variant="chips"
        ariaLabel={t("detail.filterLabel")}
        value={filter}
        onChange={setFilter}
        options={(["all", "missing", "done", "upcoming"] as const).map((value) => ({
          value,
          label: t(`detail.filter.${value}`),
          count: filterCounts[value],
        }))}
      />
      <DataTable
        className="subm-element-table"
        columns={[
          { key: "element", label: elementColumnLabel },
          { key: "status", label: t("detail.statusColumn") },
          { key: "files", label: t("filesLabel"), numeric: true },
          { key: "responsible", label: t("detail.responsibleColumn") },
        ]}
        emptyMessage={loading ? t("loadingEllipsis") : loadFailed ? t("elementsLoadFailed") : elements.length === 0 ? t("noElementsFound") : t("noMatches")}
      >
        {loading
          ? []
          : visibleElements.map((element) => {
              const names = responsibleNames(element);
              const sub = element.event_date
                ? formatDate(element.event_date)
                : element.window_end
                  ? t("deadlineNamed", { date: formatDate(element.window_end) })
                  : null;
              return (
                <tr key={element.element_ref} className="subm-detail-row">
                  <td>
                    <span className="subm-cell-main">
                      <button type="button" className="table-row-link subm-element-open" onClick={() => void openElement(element)}>
                        {element.label || t("elementFallback")}
                      </button>
                      {sub ? <span className="subm-cell-sub num">{sub}</span> : null}
                    </span>
                  </td>
                  <td>
                    <Badge variant={statusVariant(element, todayIso, keepOpen)} dot={statusVariant(element, todayIso, keepOpen) === "warning"}>
                      {statusLabel(element, t, todayIso, keepOpen)}
                    </Badge>
                  </td>
                  <td className="num num-end">
                    {element.files.length ? (
                      <span className="subm-file-count"><FileIcon />{element.files.length}</span>
                    ) : (
                      <span className="muted">–</span>
                    )}
                  </td>
                  <td>
                    {names ? (
                      <span className="subm-responsible">
                        <span className="subm-avatar" aria-hidden="true">{initials(names)}</span>
                        {names}
                      </span>
                    ) : (
                      <span className="muted">–</span>
                    )}
                  </td>
                </tr>
              );
            })}
      </DataTable>
    </div>
  );

  const filesTab = (
    <div className="grid subm-detail-tab">
      <div className="u-flex u-between u-wrap u-gap-2">
        <p className="muted subm-detail-note">{clamav === "offline" ? t("clamavOfflineHint") : t("clamavScanNote")}</p>
        <button type="button" className="button-secondary" onClick={() => void downloadZip()} disabled={zipLoading || fileCount === 0} title={t("downloadAllZipTitle")}>
          <DownloadIcon /> {zipLoading ? t("loadingEllipsis") : t("allFilesZip")}
        </button>
      </div>
      <DataTable
        columns={[
          { key: "name", label: t("detail.fileColumn") },
          { key: "element", label: elementColumnLabel },
          { key: "scan", label: t("detail.statusColumn") },
          { key: "actions", label: t("colActions") },
        ]}
        emptyMessage={loading ? t("loadingEllipsis") : t("noFilesPresent")}
      >
        {allFiles.map(({ file, element }) => (
          <tr key={file.id}>
            <td>
              {file.scan_status === "clean" ? (
                <a href={file.content_url} target="_blank" rel="noreferrer" className="subm-file-link">{file.original_name}</a>
              ) : (
                <span className="subm-file-name-muted">{file.original_name}</span>
              )}
            </td>
            <td>
              <button type="button" className="table-row-link" onClick={() => void openElement(element)}>{element.label || t("elementFallback")}</button>
            </td>
            <td>
              <Badge variant={SCAN_STATUS_VARIANT[file.scan_status] ?? "neutral"}>{SCAN_STATUS_KEYS[file.scan_status] ? t(SCAN_STATUS_KEYS[file.scan_status]) : file.scan_status}</Badge>
            </td>
            <td>
              <div className="u-flex u-gap-1">
                {file.scan_status === "clean" ? (
                  <button type="button" className="button-icon-soft" aria-label={t("downloadFileTitle")} title={t("downloadFileTitle")} onClick={() => void downloadFile(file)}>
                    <DownloadIcon />
                  </button>
                ) : null}
                {canManage ? (
                  <button type="button" className="button-icon-soft button-icon-soft-danger" aria-label={t("deleteFileAction")} title={t("deleteFileAction")} onClick={() => void deleteFile(file)}>
                    <ActionIcon name="delete" />
                  </button>
                ) : null}
              </div>
            </td>
          </tr>
        ))}
      </DataTable>
    </div>
  );

  const fileTypes = assignment.allowed_file_types.length ? assignment.allowed_file_types.join(", ") : t("allFileTypes");
  const settingsRows: [string, string][] = [
    [t("detail.settings.audience"), assignmentAudience(assignment, t, { listName })],
    [t("detail.settings.timing"), assignmentTiming(assignment, t)],
    [t("detail.settings.access"), isInternal ? t("accessMode.internal") : preferredLink ? t("detail.settings.viaLink", { name: preferredLink.name }) : t("createdNoLink")],
    [t("detail.settings.responsible"), responsibleLabel ?? t("noResponsibleAssigned")],
    [t("allowedFileTypesLabel"), fileTypes],
    [t("maxFilesLabel"), assignment.max_files_per_element ? String(assignment.max_files_per_element) : t("unlimited")],
    [t("maxSizeLabel"), t("maxSizeMb", { size: assignment.max_file_size_mb })],
  ];
  const settingsTab = (
    <div className="grid subm-detail-tab">
      <dl className="subm-kv">
        {settingsRows.map(([label, value]) => (
          <div key={label} className="subm-kv-row">
            <dt>{label}</dt>
            <dd>{value}</dd>
          </div>
        ))}
      </dl>
      {canManage ? (
        <div>
          <button type="button" className="button-secondary" onClick={() => onEdit(null)}>
            {t("detail.editSettings")}
          </button>
        </div>
      ) : null}
    </div>
  );

  const historyTab = (
    <div className="grid subm-detail-tab">
      {history !== null ? (
        <SubmissionDisplayDateNotices assignmentId={assignmentId} elementLabel={(ref) => elementLabelByRef.get(ref) ?? t("elementFallback")} />
      ) : null}
      <DataTable
        columns={[
          { key: "time", label: t("detail.timeColumn") },
          { key: "element", label: elementColumnLabel },
          { key: "status", label: t("detail.statusColumn") },
        ]}
        emptyMessage={historyFailed ? t("logLoadFailed") : history === null ? t("loadingEllipsis") : t("noEntriesPresent")}
      >
        {(history ?? []).map((entry) => (
          <tr key={entry.id}>
            <td className="num">{formatDateTime(entry.created_at, locale)}</td>
            <td>{elementLabelByRef.get(entry.element_ref) ?? t("elementFallback")}</td>
            <td>
              <div className="u-flex u-wrap u-gap-2">
                <Badge variant={LOG_STATUS_VARIANT[entry.status] ?? "neutral"}>{logLabel(entry.status, t)}</Badge>
                {entry.error_message ? <span className="muted">{entry.error_message}</span> : null}
              </div>
            </td>
          </tr>
        ))}
      </DataTable>
    </div>
  );

  return (
    <div className="grid subm-detail-page" data-testid="submission-detail">
      <div>
        <button type="button" className="subm-back-link" onClick={onBack}>
          <span aria-hidden="true">←</span> {t("detail.back")}
        </button>
      </div>
      <section className="panel subm-detail-panel" aria-labelledby="subm-detail-title">
        <div className="subm-detail-head">
          <AssignmentKindIcon assignment={assignment} />
          <div className="subm-detail-head-text">
            <h1 id="subm-detail-title" className="subm-detail-title">{assignment.title}</h1>
            <p className="subm-detail-sentence">{sentence}.</p>
            {assignment.description ? <p className="muted subm-detail-description">{assignment.description}</p> : null}
            {isInternal || assignment.completed_at || classificationLevel !== 1 ? (
              <div className="u-flex u-wrap u-gap-2 u-mt-1">
                {classificationLevel !== 1 ? <ClassificationBadge level={classificationLevel} /> : null}
                {isInternal ? <Badge variant="neutral">{t("accessMode.internalBadge")}</Badge> : null}
                {assignment.completed_at ? <Badge variant="success">{t("completedBadge")}</Badge> : null}
              </div>
            ) : null}
          </div>
          <div className="subm-detail-actions">
            {canManage ? (
              <button type="button" className="button-secondary" onClick={() => onEdit(null)}>
                {t("editAction")}
              </button>
            ) : null}
            <ActionMenu items={menuItems} ariaLabel={t("detail.moreActions")} />
          </div>
        </div>

        <div className={publicUrl || isInternal ? "subm-detail-top" : "subm-detail-top subm-detail-top-single"}>
          <div className="subm-detail-stats">
            <SubmissionProgress summary={summary} large />
            <span className="muted subm-detail-stats-caption">
              {t("detail.statsCaption", { noun: doneNoun(assignment, counts?.total ?? 0, t), files: fileCount })}
            </span>
          </div>
          {publicUrl ? (
            <div className="subm-share-box">
              <div className="subm-share-box-head">
                <LinkIcon />
                <span className="subm-share-box-title">
                  <strong>{t("detail.linkTitle")}</strong>
                  <span className="muted">{preferredLink ? t("share.viaLink", { name: preferredLink.name }) : t("share.noLogin")}</span>
                </span>
              </div>
              <div className="subm-share-box-url">
                <code className="subm-share-box-code" title={publicUrl}>{publicUrl}</code>
                <button type="button" className="button-secondary" onClick={() => void copyLink()}>
                  {t("detail.copy")}
                </button>
                <button type="button" className="button-icon" aria-label={t("share.showQr")} title={t("share.showQr")} onClick={() => setShareOpen(true)}>
                  <QrIcon />
                </button>
              </div>
            </div>
          ) : isInternal ? (
            <div className="subm-share-box subm-share-box-internal">
              <p className="subm-detail-note">{t("accessMode.internalDetail")}</p>
            </div>
          ) : null}
        </div>

        {cannot > 0 ? <StatusBanner tone="warning" message={cannotSubmitText(t, cannot, summary?.cannot_submit_names ?? [])} /> : null}

        <Tabs
          activeId={tab}
          onChange={selectTab}
          tabs={[
            { id: "submissions", label: t("detail.tabs.submissions"), count: elements.length, content: submissionsTab },
            { id: "files", label: t("detail.tabs.files"), count: fileCount, content: filesTab },
            { id: "settings", label: t("detail.tabs.settings"), content: settingsTab },
            { id: "history", label: t("detail.tabs.history"), content: historyTab },
          ]}
        />
      </section>

      <SubmissionShareModal open={shareOpen} title={assignment.title} url={publicUrl} linkName={preferredLink?.name ?? null} onClose={() => setShareOpen(false)} />

      <Modal
        open={elementModal !== null}
        onClose={() => setElementModal(null)}
        title={elementModal?.label || t("elementFallback")}
        description={assignment.title}
        size="wide"
      >
        {elementModal ? (
          <div className="grid subm-element-modal">
            <div className="status-row">
              <Badge variant={statusVariant(elementModal, todayIso, keepOpen)}>{statusLabel(elementModal, t, todayIso, keepOpen)}</Badge>
              {elementModal.window_start && elementModal.window_end ? (
                <span className="subm-modal-meta">{t("windowRange", { start: formatDate(elementModal.window_start), end: formatDate(elementModal.window_end) })}</span>
              ) : elementModal.window_end ? (
                <span className="subm-modal-meta">{t("deadlineNamed", { date: formatDate(elementModal.window_end) })}</span>
              ) : null}
              {responsibleNames(elementModal) ? (
                <span className="subm-responsible">
                  <span className="subm-avatar" aria-hidden="true">{initials(responsibleNames(elementModal))}</span>
                  {responsibleNames(elementModal)}
                </span>
              ) : null}
            </div>

            <div className="subm-modal-section">
              <div className="subm-modal-section-title">{t("filesLabel")}</div>
              {elementModal.files.length === 0 ? (
                <p className="muted">{t("noFilesPresent")}</p>
              ) : (
                <div className="subm-file-list subm-file-list-modal">
                  {elementModal.files.map((file) => (
                    <div key={file.id} className="subm-file-row">
                      <span className="subm-file-icon"><FileIcon /></span>
                      {file.scan_status === "clean" ? (
                        <a href={file.content_url} target="_blank" rel="noreferrer" className="subm-file-link">{file.original_name}</a>
                      ) : (
                        <span className="subm-file-name-muted">{file.original_name}</span>
                      )}
                      {file.scan_status === "clean" ? (
                        <button type="button" className="button-icon-soft" aria-label={t("downloadFileTitle")} title={t("downloadFileTitle")} onClick={() => void downloadFile(file)}>
                          <DownloadIcon />
                        </button>
                      ) : (
                        <Badge variant={SCAN_STATUS_VARIANT[file.scan_status] ?? "neutral"}>
                          {SCAN_STATUS_KEYS[file.scan_status] ? t(SCAN_STATUS_KEYS[file.scan_status]) : file.scan_status}
                        </Badge>
                      )}
                      {canManage ? (
                        <button type="button" className="button-icon-soft button-icon-soft-danger" aria-label={t("deleteFileAction")} title={t("deleteFileAction")} onClick={() => void deleteFile(file)}>
                          <ActionIcon name="delete" />
                        </button>
                      ) : null}
                    </div>
                  ))}
                </div>
              )}
            </div>

            {elementModal.withdrawn_count ? <StatusBanner tone="info" message={t("withdrawnInfo", { count: elementModal.withdrawn_count })} /> : null}

            <div className="table-toolbar-actions">
              {elementModal.withdrawn_count && canManage ? (
                <button type="button" className="button-ghost button-secondary" onClick={() => void elementAction(elementModal, "restore-withdrawn")}>
                  {t("restoreWithdrawnAction")}
                </button>
              ) : null}
              {!canReview ? null : elementModal.status === "closed" ? (
                <button type="button" className="button-ghost button-secondary subm-reopen-button" onClick={() => void elementAction(elementModal, "reopen")}>
                  {t("reopenAction")}
                </button>
              ) : (
                <button type="button" className="button-ghost button-secondary subm-close-button" onClick={() => void elementAction(elementModal, "close")}>
                  {t("closeElementAction")}
                </button>
              )}
            </div>

            <div className="subm-modal-section">
              <div className="subm-modal-section-title">{t("logLabel")}</div>
              <SubmissionDisplayDateNotices assignmentId={assignmentId} elementRef={elementModal.element_ref} />
              {elementLogLoading ? (
                <p className="muted">{t("loadingEllipsis")}</p>
              ) : elementLog.length === 0 ? (
                <p className="muted">{t("noEntriesPresent")}</p>
              ) : (
                <div className="subm-log-list">
                  {elementLog.map((entry) => {
                    const variant = LOG_STATUS_VARIANT[entry.status] ?? "neutral";
                    const tone = variant === "danger" ? "error" : variant;
                    return (
                      <div key={entry.id} className={`subm-log-entry subm-log-entry-${tone}`}>
                        <span className="subm-log-dot" />
                        <div className="subm-log-body">
                          <div className="subm-log-header">
                            <Badge variant={variant}>{logLabel(entry.status, t)}</Badge>
                            <span className="subm-log-time">{formatDateTime(entry.created_at, locale)}</span>
                          </div>
                          {entry.error_message ? <div className="subm-log-detail">{entry.error_message}</div> : null}
                        </div>
                      </div>
                    );
                  })}
                </div>
              )}
            </div>
          </div>
        ) : null}
      </Modal>
      {classifying ? (
        <ClassificationDialog
          open
          onClose={() => setClassifying(false)}
          objectName={assignment.title}
          description={tClass("assignmentDescription")}
          current={classification}
          onSubmit={async (level, reason) => {
            const saved = await browserApiFetch<SubmissionAssignment>(`/api/submission-assignments/${assignment.id}/classification`, {
              method: "PUT",
              body: JSON.stringify({ classification: level, reason }),
              stepUpDescription: tClass("stepUpDescription"),
            });
            setClassification(saved?.classification ?? level);
            showToast(tClass("assignmentSavedToast"), "success");
          }}
        />
      ) : null}
    </div>
  );
}
