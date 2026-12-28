"use client";

import { useEffect, useState } from "react";
import { useTranslations } from "next-intl";
import { useTagConfig } from "@/lib/hooks/use-tag-config";

import { Badge } from "@/components/ui/badge";
import { EmptyState } from "@/components/ui/empty-state";
import { FilterTabs } from "@/components/ui/filter-tabs";
import { DocsLink } from "@/components/ui/help-popover";
import { Modal } from "@/components/ui/modal";
import { SearchInput } from "@/components/ui/search-input";
import {
  FormState,
  SectionKey,
  SubmissionAssignmentFormModal,
  formFromAssignment,
  initialForm,
  assignmentPayload,
} from "@/components/submission-assignments/submission-assignment-form";
import { SubmissionLinkManager } from "@/components/submission-assignments/submission-link-manager";
import { boxHintTarget, boxHintVariant, useBoxHintText } from "@/components/submission-assignments/submission-box-hint";
import { SubmissionAssignmentCard } from "@/components/submission-assignments/submission-assignment-card";
import { SubmissionAssignmentDetail } from "@/components/submission-assignments/submission-assignment-detail";
import { assignmentBoxHint, splitOpenAssignments } from "@/lib/submissions/box-availability";
import { assignmentLine } from "@/lib/submissions/display";
import { SubmissionAssignmentWizard } from "@/components/submission-assignments/submission-assignment-wizard";
import { SubmissionCreatedModal, assignmentPublicUrl } from "@/components/submission-assignments/submission-share-link";
import { browserApiFetch } from "@/lib/api/client";
import { useToast } from "@/contexts/toast-context";
import { useConfirm } from "@/contexts/confirm-context";
import { useDeleteWithFiles } from "@/components/ui/delete-with-files-modal";
import {
  AssignmentSummary,
  CycleConfigSummary,
  EventSummary,
  ParticipantSummary,
  StructuredListDefinition,
  SubmissionAssignment,
  SubmissionLink,
  SubmissionReviewerCandidate,
} from "@/types/api";

type Props = {
  initialAssignments: SubmissionAssignment[];
  initialLinks: SubmissionLink[];
  availableLists: StructuredListDefinition[];
  availableEvents: EventSummary[];
  availableParticipants: ParticipantSummary[];
  availableCycleConfigs: CycleConfigSummary[];
  /** Listen/Personen wegen eines fehlenden Rechts nicht geladen (Hinweis im Formular, A-11) */
  listsHidden?: boolean;
  participantsHidden?: boolean;
  tenantName?: string | null;
  /** Öffnet diese Abgabe beim Laden (``?assignment=`` aus der Dateiübersicht). */
  initialSelectedId?: string | null;
  /** Mit ``initialSelectedId``: gleich im Assistenten bearbeiten (``&edit=1``, «Anpassen» nach «Als Abgabe einsammeln») */
  initialEdit?: boolean;
  /** Wählbare Prüfer (Konten mit Login, nur mit submissions.manage geladen) */
  availableReviewers?: SubmissionReviewerCandidate[];
  /** submissions.manage: Aufträge, Links, Dateien verwalten. Ohne: nur lesen (Prüfer, Phase 4) */
  canManage?: boolean;
  /** submissions.review: Elemente schliessen und wieder öffnen */
  canReview?: boolean;
  /** Feld «Projekt» beim Bearbeiten (projects.read + Feature projects, 1.19 Brief 67) */
  showProject?: boolean;
};

/** ``?assignment=<id>`` der aktuellen Adresse (Detailseite, auch nach Zurück/Vorwärts im Browser). */
function assignmentFromLocation(): string | null {
  return new URLSearchParams(window.location.search).get("assignment");
}

/**
 * Abgaben (Design «hocX Abgaben neu», 1.15): Übersicht mit Karten in den Reitern «Laufend» und
 * «Abgeschlossen», die Detailseite je Abgabe unter ``?assignment=<id>`` auf derselben Route.
 */
