"use client";

import { ChangeEvent, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useTranslations } from "next-intl";

import { useAllPages } from "@/components/mobile/mobile-data";
import { MobileIcon } from "@/components/mobile/mobile-icons";
import { useMobileSession, useOpenMore } from "@/components/mobile/mobile-shell";
import {
  MobileEmpty,
  MobileFab,
  MobileListRow,
  MobileSelectionBar,
  MobileSubHeader,
  MobileSwitch,
} from "@/components/mobile/mobile-ui";
import { FileTypeTile } from "@/components/mobile/areas/mobile-files";
import {
  activeFilterCount,
  DEFAULT_FILTERS,
  MobileAsOfSheet,
  MobileCardFieldsSheet,
  MobileFilterSheet,
  MobileGroupSheet,
  MobileListToolbar,
  MobileMemberCards,
  MobileMemberSkeleton,
  rowMatches,
  useMobileParticipantTable,
  type MobileListFilters,
} from "@/components/mobile/areas/mobile-participants-list";
import { ParticipantExportDialog } from "@/components/participants/participant-export-dialog";
import { HitobitoEmailSuggestion } from "@/components/participants/hitobito-email-suggestion";
import { HitobitoManagedNotice, hitobitoManaged, isHitobitoManaged, type HitobitoManagedField } from "@/components/participants/hitobito-managed-notice";
import { DateInput } from "@/components/ui/date-input";
import { LockedField } from "@/components/ui/locked-field";
import { Modal } from "@/components/ui/modal";
import { SearchInput } from "@/components/ui/search-input";
import { formatDate } from "@/lib/utils/format";
import { useOpenRequest } from "@/lib/search/handoff";
import { useConfirm } from "@/contexts/confirm-context";
import { useToast } from "@/contexts/toast-context";
import { browserApiFetch } from "@/lib/api/client";
import { apiErrorMessage } from "@/lib/api/error-message";
import type { ParticipantSummary, TemplateSummary } from "@/types/api";
import { can } from "@/lib/permissions";
import { parseParticipantCsv } from "@/lib/utils/participant-csv";
import { passwordLength } from "@/lib/utils/password-length";
import { hitobitoSourceName } from "@/lib/integrations/hitobito-source";

type ImportResult = { imported: ParticipantSummary[]; duplicates: string[]; errors: string[] };
type Sheet = "filter" | "group" | "fields" | "asOf" | "export" | null;

