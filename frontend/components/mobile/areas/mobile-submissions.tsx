"use client";

import { redirectIfEncryptionRequired } from "@/lib/protected-download";
import { responsibleNameList } from "@/lib/submissions/responsible-names";
import { useEffect, useMemo, useState } from "react";
import { useLocale, useTranslations } from "next-intl";
import { useTagConfig } from "@/lib/hooks/use-tag-config";

import { MobileIcon, type MobileIconName } from "@/components/mobile/mobile-icons";
import { useOpenMore } from "@/components/mobile/mobile-shell";
import {
  MobileActionSheet,
  MobileAvatar,
  MobileChip,
  MobileChipRow,
  MobileEmpty,
  MobileFab,
  MobileGroupCard,
  MobileListRow,
  MobileProgress,
  MobileSubHeader,
} from "@/components/mobile/mobile-ui";
import { dateParts } from "@/components/mobile/mobile-utils";
import { FileTypeTile } from "@/components/mobile/areas/mobile-files";
import {
  assignmentPayload,
  formFromAssignment,
  FormState,
  initialForm,
  SectionKey,
  SubmissionAssignmentFormModal,
} from "@/components/submission-assignments/submission-assignment-form";
import { SubmissionLinkManager } from "@/components/submission-assignments/submission-link-manager";
import { SubmissionCreatedModal } from "@/components/submission-assignments/submission-share-link";
import { SubmissionAssignmentWizard } from "@/components/submission-assignments/submission-assignment-wizard";
import { cannotSubmitText, missingCount, nextClosesInDays, swissTodayIso } from "@/lib/submissions/outstanding";
import { assignmentLine, doneNoun, doneTotal, elementFilterCounts, elementFilterKind, type ElementFilter } from "@/lib/submissions/display";
import { SubmissionDisplayDateNotices } from "@/components/submission-assignments/submission-display-date-notices";
import { SubmissionShareModal } from "@/components/submission-assignments/submission-qr";
import { assignmentPreferredLink, assignmentPublicUrl } from "@/components/submission-assignments/submission-share-link";
import { boxHintTarget, useBoxHintText } from "@/components/submission-assignments/submission-box-hint";
import { assignmentBoxHint, splitOpenAssignments, type BoxHint } from "@/lib/submissions/box-availability";
import { FilterTabs } from "@/components/ui/filter-tabs";
import { StatusBanner } from "@/components/ui/status-banner";
import { Modal } from "@/components/ui/modal";
import { SearchInput } from "@/components/ui/search-input";
import { useConfirm } from "@/contexts/confirm-context";
import { useToast } from "@/contexts/toast-context";
import { browserApiBaseUrl, browserApiFetch } from "@/lib/api/client";
import { formatFileSize } from "@/lib/utils/format";
import type {
  AssignmentSummary,
  CycleConfigSummary,
  EventSummary,
  ParticipantSummary,
  StructuredListDefinition,
  SubmissionAssignment,
  SubmissionElementStatusEntry,
  SubmissionLink,
  SubmissionReviewerCandidate,
  SubmissionSourceType,
  SubmissionUploadLogEntry,
} from "@/types/api";

// Führende Quell-Icon-Kachel in den Listenzeilen (Design «Abgaben Mobile»): dekorativ,
// bildet die bereits im Untertitel genannte Quelle ab, legt nichts Zusätzliches offen.
const SOURCE_ICON: Record<SubmissionSourceType, MobileIconName> = {
  events: "calendar",
  list: "menu",
  manual: "document",
};


function elementState(element: SubmissionElementStatusEntry): "submitted" | "quarantine" | "closed" | "open" | "missed" | "pending" {
  if (element.status === "closed") return "closed";
  if (element.status === "submitted") return element.files.some((file) => file.scan_status === "pending" || file.scan_status === "error") ? "quarantine" : "submitted";
  const now = new Date();
  if (element.window_end && now > new Date(element.window_end)) return "missed";
  if (element.window_start && now < new Date(element.window_start)) return "pending";
  return "open";
}