export function SubmissionAssignmentManager({ initialAssignments, initialLinks, availableLists, availableEvents, availableParticipants, availableCycleConfigs, listsHidden = false, participantsHidden = false, tenantName = null, initialSelectedId = null, initialEdit = false, availableReviewers = [], canManage = true, canReview = true, showProject = false }: Props) {
  const t = useTranslations("submissionAssignments");
  // Vorschläge für die Pendenzen-Tags einer Abgabe (Migration 0202)
  const { tagConfig: todoTagConfig } = useTagConfig();
  const tHelp = useTranslations("common.help");
  const showToast = useToast();
  const confirm = useConfirm();
  const { requestDelete, modal: deleteModal } = useDeleteWithFiles();
  const [assignments, setAssignments] = useState(initialAssignments);
  const [links, setLinks] = useState(initialLinks);
  const [linksModalOpen, setLinksModalOpen] = useState(false);
  // "Abgabe-Links verwalten" im Formular: das Formular wird für die Links geschlossen (Entwurf bleibt
  // im State) und danach wieder geöffnet – kein zweites Modal im Modal.
  const [linksReturnToForm, setLinksReturnToForm] = useState(false);
  const [modalOpen, setModalOpen] = useState(false);
  // «Neue Abgabe»: Erstell-Assistent (1.14); das Formular bleibt fürs Bearbeiten
  const [wizardOpen, setWizardOpen] = useState(false);
  const [editingId, setEditingId] = useState<string | null>(null);
  const [form, setForm] = useState<FormState>(initialForm);
  // Detailseite (?assignment=…); unbekannte IDs zeigen die Übersicht
  // Beim Neuaufbau im Browser (z. B. Wechsel Smartphone/Desktop) gilt die aktuelle Adresse, nicht der
  // Stand beim Laden der Seite: pushState ändert die Server-Props nicht.
  const [selectedId, setSelectedId] = useState<string | null>(() =>
    typeof window === "undefined" ? initialSelectedId : assignmentFromLocation() ?? initialSelectedId,
  );
  const [clamavStatus, setClamavStatus] = useState<"online" | "offline" | "unknown">("unknown");
  const [summaries, setSummaries] = useState<Record<string, AssignmentSummary>>({});
  const [search, setSearch] = useState("");
  // Reiter «Laufend» / «Abgeschlossen» (completed_at, docs/SUBMISSION_OWNER_ACCESS.md Teil 2)
  const [completion, setCompletion] = useState<"open" | "completed">("open");
  const [createdAssignment, setCreatedAssignment] = useState<SubmissionAssignment | null>(null);
  const boxHintTexts = useBoxHintText();
  // Abschnitt, den das Bearbeiten-Formular aufklappt (Knopf am Hinweis «Zurzeit nicht in der Abgabebox»)
  const [editSection, setEditSection] = useState<SectionKey | null>(null);

  const availableTags = Array.from(
    new Set(availableEvents.map((e) => e.tag).filter((t): t is string => Boolean(t)))
  ).sort();

  // ClamAV-Status und Fortschritt aller Abgaben in einer Anfrage (statt einer je Abgabe)
  useEffect(() => {
    void browserApiFetch<{ status: string }>("/api/clamav/status").then(
      (d) => setClamavStatus(d.status === "online" ? "online" : "offline"),
      () => setClamavStatus("offline"),
    );
    void browserApiFetch<Record<string, AssignmentSummary>>("/api/submission-assignments/summaries")
      .then(setSummaries)
      .catch(() => {});
  }, []);

  // Zurück/Vorwärts im Browser wechselt zwischen Übersicht und Detailseite
  useEffect(() => {
    const onPopState = () => setSelectedId(assignmentFromLocation());
    window.addEventListener("popstate", onPopState);
    return () => window.removeEventListener("popstate", onPopState);
  }, []);

  // «Anpassen» nach «Als Abgabe einsammeln» (&edit=1): gleich im Formular
  useEffect(() => {
    const initial = initialSelectedId ? initialAssignments.find((assignment) => assignment.id === initialSelectedId) : undefined;
    if (initial && initialEdit && canManage) openEdit(initial);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  function openDetail(id: string | null) {
    setSelectedId(id);
    const url = id ? `${window.location.pathname}?assignment=${encodeURIComponent(id)}` : window.location.pathname;
    window.history.pushState(null, "", url);
    window.scrollTo({ top: 0 });
  }

  const completedCount = assignments.filter((a) => a.completed_at).length;
  const matchesSearch = (a: SubmissionAssignment) => !search.trim() || a.title.toLowerCase().includes(search.toLowerCase());
  // «Zeitfenster abgelaufen»: zählt nicht als laufend, steht im Reiter «Laufend» unten als eigene Gruppe
  const openSplit = splitOpenAssignments(assignments, summaries);
  const filteredAssignments = (completion === "completed" ? assignments.filter((a) => a.completed_at) : openSplit.active).filter(matchesSearch);
  const expiredAssignments = completion === "open" ? openSplit.expired.filter(matchesSearch) : [];

  function refreshSummary(id: string) {
    void browserApiFetch<AssignmentSummary>(`/api/submission-assignments/${id}/summary`)
      .then((summary) => setSummaries((prev) => ({ ...prev, [id]: summary })))
      .catch(() => {});
  }

  function handleCreated(saved: SubmissionAssignment) {
    setWizardOpen(false);
    setAssignments((current) => [saved, ...current]);
    refreshSummary(saved.id);
    showToast(t("flow.createdToast"), "success");
    // Mit Link: Link und QR-Code zum Teilen gleich zur Hand
    if (saved.access_mode !== "internal") setCreatedAssignment(saved);
  }

  async function copyAssignmentLink(url: string): Promise<boolean> {
    try {
      await navigator.clipboard.writeText(url);
      showToast(t("cards.linkCopied"), "success");
      return true;
    } catch {
      showToast(t("cards.copyFailed"), "error");
      return false;
    }
  }

  function openLinksFromForm() {
    setModalOpen(false);
    setLinksReturnToForm(true);
    setLinksModalOpen(true);
  }

  function closeLinksModal() {
    setLinksModalOpen(false);
    if (linksReturnToForm) {
      setLinksReturnToForm(false);
      setModalOpen(true);
    }
  }

  // A deleted link disappears from every Abgabe on the server (and from the edit form, if open).
  function handleLinkRemoved(linkId: string) {
    setAssignments((current) => current.map((a) => ({ ...a, link_ids: a.link_ids.filter((id) => id !== linkId) })));
    setForm((c) => ({ ...c, link_ids: c.link_ids.filter((id) => id !== linkId) }));
  }

  function openEdit(assignment: SubmissionAssignment, section: SectionKey | null = null) {
    setEditingId(assignment.id);
    setForm(formFromAssignment(assignment));
    setEditSection(section);
    setModalOpen(true);
  }

  async function submit() {
    const payload = assignmentPayload(form);

    try {
      const saved = editingId
        ? await browserApiFetch<SubmissionAssignment>(`/api/submission-assignments/${editingId}`, {
            method: "PATCH",
            body: JSON.stringify(payload),
          })
        : await browserApiFetch<SubmissionAssignment>("/api/submission-assignments", {
            method: "POST",
            body: JSON.stringify(payload),
          });
      setAssignments((current) =>
        editingId ? current.map((item) => (item.id === saved.id ? saved : item)) : [saved, ...current]
      );
      refreshSummary(saved.id);
      setModalOpen(false);
      if (editingId) {
        showToast(t("assignmentSavedToast"), "success");
      } else {
        setCreatedAssignment(saved);
      }
    } catch (error) {
      showToast(error instanceof Error ? error.message : t("assignmentSaveFailed"), "error");
    }
  }

  async function deleteAssignment(id: string) {
    try {
      // Rückfrage mit Auswahl der eingereichten Dateien (Datenschutz-Audit PRIV-003).
      const result = await requestDelete({
        title: t("deleteAssignmentTitle"),
        message: t("deleteAssignmentConfirm"),
        previewUrl: `/api/submission-assignments/${id}/deletion-preview`,
        deleteUrl: `/api/submission-assignments/${id}/delete`,
      });
      if (!result) return;
      setAssignments((current) => current.filter((item) => item.id !== id));
      setSummaries((prev) => { const n = { ...prev }; delete n[id]; return n; });
      if (selectedId === id) openDetail(null);
      showToast(t("assignmentDeletedToast"), "success");
    } catch (error) {
      showToast(error instanceof Error ? error.message : t("assignmentDeleteFailed"), "error");
    }
  }

  const selectedAssignment = selectedId ? assignments.find((a) => a.id === selectedId) ?? null : null;

  function listNameOf(assignment: SubmissionAssignment): string | null {
    // Listenname auch ohne meetings.edit (vom Server mitgeliefert, A-10)
    return availableLists.find((l) => l.id === assignment.list_definition_id)?.name ?? assignment.list_name ?? null;
  }

  function renderBoxHint(assignment: SubmissionAssignment) {
    const hint = assignmentBoxHint(assignment, summaries[assignment.id], links, canManage);
    if (!hint) return null;
    const target = boxHintTarget(hint);
    const actionLabel = boxHintTexts.actionLabel(hint);
    // Eine Zeile mit Punkt, Text und Textlink statt Badge + Text + Knopf (Design «Abgaben Karten», 1.17)
    return (
      <div className={`subm-card-hint subm-card-hint-${boxHintVariant(hint)}`} data-testid="submission-box-hint" data-kind={hint.kind}>
        <span className="subm-card-hint-dot" aria-hidden="true" />
        <span className="subm-card-hint-text">
          <strong>{boxHintTexts.badge(hint)}</strong>
          {" · "}
          {boxHintTexts.text(hint, assignment)}
        </span>
        {canManage && target && actionLabel ? (
          <button
            type="button"
            className="subm-card-hint-link"
            onClick={() => {
              if (target.kind === "links") setLinksModalOpen(true);
              else openEdit(assignment, target.section);
            }}
          >
            {actionLabel}
          </button>
        ) : null}
      </div>
    );
  }

  function renderCard(assignment: SubmissionAssignment) {
    return (
      <SubmissionAssignmentCard
        key={assignment.id}
        assignment={assignment}
        summary={summaries[assignment.id]}
        line={assignmentLine(assignment, t, { listName: listNameOf(assignment) })}
        canManage={canManage}
        publicUrl={assignment.access_mode === "internal" ? null : assignmentPublicUrl(assignment, links)}
        boxHint={renderBoxHint(assignment)}
        onOpen={() => openDetail(assignment.id)}
        onCopyLink={copyAssignmentLink}
        onEdit={() => openEdit(assignment)}
        onDelete={() => void deleteAssignment(assignment.id)}
      />
    );
  }

  const hasNoAssignments = assignments.length === 0;

  const overview = (
    <>
      <div className="page-header subm-page-header">
        <div className="subm-page-intro">
          <h1 className="page-title">{t("pageTitle")}</h1>
          <p className="muted">
            {t("pageIntro")}{" "}
            <DocsLink page="abgabebox" anchor="einrichten">{tHelp("guide")}</DocsLink>
          </p>
        </div>
        {canManage ? (
          <div className="table-toolbar-actions">
            <button type="button" className="button-secondary subm-links-button" aria-label={t("linksCount", { count: links.length })} onClick={() => setLinksModalOpen(true)}>
              {t("linksButton")}
              <span className="subm-list-tab-count">{links.length}</span>
            </button>
            {hasNoAssignments ? null : (
              <button type="button" className="button-primary subm-new-button" onClick={() => setWizardOpen(true)}>
                {t("newAssignmentPlus")}
              </button>
            )}
          </div>
        ) : null}
      </div>

      {hasNoAssignments ? (
        canManage ? (
          <EmptyState
            title={t("noAssignmentsSetUp")}
            description={t("noAssignmentsDescription")}
            actions={
              <button type="button" className="button-primary" onClick={() => setWizardOpen(true)}>
                {t("newAssignmentPlus")}
              </button>
            }
            hint={t("emptyStateHint")}
          />
        ) : (
          <EmptyState title={t("readOnly.emptyTitle")} description={t("readOnly.emptyDescription")} />
        )
      ) : (
        <>
          <div className="subm-list-toolbar">
            <FilterTabs
              ariaLabel={t("completionTabs.label")}
              value={completion}
              onChange={setCompletion}
              options={[
                { value: "open", label: t("completionTabs.open"), count: openSplit.active.length },
                { value: "completed", label: t("completionTabs.completed"), count: completedCount },
              ]}
            />
            {completion === "open" && openSplit.expired.length > 0 ? (
              <a className="subm-list-expired-count" href="#subm-expired-group-title">
                <Badge variant="warning" dot>{t("boxHint.expiredCount", { count: openSplit.expired.length })}</Badge>
              </a>
            ) : null}
            <div className="subm-list-search">
              <SearchInput value={search} onChange={setSearch} placeholder={t("searchAssignmentsPlaceholder")} />
            </div>
          </div>

          {filteredAssignments.length === 0 && expiredAssignments.length === 0 && (search.trim() || completion === "completed" || !canManage) ? (
            <div className="subm-list-empty">
              {search.trim() ? t("noMatches") : completion === "completed" ? t("completedEmpty") : t("openEmpty")}
            </div>
          ) : (
            <>
              <div className="subm-list">
                {filteredAssignments.map(renderCard)}
                {/* Kachel «Neue Abgabe» am Ende der laufenden Abgaben (Design «Abgaben neu») */}
                {canManage && completion === "open" && !search.trim() ? (
                  <button type="button" className="subm-new-tile" onClick={() => setWizardOpen(true)}>
                    <span className="subm-new-tile-icon" aria-hidden="true">+</span>
                    <strong>{t("display.newTileTitle")}</strong>
                    <span className="muted">{t("display.newTileText")}</span>
                  </button>
                ) : null}
              </div>
              {expiredAssignments.length > 0 ? (
                <section className="subm-list-group" aria-labelledby="subm-expired-group-title">
                  <div className="subm-list-group-head">
                    <h2 id="subm-expired-group-title" className="subm-list-group-title">
                      {t("boxHint.expiredGroup")}
                      <span className="subm-list-tab-count">{expiredAssignments.length}</span>
                    </h2>
                    <p className="muted subm-list-group-help">{t("boxHint.expiredGroupHelp")}</p>
                  </div>
                  <div className="subm-list">{expiredAssignments.map(renderCard)}</div>
                </section>
              ) : null}
            </>
          )}
        </>
      )}

      <p className={clamavStatus === "offline" ? "subm-list-foot subm-list-foot-offline" : "subm-list-foot"} title={clamavStatus === "offline" ? t("clamavOfflineHint") : undefined}>
        <span className={`subm-clamav-dot subm-clamav-dot-${clamavStatus}`} aria-hidden="true" />
        {clamavStatus === "offline" ? t("clamavOfflineHint") : t("display.footNote")}
      </p>
    </>
  );

  return (
    <div className="grid subm-root">
      {deleteModal}
      {selectedAssignment ? (
        <SubmissionAssignmentDetail
          assignment={selectedAssignment}
          summary={summaries[selectedAssignment.id]}
          links={links}
          availableParticipants={availableParticipants}
          availableLists={availableLists}
          canManage={canManage}
          canReview={canReview}
          onBack={() => openDetail(null)}
          onEdit={(section) => openEdit(selectedAssignment, section ?? null)}
          onDelete={() => void deleteAssignment(selectedAssignment.id)}
          onManageLinks={() => setLinksModalOpen(true)}
          onSummaryChange={(summary) => setSummaries((prev) => ({ ...prev, [selectedAssignment.id]: summary }))}
          onCompletedChange={(completedAt) =>
            setAssignments((current) => current.map((item) => (item.id === selectedAssignment.id ? { ...item, completed_at: completedAt } : item)))
          }
        />
      ) : (
        overview
      )}

      {/* Links: Zugang zur öffentlichen Abgabebox */}
      <Modal
        open={linksModalOpen}
        onClose={closeLinksModal}
        title={t("submissionLinksTitle")}
        description={t("submissionLinksDescription")}
      >
        <SubmissionLinkManager links={links} onLinksChange={setLinks} onLinkRemoved={handleLinkRemoved} />
      </Modal>

      {/* Bearbeiten */}
      <SubmissionAssignmentFormModal
        open={modalOpen}
        editing={editingId !== null}
        projectItemId={showProject ? editingId : null}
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
        onSubmit={submit}
        onClose={() => setModalOpen(false)}
        initialSection={editSection}
        onManageLinks={openLinksFromForm}
      />

      <SubmissionAssignmentWizard
        open={wizardOpen}
        onClose={() => setWizardOpen(false)}
        onCreated={handleCreated}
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

      <SubmissionCreatedModal assignment={createdAssignment} links={links} onClose={() => setCreatedAssignment(null)} />
    </div>
  );
}