export function MobileParticipants({ initialParticipants, templates, tenantId }: { initialParticipants: ParticipantSummary[]; templates: TemplateSummary[]; tenantId: string | null }) {
  const t = useTranslations("participants");
  const tSecurity = useTranslations("security");
  const tMobile = useTranslations("mobile");
  const tList = useTranslations("participants.mobileList");
  const session = useMobileSession();
  const canExport = can(session, "participants.export");
  const openMore = useOpenMore();
  const confirm = useConfirm();
  const showToast = useToast();
  const [participants, setParticipants] = useAllPages<ParticipantSummary>("/api/participants?include_former=true", initialParticipants);
  const [search, setSearch] = useState("");
  const [filters, setFilters] = useState<MobileListFilters>(DEFAULT_FILTERS);
  const [sheet, setSheet] = useState<Sheet>(null);
  const table = useMobileParticipantTable(filters.status);
  const [selecting, setSelecting] = useState(false);
  const [selected, setSelected] = useState<string[]>([]);
  const [editing, setEditing] = useState<ParticipantSummary | "new" | null>(null);
  const [importing, setImporting] = useState(false);
  // Treffer aus der globalen Suche (?open=<id>)
  useOpenRequest(participants, (participant) => setEditing(participant));

  // Karten aus der Tabelle des Servers (Stichtag, Status, Gruppen wie am Desktop); Suche, Listen-,
  // Login- und Beitragsfilter hier, damit «{n} anzeigen» im Filter-Blatt sofort stimmt.
  const summaries = useMemo(() => new Map(participants.map((participant) => [participant.id, participant])), [participants]);
  const rowsFor = useCallback((draft: MobileListFilters) => {
    const needle = search.trim().toLowerCase();
    return (table.data?.rows ?? [])
      .filter((row) => rowMatches(row, draft, summaries.get(row.participant_id)))
      .filter((row) => !needle || `${row.display_name} ${typeof row.cells.nickname === "string" ? row.cells.nickname : ""} ${summaries.get(row.participant_id)?.email ?? ""}`.toLowerCase().includes(needle));
  }, [table.data, search, summaries]);
  const visible = useMemo(() => rowsFor(filters), [rowsFor, filters]);
  const filterCount = activeFilterCount(filters);
  const openPerson = (id: string) => { const person = summaries.get(id); if (person) setEditing(person); };

  function toggle(id: string) {
    setSelected((current) => (current.includes(id) ? current.filter((item) => item !== id) : [...current, id]));
  }

  async function bulkDelete() {
    if (!selected.length || !(await confirm({
      title: t("deleteDialog.bulkTitle", { count: selected.length }),
      message: t("deleteDialog.bulkMessage"),
      tone: "danger",
      confirmLabel: t("deleteDialog.confirm"),
    }))) return;
    try {
      await browserApiFetch("/api/participants", { method: "DELETE", body: JSON.stringify({ participant_ids: selected }) });
      setParticipants((list) => list.filter((participant) => !selected.includes(participant.id)));
      setSelected([]);
      setSelecting(false);
      showToast(t("toasts.bulkDeleted"), "success");
    } catch (error) {
      showToast(apiErrorMessage(error, tSecurity, "apiErrors", t("toasts.bulkDeleteFailed")), "error");
    }
  }

  return (
    <div className="mobile-page mobile-page-list">
      <MobileSubHeader
        title={selecting ? tMobile("participants.selected", { count: selected.length }) : t("pageTitle")}
        subtitle={selecting ? undefined : t("pageDescriptionEmpty")}
        backLabel={selecting ? tMobile("editor.done") : tMobile("tabs.more")}
        onBack={
          selecting
            ? () => {
                setSelecting(false);
                setSelected([]);
              }
            : openMore
        }
        actions={
          selecting ? undefined : (
            <>
              <button type="button" className="mobile-icon-button" aria-label={tMobile("participants.select")} onClick={() => setSelecting(true)}>
                <MobileIcon name="check" />
              </button>
              <button type="button" className="mobile-icon-button" aria-label={t("csvImport")} onClick={() => setImporting(true)}>
                <MobileIcon name="document" />
              </button>
            </>
          )
        }
      />
      <div className="mobile-section">
        <SearchInput value={search} onChange={setSearch} placeholder={t("searchPlaceholder")} />
      </div>
      <MobileListToolbar
        filterCount={filterCount}
        onFilter={() => setSheet("filter")}
        onGroup={() => setSheet("group")}
        asOf={table.asOf}
        onAsOf={() => setSheet("asOf")}
      />
      {canExport ? (
        <div className="mobile-section mobile-member-export">
          <button type="button" className="mobile-text-button" onClick={() => setSheet("export")}>{t("export.button")}</button>
        </div>
      ) : null}
      {table.loading && !table.data ? (
        <div className="mobile-section"><MobileMemberSkeleton /></div>
      ) : table.failed && !table.data ? (
        <div className="mobile-section mobile-member-empty" role="alert">
          <strong>{t("table.loadFailed")}</strong>
          <button type="button" className="button-secondary" onClick={() => void table.reload()}>{tList("retry")}</button>
        </div>
      ) : visible.length > 0 ? (
        <div className="mobile-section">
          <MobileMemberCards
            table={table}
            rows={visible}
            summaries={summaries}
            selecting={selecting}
            selected={selected}
            onOpen={openPerson}
            onToggle={toggle}
            onLongPress={(id) => { setSelecting(true); setSelected((current) => (current.includes(id) ? current : [...current, id])); }}
          />
        </div>
      ) : filterCount > 0 || search.trim() ? (
        <div className="mobile-section mobile-member-empty">
          <strong>{tList("emptyTitle")}</strong>
          <p className="muted">{filterCount > 0 ? tList("emptyText", { count: filterCount }) : t("emptyFiltered")}</p>
          {filterCount > 0 ? <button type="button" className="button-secondary" onClick={() => setFilters(DEFAULT_FILTERS)}>{tList("resetFilters")}</button> : null}
        </div>
      ) : (
        <MobileEmpty title={participants.length ? t("emptyFiltered") : t("emptyState.title")} hint={participants.length ? undefined : t("emptyState.description")} />
      )}

      <MobileFilterSheet
        open={sheet === "filter"}
        onClose={() => setSheet(null)}
        filters={filters}
        onApply={(next) => { setFilters(next); setSelected([]); }}
        table={table}
        countFor={(draft) => rowsFor(draft).length}
      />
      <MobileGroupSheet open={sheet === "group"} onClose={() => setSheet(null)} table={table} onChooseFields={() => setSheet("fields")} />
      <MobileCardFieldsSheet open={sheet === "fields"} onClose={() => setSheet(null)} table={table} />
      <MobileAsOfSheet open={sheet === "asOf"} onClose={() => setSheet(null)} table={table} />
      {canExport ? (
        <ParticipantExportDialog
          open={sheet === "export"}
          onClose={() => setSheet(null)}
          available={table.available}
          preselected={table.cardFields}
          filters={Object.entries(filters.lists).filter(([, value]) => value).map(([column, value]) => ({ column, op: "has" as const, value }))}
          groupBy={table.groupBy || null}
          status={filters.status}
          at={table.asOf}
          total={visible.length}
        />
      ) : null}

      {selecting ? (
        <MobileSelectionBar label={tMobile("participants.selectedCount", { count: selected.length })}>
          <button type="button" disabled={!selected.length} onClick={() => void bulkDelete()}>
            {t("delete")}
          </button>
        </MobileSelectionBar>
      ) : (
        <MobileFab label={tMobile("participants.fab")} onClick={() => setEditing("new")} />
      )}

      {editing ? (
        <ParticipantSheet
          participant={editing === "new" ? null : editing}
          templates={templates}
          tenantId={tenantId}
          onClose={() => setEditing(null)}
          onSaved={(saved, created) => {
            setParticipants((list) => (created ? [saved, ...list] : list.map((item) => (item.id === saved.id ? saved : item))));
            setEditing(null);
          }}
          onDeleted={(id) => {
            setParticipants((list) => list.filter((item) => item.id !== id));
            setEditing(null);
          }}
        />
      ) : null}
      {importing ? (
        <ImportSheet
          onClose={() => setImporting(false)}
          onImported={(result) => setParticipants((list) => [...result.imported, ...list])}
        />
      ) : null}
    </div>
  );
}