async function download(path: string, filename: string) {
  const response = await fetch(path.startsWith("http") ? path : `${browserApiBaseUrl}${path}`, { credentials: "include" });
  // Klassifizierung K8: vertraulich -> Passwort-Seite statt Fehler
  if (!response.ok && (await redirectIfEncryptionRequired(response))) return;
  if (!response.ok) throw new Error(`HTTP ${response.status}`);
  const url = URL.createObjectURL(await response.blob());
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = filename;
  anchor.click();
  URL.revokeObjectURL(url);
}

export function MobileSubmissions({
  initialAssignments,
  initialLinks,
  availableLists,
  availableEvents,
  availableParticipants,
  availableCycleConfigs,
  listsHidden = false,
  participantsHidden = false,
  tenantName,
  availableReviewers = [],
  canManage = true,
  canReview = true,
}: {
  initialAssignments: SubmissionAssignment[];
  initialLinks: SubmissionLink[];
  availableLists: StructuredListDefinition[];
  availableEvents: EventSummary[];
  availableParticipants: ParticipantSummary[];
  availableCycleConfigs: CycleConfigSummary[];
  /** Listen/Personen wegen eines fehlenden Rechts nicht geladen (Hinweis im Formular, A-11) */
  listsHidden?: boolean;
  participantsHidden?: boolean;
  tenantName: string | null;
  /** Wählbare Prüfer (nur mit submissions.manage geladen, Migration 0195) */
  availableReviewers?: SubmissionReviewerCandidate[];
  /** submissions.manage: Aufträge und Links verwalten; ohne nur lesen (Prüfer, Phase 4) */
  canManage?: boolean;
  /** submissions.review: Elemente schliessen und wieder öffnen */
  canReview?: boolean;
}) {
  const t = useTranslations("submissionAssignments");
  const tMobile = useTranslations("mobile");
  // Vorschläge für die Pendenzen-Tags einer Abgabe (Migration 0202)
  const { tagConfig: todoTagConfig } = useTagConfig();
  const locale = useLocale();
  const openMore = useOpenMore();
  const confirm = useConfirm();
  const showToast = useToast();
  const [assignments, setAssignments] = useState(initialAssignments);
  const [links, setLinks] = useState(initialLinks);
  const [summaries, setSummaries] = useState<Record<string, AssignmentSummary>>({});
  const [clamav, setClamav] = useState<"online" | "offline" | "unknown">("unknown");
  const [search, setSearch] = useState("");
  const [completion, setCompletion] = useState<"open" | "completed">("open");
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [elements, setElements] = useState<SubmissionElementStatusEntry[]>([]);
  const [elementFilter, setElementFilter] = useState<ElementFilter>("all");
  const [openElement, setOpenElement] = useState<SubmissionElementStatusEntry | null>(null);
  const [log, setLog] = useState<SubmissionUploadLogEntry[]>([]);
  const [formOpen, setFormOpen] = useState(false);
  // «Neue Abgabe»: Erstell-Assistent (1.14); das Formular bleibt fürs Bearbeiten
  const [wizardOpen, setWizardOpen] = useState(false);
  const [editingId, setEditingId] = useState<string | null>(null);
  const [form, setForm] = useState<FormState>(initialForm);
  const [linksOpen, setLinksOpen] = useState(false);
  const [createdAssignment, setCreatedAssignment] = useState<SubmissionAssignment | null>(null);
  const [shareOpen, setShareOpen] = useState(false);
  const [actionsOpen, setActionsOpen] = useState(false);
  const boxHintTexts = useBoxHintText();
  // Abschnitt, den das Bearbeiten-Formular aufklappt (Knopf am Hinweis «Zurzeit nicht in der Abgabebox»)
  const [editSection, setEditSection] = useState<SectionKey | null>(null);
  const hintPillClass = (hint: BoxHint) =>
    hint.kind === "personalOnly" ? "mobile-neutral-pill" : hint.kind === "upcoming" ? "mobile-status-pill" : "mobile-warning-pill";
  const availableTags = useMemo(() => [...new Set(availableEvents.map((event) => event.tag).filter((tag): tag is string => !!tag))].sort(), [availableEvents]);
  // Alle Verantwortlichen eines Elements (mehrere = gemeinsam), null = niemand; Namen auch ohne
  // participants.read (vom Server mitgeliefert, A-6)
  const responsibleNames = (element: SubmissionElementStatusEntry) =>
    responsibleNameList(element, availableParticipants).filter(Boolean).join(", ") || null;
  const selected = assignments.find((assignment) => assignment.id === selectedId) ?? null;
  const logLabels: Record<string, string> = {
    upload_received: t("logUploadReceived"),
    quarantined: t("logQuarantined"),
    moved_to_storage: t("logMovedToStorage"),
    submitted: t("logSubmitted"),
    captcha_failed: t("logCaptchaFailed"),
    validation_failed: t("logValidationFailed"),
    element_closed: t("logElementClosed"),
    upload_error: t("logUploadError"),
    scan_clean: t("logScanClean"),
    scan_pending: t("logScanPending"),
    scan_infected: t("logScanInfected"),
    rescan_clean: t("logRescanClean"),
    rescan_infected: t("logRescanInfected"),
    rescan_pending: t("logRescanPending"),
  };

  useEffect(() => {
    browserApiFetch<{ status: string }>("/api/clamav/status").then(
      (status) => setClamav(status.status === "online" ? "online" : "offline"),
      () => setClamav("offline")
    );
    // Fortschritt aller Abgaben in einer Anfrage
    browserApiFetch<Record<string, AssignmentSummary>>("/api/submission-assignments/summaries")
      .then(setSummaries)
      .catch(() => {});
  }, [initialAssignments]);

  // «Für wen · Wann» wie auf dem Desktop (Design «Abgaben neu», 1.15)
  function sourceMeta(assignment: SubmissionAssignment): string {
    const listName = availableLists.find((item) => item.id === assignment.list_definition_id)?.name ?? assignment.list_name ?? null;
    return assignmentLine(assignment, t, { listName });
  }

  /** «1 von 9 · Anlässe mit Einreichung» */
  function countLine(assignment: SubmissionAssignment): string | null {
    const counts = doneTotal(summaries[assignment.id]);
    if (!counts || !counts.total) return null;
    return `${t("countOfTotal", { count: counts.done, total: counts.total })} · ${doneNoun(assignment, counts.total, t)}`;
  }

  // Gleiche Adresse wie auf dem Desktop (?assignment=<id>): geteilte Links und Zurück im Browser
  useEffect(() => {
    const fromUrl = () => {
      const id = new URLSearchParams(window.location.search).get("assignment");
      const found = id ? initialAssignments.find((assignment) => assignment.id === id) : undefined;
      if (found) void openAssignment(found, false);
      else setSelectedId(null);
    };
    fromUrl();
    window.addEventListener("popstate", fromUrl);
    return () => window.removeEventListener("popstate", fromUrl);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  function closeAssignment() {
    setSelectedId(null);
    window.history.pushState(null, "", window.location.pathname);
  }

  async function openAssignment(assignment: SubmissionAssignment, push = true) {
    if (push) window.history.pushState(null, "", `${window.location.pathname}?assignment=${encodeURIComponent(assignment.id)}`);
    setSelectedId(assignment.id);
    setElements([]);
    setElementFilter("all");
    try {
      setElements((await browserApiFetch<SubmissionElementStatusEntry[]>(`/api/submission-assignments/${assignment.id}/elements`)) ?? []);
    } catch (error) {
      showToast(error instanceof Error ? error.message : t("elementsLoadFailed"), "error");
    }
  }

  async function openElementSheet(element: SubmissionElementStatusEntry) {
    if (!selected) return;
    setOpenElement(element);
    setLog([]);
    try {
      setLog((await browserApiFetch<SubmissionUploadLogEntry[]>(`/api/submission-assignments/${selected.id}/upload-log?element_ref=${encodeURIComponent(element.element_ref)}`)) ?? []);
    } catch {
      showToast(t("logLoadFailed"), "error");
    }
  }

  async function setElementOpen(element: SubmissionElementStatusEntry, reopen: boolean) {
    if (!selected) return;
    try {
      const updated = await browserApiFetch<SubmissionElementStatusEntry>(
        `/api/submission-assignments/${selected.id}/elements/${element.element_ref}/${reopen ? "reopen" : "close"}`,
        { method: "POST" }
      );
      setElements((list) => list.map((item) => (item.element_ref === element.element_ref ? updated : item)));
      setOpenElement(updated);
      showToast(reopen ? t("elementReopenedToast") : t("elementClosedToast"), "success");
    } catch (error) {
      showToast(error instanceof Error ? error.message : reopen ? t("elementReopenFailed") : t("elementCloseFailed"), "error");
    }
  }

  async function save() {
    try {
      const body = JSON.stringify(assignmentPayload(form));
      const saved = editingId
        ? await browserApiFetch<SubmissionAssignment>(`/api/submission-assignments/${editingId}`, { method: "PATCH", body })
        : await browserApiFetch<SubmissionAssignment>("/api/submission-assignments", { method: "POST", body });
      setAssignments((list) => (editingId ? list.map((item) => (item.id === saved.id ? saved : item)) : [saved, ...list]));
      setFormOpen(false);
      browserApiFetch<AssignmentSummary>(`/api/submission-assignments/${saved.id}/summary`)
        .then((summary) => setSummaries((prev) => ({ ...prev, [saved.id]: summary })))
        .catch(() => {});
      if (editingId) {
        showToast(t("assignmentSavedToast"), "success");
      } else {
        setCreatedAssignment(saved);
      }
    } catch (error) {
      showToast(error instanceof Error ? error.message : t("assignmentSaveFailed"), "error");
    }
  }

  async function copyLink(url: string) {
    try {
      await navigator.clipboard.writeText(url);
      showToast(t("cards.linkCopied"), "success");
    } catch {
      showToast(t("cards.copyFailed"), "error");
    }
  }

  async function remove(assignment: SubmissionAssignment) {
    if (!(await confirm({ message: t("deleteAssignmentConfirm"), tone: "danger", confirmLabel: t("delete") }))) return;
    try {
      await browserApiFetch(`/api/submission-assignments/${assignment.id}`, { method: "DELETE" });
      setAssignments((list) => list.filter((item) => item.id !== assignment.id));
      closeAssignment();
      showToast(t("assignmentDeletedToast"), "success");
    } catch (error) {
      showToast(error instanceof Error ? error.message : t("assignmentDeleteFailed"), "error");
    }
  }

  const shared = (
    <>
      <SubmissionCreatedModal assignment={createdAssignment} links={links} onClose={() => setCreatedAssignment(null)} />
      <SubmissionAssignmentWizard
        open={wizardOpen}
        onClose={() => setWizardOpen(false)}
        onCreated={(saved) => {
          setWizardOpen(false);
          setAssignments((list) => [saved, ...list]);
          browserApiFetch<AssignmentSummary>(`/api/submission-assignments/${saved.id}/summary`)
            .then((summary) => setSummaries((prev) => ({ ...prev, [saved.id]: summary })))
            .catch(() => {});
          showToast(t("flow.createdToast"), "success");
          if (saved.access_mode !== "internal") setCreatedAssignment(saved);
        }}
        tenantName={tenantName}
        links={links}
        availableLists={availableLists}
        availableTags={availableTags}
        availableCycleConfigs={availableCycleConfigs}
        availableEvents={availableEvents}
        availableParticipants={availableParticipants}
        listsHidden={listsHidden}
        participantsHidden={participantsHidden}
      />
      <SubmissionAssignmentFormModal
        open={formOpen}
        editing={editingId !== null}
        tenantName={tenantName}
        form={form}
        setForm={setForm}
        links={links}
        availableLists={availableLists}
        availableTags={availableTags}
        availableCycleConfigs={availableCycleConfigs}
        availableEvents={availableEvents}
        availableReviewers={availableReviewers}
        availableParticipants={availableParticipants}
        listsHidden={listsHidden}
        participantsHidden={participantsHidden}
        todoTagConfig={todoTagConfig}
        confirmRemoveElement={(name) =>
          confirm({ message: t("wizard.manual.removeConfirm", { name }), tone: "danger", confirmLabel: t("wizard.manual.removeConfirmLabel") })
        }
        confirmInternal={(options) => confirm({ ...options, tone: "default" })}
        onSubmit={save}
        onClose={() => setFormOpen(false)}
        initialSection={editSection}
        onManageLinks={() => {
          setFormOpen(false);
          setLinksOpen(true);
        }}
      />
      <Modal open={linksOpen} onClose={() => setLinksOpen(false)} title={t("submissionLinksTitle")} description={t("submissionLinksDescription")}>
        <SubmissionLinkManager
          links={links}
          onLinksChange={setLinks}
          onLinkRemoved={(linkId) => {
            setAssignments((list) => list.map((item) => ({ ...item, link_ids: item.link_ids.filter((id) => id !== linkId) })));
            setForm((current) => ({ ...current, link_ids: current.link_ids.filter((id) => id !== linkId) }));
          }}
        />
      </Modal>
    </>
  );

  if (selected) {
    const stateLabel = {
      submitted: t("statusSubmitted"),
      quarantine: t("statusInQuarantine"),
      closed: t("statusClosed"),
      open: t("statusOpen"),
      missed: t("statusNotSubmitted"),
      pending: t("statusPending"),
    };
    const todayIso = swissTodayIso();
    const keepOpen = Boolean(selected.keep_open_after_end);
    const filterCounts = elementFilterCounts(elements, todayIso, keepOpen);
    const visible = elementFilter === "all" ? elements : elements.filter((element) => elementFilterKind(element, todayIso, keepOpen) === elementFilter);
    const summary = summaries[selected.id];
    const selectedUrl = selected.access_mode === "internal" ? null : assignmentPublicUrl(selected, links);
    const selectedHint = assignmentBoxHint(selected, summary, links, canManage);
    const selectedTarget = selectedHint ? boxHintTarget(selectedHint) : null;
    const selectedAction = selectedHint ? boxHintTexts.actionLabel(selectedHint) : null;
    return (
      <div className="mobile-page mobile-page-list">
        <MobileSubHeader
          title={selected.title}
          subtitle={countLine(selected) ? `${sourceMeta(selected)} · ${countLine(selected)}` : sourceMeta(selected)}
          backLabel={t("pageTitle")}
          onBack={closeAssignment}
          actions={
            canManage ? (
              <button type="button" className="mobile-icon-button" aria-label={t("colActions")} onClick={() => setActionsOpen(true)}>
                <MobileIcon name="more" />
              </button>
            ) : undefined
          }
        />
        {selected.access_mode === "internal" ? (
          <div className="mobile-section">
            <StatusBanner tone="info" message={t("accessMode.internalDetail")} />
            {canManage && (summary?.cannot_submit ?? 0) > 0 ? (
              <StatusBanner tone="warning" message={cannotSubmitText(t, summary?.cannot_submit ?? 0, summary?.cannot_submit_names ?? [])} />
            ) : null}
          </div>
        ) : null}
        {selectedHint ? (
          <div className="mobile-section mobile-box-hint" data-testid="submission-box-hint" data-kind={selectedHint.kind}>
            <StatusBanner
              tone={selectedHint.kind === "personalOnly" || selectedHint.kind === "upcoming" ? "info" : "warning"}
              message={
                selectedHint.kind === "personalOnly"
                  ? boxHintTexts.text(selectedHint, selected)
                  : t("boxHint.notInBoxReason", { reason: boxHintTexts.text(selectedHint, selected) })
              }
            />
            {canManage && selectedTarget && selectedAction ? (
              <button
                type="button"
                className="button-secondary"
                onClick={() => {
                  if (selectedTarget.kind === "links") {
                    setLinksOpen(true);
                    return;
                  }
                  setEditingId(selected.id);
                  setForm(formFromAssignment(selected));
                  setEditSection(selectedTarget.section);
                  setFormOpen(true);
                }}
              >
                {selectedAction}
              </button>
            ) : null}
          </div>
        ) : null}
        <MobileChipRow>
          {(["all", "missing", "done", "upcoming"] as ElementFilter[]).map((value) => (
            <MobileChip key={value} active={elementFilter === value} onClick={() => setElementFilter(value)}>
              {`${t(`detail.filter.${value}`)} ${filterCounts[value]}`}
            </MobileChip>
          ))}
        </MobileChipRow>
        {visible.length > 0 ? (
          <div className="mobile-section">
            <div className="mobile-card mobile-list-card">
              {visible.map((element) => {
                const state = elementState(element);
                const person = responsibleNames(element);
                return (
                  <MobileListRow
                    key={element.element_ref}
                    onClick={() => void openElementSheet(element)}
                    leading={person ? <MobileAvatar name={person} size="sm" /> : undefined}
                    label={
                      <span className="mobile-row-stack">
                        <span className="mobile-row-title">{person ? `${element.label} · ${person}` : element.label}</span>
                        <span className="mobile-row-meta">
                          {element.files.length ? t("fileCount", { count: element.files.length }) : t("notSubmittedYet")}
                          {element.window_end ? ` · ${t("deadlineColon")} ${dateParts.dayMonth(element.window_end.slice(0, 10), locale)}` : ""}
                        </span>
                      </span>
                    }
                    trailing={<span className={`mobile-submission-pill mobile-submission-pill-${state}${state === "closed" ? (element.files.length ? " mobile-submission-pill-closed-filled" : "") : ""}`}>{stateLabel[state]}</span>}
                  />
                );
              })}
            </div>
          </div>
        ) : (
          <MobileEmpty title={t("noElementsFound")} />
        )}
        <div className="mobile-section">
          <button
            type="button"
            className="button-secondary mobile-button-block"
            onClick={() => void download(`/api/submission-assignments/${selected.id}/download-zip`, `${selected.title}.zip`).catch(() => showToast(t("downloadFailed"), "error"))}
          >
            {t("downloadAllZipTitle")}
          </button>
        </div>

        {actionsOpen ? (
          <MobileActionSheet
            title={selected.title}
            onClose={() => setActionsOpen(false)}
            actions={[
              {
                label: t("editAction"),
                onClick: () => {
                  setEditingId(selected.id);
                  setForm(formFromAssignment(selected));
                  setEditSection(null);
                  setFormOpen(true);
                },
              },
              ...(selectedUrl ? [
                { label: t("cards.copyLink"), onClick: () => void copyLink(selectedUrl) },
                { label: t("share.showQr"), onClick: () => setShareOpen(true) },
              ] : []),
              { label: t("manageLinksAction"), onClick: () => setLinksOpen(true) },
              { label: t("delete"), onClick: () => void remove(selected), danger: true },
            ]}
          />
        ) : null}
        {openElement ? (
          <Modal
            open
            size="sheet"
            title={responsibleNames(openElement) ?? openElement.label}
            description={[openElement.label, openElement.window_end ? `${t("deadlineColon")} ${dateParts.dayMonth(openElement.window_end.slice(0, 10), locale)}` : null].filter(Boolean).join(" · ")}
            onClose={() => setOpenElement(null)}
            className="mobile-sheet mobile-sheet-tall"
            footer={
              canReview ? (
                <div className="modal-actions mobile-sheet-footer">
                  <button type="button" className="button-secondary" onClick={() => void setElementOpen(openElement, openElement.status === "closed")}>
                    {openElement.status === "closed" ? t("reopenAction") : t("closeElementAction")}
                  </button>
                </div>
              ) : undefined
            }
          >
            <div className="mobile-field-block">
              <div className="mobile-eyebrow">{t("filesLabel")}</div>
              <div className="mobile-card mobile-group-card">
                {openElement.files.length === 0 ? <MobileListRow label={t("noFilesPresent")} /> : null}
                {openElement.files.map((file) => (
                  <MobileListRow
                    key={file.id}
                    leading={<FileTypeTile name={file.original_name} />}
                    label={
                      <span className="mobile-row-stack">
                        <span className="mobile-row-title">{file.original_name}</span>
                        <span className="mobile-row-meta">
                          {[formatFileSize(file.file_size_bytes) || null, file.scan_status === "clean" ? t("scanClean") : file.scan_status === "infected" ? t("scanInfected") : file.scan_status === "error" ? t("scanError") : t("scanPending")]
                            .filter(Boolean)
                            .join(" · ")}
                        </span>
                      </span>
                    }
                    trailing={
                      file.scan_status === "clean" ? (
                        <button type="button" className="mobile-icon-button" aria-label={t("downloadFileTitle")} onClick={() => void download(`${file.content_url}?download=true`, file.original_name).catch(() => showToast(t("downloadFailed"), "error"))}>
                          <MobileIcon name="chevronDown" />
                        </button>
                      ) : undefined
                    }
                  />
                ))}
              </div>
            </div>
            <div className="mobile-field-block">
              <div className="mobile-eyebrow">{t("logLabel")}</div>
              {selected ? <SubmissionDisplayDateNotices assignmentId={selected.id} elementRef={openElement.element_ref} /> : null}
              <div className="mobile-card mobile-group-card">
                {log.length === 0 ? <MobileListRow label={t("noEntriesPresent")} /> : null}
                {log.map((entry) => (
                  <MobileListRow
                    key={entry.id}
                    label={
                      <span className="mobile-row-stack">
                        <span className="mobile-row-title">{logLabels[entry.status] ?? entry.status}</span>
                        <span className="mobile-row-meta">{new Date(entry.created_at).toLocaleString(locale)}{entry.error_message ? ` · ${entry.error_message}` : ""}</span>
                      </span>
                    }
                  />
                ))}
              </div>
            </div>
          </Modal>
        ) : null}
        <SubmissionShareModal
          open={shareOpen}
          title={selected.title}
          url={selectedUrl}
          linkName={assignmentPreferredLink(selected, links)?.name ?? null}
          onClose={() => setShareOpen(false)}
        />
        {shared}
      </div>
    );
  }

  const completedCount = assignments.filter((assignment) => assignment.completed_at).length;
  const matchesSearch = (assignment: SubmissionAssignment) => !search.trim() || assignment.title.toLowerCase().includes(search.trim().toLowerCase());
  // «Zeitfenster abgelaufen» zählt nicht als offen: eigene Gruppe unten im Reiter «Offen»
  const openSplit = splitOpenAssignments(assignments, summaries);
  const visible = (completion === "completed" ? assignments.filter((assignment) => assignment.completed_at) : openSplit.active).filter(matchesSearch);
  const expiredVisible = completion === "open" ? openSplit.expired.filter(matchesSearch) : [];
  const renderRow = (assignment: SubmissionAssignment) => {
    const summary = summaries[assignment.id];
    const hint = assignmentBoxHint(assignment, summary, links, canManage);
    const isInternal = assignment.access_mode === "internal";
    // Verantwortliche ohne Login nur für die Verwaltung (1.14)
    const cannot = canManage && isInternal ? summary?.cannot_submit ?? 0 : 0;
    const counts = doneTotal(summary);
    const completed = Boolean(assignment.completed_at);
    const closesIn = nextClosesInDays(summary, swissTodayIso(), completed);
    const missing = missingCount(summary, completed);
    return (
      <MobileListRow
        key={assignment.id}
        onClick={() => void openAssignment(assignment)}
        leading={
          <span className="mobile-source-tile" aria-hidden="true">
            <MobileIcon name={SOURCE_ICON[assignment.source_type]} size={20} />
          </span>
        }
        label={
          <span className="mobile-row-stack">
            <span className="mobile-row-title">{assignment.title}</span>
            <span className="mobile-row-meta">{sourceMeta(assignment)}</span>
            {counts && counts.total ? (
              <MobileProgress value={counts.done} max={counts.total} label={countLine(assignment) ?? ""} />
            ) : null}
            {hint || isInternal || (summary && (summary.quarantine > 0 || summary.infected > 0)) ? (
              <span className="mobile-row-pills">
                {isInternal ? <span className="mobile-neutral-pill" data-testid="submission-internal-badge">{t("accessMode.internalBadge")}</span> : null}
                {cannot > 0 ? (
                  <span className="mobile-warning-pill" title={cannotSubmitText(t, cannot, summary?.cannot_submit_names ?? [])}>
                    {t("cards.cannotSubmit", { count: cannot })}
                  </span>
                ) : null}
                {hint ? (
                  <span className={hintPillClass(hint)} data-testid="submission-box-hint" data-kind={hint.kind}>
                    {boxHintTexts.text(hint, assignment)}
                  </span>
                ) : null}
                {summary && summary.quarantine > 0 ? <span className="mobile-status-pill">{t("quarantineCount", { count: summary.quarantine })}</span> : null}
                {summary && summary.infected > 0 ? <span className="mobile-overdue-pill">{t("infectedCount", { count: summary.infected })}</span> : null}
              </span>
            ) : null}
            {closesIn !== null || missing !== null ? (
              <span className="mobile-row-meta mobile-submission-soon" data-testid="submission-card-status">
                {closesIn !== null
                  ? closesIn === 0 ? t("cards.closesToday", { source: assignment.source_type }) : t("cards.closesIn", { source: assignment.source_type, count: closesIn })
                  : t("cards.missing", { count: missing ?? 0 })}
              </span>
            ) : null}
          </span>
        }
      />
    );
  };
  return (
    <div className="mobile-page mobile-page-list">
      <MobileSubHeader
        title={t("pageTitle")}
        subtitle={t("pageIntro")}
        backLabel={tMobile("tabs.more")}
        onBack={openMore}
        actions={
          canManage ? (
            <button type="button" className="mobile-icon-button" aria-label={t("submissionLinksTitle")} onClick={() => setLinksOpen(true)}>
              <MobileIcon name="document" />
            </button>
          ) : undefined
        }
      />
      <div className="mobile-section">
        <p className={clamav === "offline" ? "mobile-clamav mobile-clamav-offline" : "mobile-clamav"}>
          {clamav === "online" ? t("clamavActive") : clamav === "offline" ? t("clamavOfflineHint") : t("clamavChecking")}
          {canManage ? ` · ${t("linksCount", { count: links.length })}` : null}
        </p>
        <FilterTabs
          options={[
            { value: "open", label: t("completionTabs.open"), count: openSplit.active.length },
            { value: "completed", label: t("completionTabs.completed"), count: completedCount },
          ]}
          value={completion}
          onChange={setCompletion}
        />
        <SearchInput value={search} onChange={setSearch} placeholder={t("searchAssignmentsPlaceholder")} />
      </div>
      {visible.length > 0 || expiredVisible.length > 0 ? (
        <>
          {visible.length > 0 ? (
            <div className="mobile-section">
              <div className="mobile-card mobile-list-card">{visible.map(renderRow)}</div>
            </div>
          ) : null}
          {expiredVisible.length > 0 ? (
            <div className="mobile-section">
              <MobileGroupCard label={t("boxHint.expiredGroupCount", { count: expiredVisible.length })}>{expiredVisible.map(renderRow)}</MobileGroupCard>
              <p className="mobile-muted-sm">{t("boxHint.expiredGroupHelp")}</p>
            </div>
          ) : null}
        </>
      ) : (
        <MobileEmpty
          title={!assignments.length ? (canManage ? t("noAssignmentsSetUp") : t("readOnly.emptyTitle")) : search.trim() ? t("noMatches") : completion === "completed" ? t("completedEmpty") : t("openEmpty")}
          hint={assignments.length ? undefined : canManage ? t("noAssignmentsDescription") : t("readOnly.emptyDescription")}
        />
      )}
      {canManage ? (
        <MobileFab
          label={tMobile("submissions.fab")}
          onClick={() => setWizardOpen(true)}
        />
      ) : null}
      {shared}
    </div>
  );
}