function ParticipantSheet({
  participant,
  templates,
  tenantId,
  onClose,
  onSaved,
  onDeleted,
}: {
  participant: ParticipantSummary | null;
  templates: TemplateSummary[];
  tenantId: string | null;
  onClose: () => void;
  onSaved: (participant: ParticipantSummary, created: boolean) => void;
  onDeleted: (id: string) => void;
}) {
  const t = useTranslations("participants");
  const tManaged = useTranslations("common.hitobitoManaged");
  const tUsers = useTranslations("users");
  const tSecurity = useTranslations("security");
  const session = useMobileSession();
  const canAdmin = can(session, "access.manage");
  // Login-Adresse, Aktiv und Austritt eines Kontos mit Login ändert nur access.manage (Backend 403):
  // ohne Recht schreibgeschützt mit Hinweis, und unveränderte Werte nicht mitschicken (A-8)
  const loginFieldsLocked = Boolean(participant?.login_enabled) && !canAdmin;
  const canReadTemplates = can(session, "meetings.read");
  // Verknüpfung mit hitobito aufheben: Rechte wie die Verbindungsverwaltung
  const canUnlink = can(session, "integrations.manage") && can(session, "participants.manage");
  const tMobile = useTranslations("mobile");
  const confirm = useConfirm();
  const showToast = useToast();
  const [form, setForm] = useState({
    first_name: participant?.first_name ?? "",
    last_name: participant?.last_name ?? "",
    display_name: participant?.display_name ?? "",
    email: participant?.email ?? "",
    is_active: participant?.is_active ?? true,
    joined_at: participant?.joined_at ?? "",
    left_at: participant?.left_at ?? "",
    login_enabled: Boolean(participant?.login_enabled),
    password: "",
  });
  const [templateIds, setTemplateIds] = useState<string[] | null>(participant ? null : []);
  const [saving, setSaving] = useState(false);
  const update = (patch: Partial<typeof form>) => setForm((current) => ({ ...current, ...patch }));
  const displayName = form.display_name.trim() || [form.first_name, form.last_name].filter(Boolean).join(" ").trim();

  useEffect(() => {
    // Ohne meetings.read gibt es keine Vorlagen (403): nicht laden, nichts speichern (A-11) -
    // vorher Fehler-Toast und beim Speichern ein PUT mit leerer Liste
    if (!participant || !canReadTemplates) return;
    let cancelled = false;
    browserApiFetch<TemplateSummary[]>(`/api/participants/${participant.id}/templates`)
      .then((list) => {
        if (!cancelled) setTemplateIds((list ?? []).map((template) => template.id));
      })
      .catch(() => {
        if (cancelled) return;
        setTemplateIds([]);
        showToast(t("toasts.templatesLoadFailed"), "error");
      });
    return () => {
      cancelled = true;
    };
  }, [participant, canReadTemplates, showToast, t]);

  // Datenhoheit hitobito (1.12): übernommene Felder nur lesend
  const managed = hitobitoManaged(participant);
  // Gesperrte Felder (1.13.1) als LockedField: nicht antippbar/fokussierbar, Sperrgrund als Beschreibung
  const lockedBy = (field: HitobitoManagedField) => isHitobitoManaged(participant, field);
  const MANAGED_REASON = "mobile-hitobito-managed";
  const LOGIN_EMAIL_REASON = "mobile-email-no-permission";
  const LOGIN_STATUS_REASON = "mobile-login-no-permission";
  const [unlinking, setUnlinking] = useState(false);

  async function unlink() {
    if (!participant) return;
    const source = hitobitoSourceName(tManaged, participant.external_source, participant.external_source_name);
    if (!(await confirm({
      title: tManaged("unlinkTitle", { source }),
      message: tManaged("unlinkMessage", { source, name: participant.display_name }),
      confirmLabel: tManaged("unlinkConfirm"),
    }))) return;
    setUnlinking(true);
    try {
      await browserApiFetch(`/api/integrations/hitobito/people/${participant.id}/unlink`, { method: "POST" });
      const fresh = await browserApiFetch<ParticipantSummary>(`/api/participants/${participant.id}`);
      showToast(tManaged("unlinkedToast", { source }), "success");
      onSaved(fresh, false);
    } catch (error) {
      showToast(apiErrorMessage(error, tSecurity, "apiErrors", t("toasts.saveFailed")), "error");
    } finally {
      setUnlinking(false);
    }
  }

  // Vorschlag für die Login-Adresse aus der Mitgliederdatenbank (1.12), wie auf der Personenseite
  async function emailSuggestion(action: "accept" | "ignore") {
    if (!participant) return;
    const address = participant.external_email_suggestion ?? "";
    setUnlinking(true);
    try {
      await browserApiFetch(`/api/participants/${participant.id}/hitobito-email/${action}`, { method: "POST" });
      const fresh = await browserApiFetch<ParticipantSummary>(`/api/participants/${participant.id}`);
      showToast(action === "accept" ? tManaged("suggestion.acceptedToast", { email: address }) : tManaged("suggestion.ignoredToast"), "success");
      onSaved(fresh, false);
    } catch (error) {
      showToast(apiErrorMessage(error, tSecurity, "apiErrors", tManaged("suggestion.failed")), "error");
    } finally {
      setUnlinking(false);
    }
  }

  const canSave = Boolean(displayName) && (!form.login_enabled || (Boolean(form.email.trim()) && (Boolean(participant?.login_enabled) || passwordLength(form.password) >= 12))) && (form.password.length === 0 || passwordLength(form.password) >= 12);

  async function save() {
    if (!displayName || saving) return;
    if (form.joined_at && form.left_at && form.left_at < form.joined_at) {
      showToast(t("toasts.leftBeforeJoined"), "error");
      return;
    }
    setSaving(true);
    const payload = {
      first_name: form.first_name || null,
      last_name: form.last_name || null,
      display_name: displayName,
      ...(loginFieldsLocked ? {} : { email: form.email || null, is_active: form.is_active, left_at: form.left_at || null }),
      joined_at: form.joined_at || null,
      ...(participant && canAdmin ? {
        login_enabled: form.login_enabled,
        ...(form.password ? { password: form.password } : {}),
      } : {}),
    };
    try {
      const saved = participant
        ? await browserApiFetch<ParticipantSummary>(`/api/participants/${participant.id}`, { method: "PATCH", body: JSON.stringify(payload) })
        : await browserApiFetch<ParticipantSummary>("/api/participants", { method: "POST", body: JSON.stringify({ tenant_id: tenantId, ...payload }) });
      if (templateIds) {
        await browserApiFetch(`/api/participants/${saved.id}/templates`, { method: "PUT", body: JSON.stringify({ template_ids: templateIds }) });
      }
      showToast(participant ? t("toasts.updated", { name: saved.display_name }) : t("toasts.created", { name: saved.display_name }), "success");
      onSaved(saved, !participant);
    } catch (error) {
      showToast(apiErrorMessage(error, tSecurity, "apiErrors", t("toasts.saveFailed")), "error");
    } finally {
      setSaving(false);
    }
  }

  async function remove() {
    if (!participant || !(await confirm({
      title: t("deleteDialog.title", { name: participant.display_name }),
      message: participant.login_enabled ? t("deleteDialog.messageWithLogin") : t("deleteDialog.message"),
      tone: "danger",
      confirmLabel: t("deleteDialog.confirm"),
    }))) return;
    try {
      await browserApiFetch(`/api/participants/${participant.id}`, { method: "DELETE" });
      showToast(t("toasts.deletedSingle", { name: participant.display_name }), "success");
      onDeleted(participant.id);
    } catch (error) {
      showToast(apiErrorMessage(error, tSecurity, "apiErrors", t("toasts.deleteFailed")), "error");
    }
  }

  return (
    <Modal
      open
      size="sheet"
      title={participant ? t("editModal.editTitle") : t("editModal.createTitle")}
      onClose={onClose}
      className="mobile-sheet"
      footer={
        <div className="modal-actions mobile-sheet-footer">
          {participant ? (
            <button type="button" className="button-danger" onClick={() => void remove()}>
              {t("delete")}
            </button>
          ) : (
            <button type="button" className="button-ghost" onClick={onClose}>
              {tMobile("common.cancel")}
            </button>
          )}
          <button type="button" className="button-primary" data-modal-save disabled={!canSave || saving} onClick={() => void save()}>
            {participant ? t("editModal.save") : t("editModal.create")}
          </button>
        </div>
      }
    >
      <div className="grid mobile-sheet-body">
        {participant && managed ? (
          <HitobitoManagedNotice person={participant} id="mobile-hitobito-managed" busy={unlinking}
            onUnlink={canUnlink ? () => void unlink() : undefined} />
        ) : null}
        {participant && canAdmin && participant.login_enabled && !participant.pending_email ? (
          <HitobitoEmailSuggestion person={participant} source={hitobitoSourceName(tManaged, participant.external_source, participant.external_source_name)} busy={unlinking} compact={true}
            onAccept={() => void emailSuggestion("accept")} onIgnore={() => void emailSuggestion("ignore")} />
        ) : null}
        <div className="two-col">
          {lockedBy("first_name") ? (
            <LockedField label={t("editModal.firstName")} value={form.first_name} reasonId={MANAGED_REASON} />
          ) : (
            <label className="field-stack">
              <span className="field-label">{t("editModal.firstName")}</span>
              <input value={form.first_name} onChange={(event) => update({ first_name: event.target.value })} />
            </label>
          )}
          {lockedBy("last_name") ? (
            <LockedField label={t("editModal.lastName")} value={form.last_name} reasonId={MANAGED_REASON} />
          ) : (
            <label className="field-stack">
              <span className="field-label">{t("editModal.lastName")}</span>
              <input value={form.last_name} onChange={(event) => update({ last_name: event.target.value })} />
            </label>
          )}
        </div>
        {lockedBy("display_name") ? (
          <LockedField label={t("editModal.displayName")} value={form.display_name || displayName} reasonId={MANAGED_REASON} />
        ) : (
          <label className="field-stack">
            <span className="field-label">{t("editModal.displayName")}</span>
            <input value={form.display_name} placeholder={displayName} onChange={(event) => update({ display_name: event.target.value })} />
          </label>
        )}
        {participant && canAdmin ? (
          <>
            <label className="checkbox-line">
              <input type="checkbox" checked={form.login_enabled} onChange={(event) => update({ login_enabled: event.target.checked })} />
              {tUsers("enableLogin")}
            </label>
            {form.login_enabled ? (
              <label className="field-stack">
                <span className="field-label">{tUsers("newPassword")}</span>
                <input type="password" autoComplete="new-password" value={form.password} onChange={(event) => update({ password: event.target.value })} />
                <span className="field-help">{tUsers("passwordHelpEdit")}</span>
              </label>
            ) : null}
          </>
        ) : null}
        {lockedBy("email") || loginFieldsLocked ? (
          <div className="field-stack">
            <LockedField label={t("editModal.email")} value={form.email} reasonId={lockedBy("email") ? MANAGED_REASON : LOGIN_EMAIL_REASON} />
            {loginFieldsLocked && !lockedBy("email") ? <span className="field-help" id={LOGIN_EMAIL_REASON}>{t("person.emailLoginNoPermission")}</span> : null}
          </div>
        ) : (
          <label className="field-stack">
            <span className="field-label">{t("editModal.email")}</span>
            <input type="email" inputMode="email" value={form.email} onChange={(event) => update({ email: event.target.value })} />
          </label>
        )}
        {lockedBy("joined_at") ? (
          <LockedField label={t("editModal.joinedAt")} value={formatDate(form.joined_at)} reasonId={MANAGED_REASON} />
        ) : (
          <label className="field-stack">
            <span className="field-label">{t("editModal.joinedAt")}</span>
            <DateInput value={form.joined_at} onChange={(value) => update({ joined_at: value })} />
            <span className="field-help">{t("editModal.joinedAtHint")}</span>
          </label>
        )}
        {lockedBy("left_at") || loginFieldsLocked ? (
          <LockedField label={t("editModal.leftAt")} value={formatDate(form.left_at)} reasonId={lockedBy("left_at") ? MANAGED_REASON : LOGIN_STATUS_REASON} />
        ) : (
          <label className="field-stack">
            <span className="field-label">{t("editModal.leftAt")}</span>
            <DateInput value={form.left_at} min={form.joined_at || undefined} onChange={(value) => update({ left_at: value })} />
            <span className="field-help">{t("editModal.leftAtHint")}</span>
          </label>
        )}
        <div className="mobile-card mobile-group-card">
          <button type="button" className="mobile-list-row" aria-pressed={form.is_active} disabled={loginFieldsLocked} onClick={() => update({ is_active: !form.is_active })}>
            <span className="mobile-list-row-label">{t("editModal.active")}</span>
            <MobileSwitch checked={form.is_active} />
          </button>
        </div>
        {loginFieldsLocked ? <span className="field-help" id={LOGIN_STATUS_REASON}>{t("person.loginStatusNoPermission")}</span> : null}
        {templates.length > 0 ? (
          <div className="field-stack">
            <span className="field-label">{t("editModal.templates")}</span>
            <div className="mobile-card mobile-group-card">
              {templates.map((template) => {
                const on = templateIds?.includes(template.id) ?? false;
                return (
                  <button
                    key={template.id}
                    type="button"
                    className="mobile-list-row"
                    aria-pressed={on}
                    disabled={templateIds === null}
                    onClick={() => setTemplateIds((current) => (current ?? []).includes(template.id) ? (current ?? []).filter((id) => id !== template.id) : [...(current ?? []), template.id])}
                  >
                    <span className={`mobile-check mobile-check-square${on ? " mobile-check-on" : ""}`}>{on ? <MobileIcon name="check" size={14} strokeWidth={3} /> : null}</span>
                    <span className="mobile-list-row-label">{template.name}</span>
                  </button>
                );
              })}
            </div>
          </div>
        ) : !canReadTemplates ? (
          <div className="field-stack">
            <span className="field-label">{t("editModal.templates")}</span>
            <span className="field-help">{t("person.templatesNoPermission")}</span>
          </div>
        ) : null}
      </div>
    </Modal>
  );
}

function ImportSheet({ onClose, onImported }: { onClose: () => void; onImported: (result: ImportResult) => void }) {
  const t = useTranslations("participants");
  const tCommon = useTranslations("common");
  const tMobile = useTranslations("mobile");
  const showToast = useToast();
  const inputRef = useRef<HTMLInputElement>(null);
  const [file, setFile] = useState<File | null>(null);
  const [rowCount, setRowCount] = useState(0);
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<ImportResult | null>(null);

  async function pick(event: ChangeEvent<HTMLInputElement>) {
    const chosen = event.target.files?.[0] ?? null;
    event.target.value = "";
    if (!chosen) return;
    // Gleiche Auswertung wie Desktop und Backend (Spaltennamen, Anführungszeichen).
    setFile(chosen);
    setRowCount(parseParticipantCsv(await chosen.text()).rows.length);
  }

  async function runImport() {
    if (!file || busy) return;
    setBusy(true);
    try {
      const body = new FormData();
      body.append("file", file);
      const imported = await browserApiFetch<ImportResult>("/api/participants/import-csv", { method: "POST", body });
      setResult(imported);
      onImported(imported);
    } catch (error) {
      showToast(apiErrorMessage(error, tCommon, "csvImportErrors", t("toasts.csvImportFailed")), "error");
    } finally {
      setBusy(false);
    }
  }

  return (
    <Modal
      open
      size="sheet"
      title={result ? t("importResult.title") : t("emptyState.importList")}
      onClose={onClose}
      className="mobile-sheet"
      footer={
        <div className="modal-actions mobile-sheet-footer">
          <button type="button" className="button-ghost" onClick={onClose}>
            {result ? t("importResult.close") : t("csvPreview.cancel")}
          </button>
          {!result ? (
            <button type="button" className="button-primary" disabled={!file || busy || rowCount === 0} onClick={() => void runImport()}>
              {busy ? t("csvPreview.importing") : t("csvPreview.importEntries", { count: rowCount })}
            </button>
          ) : null}
        </div>
      }
    >
      <div className="grid mobile-sheet-body">
        <input ref={inputRef} type="file" accept=".csv,text/csv" hidden onChange={(event) => void pick(event)} />
        {result ? (
          <div className="mobile-card mobile-group-card">
            <MobileListRow label={t("importResult.imported", { count: result.imported.length })} />
            <MobileListRow label={t("importResult.duplicatesSkipped", { count: result.duplicates.length })} />
            <MobileListRow label={t("importResult.errorsCount", { count: result.errors.length })} />
          </div>
        ) : file ? (
          <div className="mobile-card mobile-group-card">
            {rowCount === 0 ? <MobileListRow label={t("csvPreview.noRows")} /> : null}
            <MobileListRow
              leading={<FileTypeTile name={file.name} />}
              label={
                <span className="mobile-row-stack">
                  <span className="mobile-row-title">{file.name}</span>
                  <span className="mobile-row-meta">{t("csvPreview.description", { count: rowCount })}</span>
                </span>
              }
              onClick={() => inputRef.current?.click()}
            />
          </div>
        ) : (
          <>
            <p className="field-help">{t("csvPreview.columns")}</p>
            <button type="button" className="button-secondary mobile-button-block" onClick={() => inputRef.current?.click()}>
              {tMobile("participants.chooseCsv")}
            </button>
          </>
        )}
      </div>
    </Modal>
  );
}
