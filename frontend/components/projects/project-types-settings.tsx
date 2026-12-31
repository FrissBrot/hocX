"use client";

import { useEffect, useState } from "react";
import { useTranslations } from "next-intl";

import { ActionMenu, type ActionMenuItem } from "@/components/ui/action-menu";
import { Badge } from "@/components/ui/badge";
import { DataTable } from "@/components/ui/data-table";
import { Modal } from "@/components/ui/modal";
import { ReorderButtons } from "@/components/ui/reorder-buttons";
import { SearchableSelect } from "@/components/ui/searchable-select";
import { Select } from "@/components/ui/select";
import { StatusBanner } from "@/components/ui/status-banner";
import { Switch } from "@/components/ui/switch";
import { useConfirm } from "@/contexts/confirm-context";
import { useToast } from "@/contexts/toast-context";
import { browserApiFetch } from "@/lib/api/client";
import { apiErrorMessage } from "@/lib/api/error-message";

import { projectTypeName } from "./project-labels";
import { PROJECT_TABS, type ProjectTab, type ProjectTerm, type ProjectTypeRead } from "./types";

const TERMS: ProjectTerm[] = ["event", "project", "order", "mandate"];
// Übersicht und Verlauf gehören zu jeder Akte (nicht abwählbar)
const FIXED_TABS: ProjectTab[] = ["overview", "history"];

type Draft = {
  id: string | null;
  system_key: string | null;
  lock_version: number | null;
  name: string;
  term: ProjectTerm;
  tabs: ProjectTab[];
  time_enabled: boolean;
  approval_required: boolean;
  project_required_for_time: boolean;
  default_circle_id: string | null;
  project_count: number | null;
};

function draftOf(row: ProjectTypeRead | null): Draft {
  if (!row) {
    return { id: null, system_key: null, lock_version: null, name: "", term: "project", tabs: [...PROJECT_TABS], time_enabled: false, approval_required: false, project_required_for_time: false, default_circle_id: null, project_count: 0 };
  }
  return {
    id: row.id, system_key: row.system_key, lock_version: row.lock_version, name: row.name ?? "", term: row.term,
    tabs: row.tabs, time_enabled: row.time_enabled, approval_required: row.approval_required, project_required_for_time: row.project_required_for_time,
    default_circle_id: row.default_circle_id, project_count: row.project_count ?? null,
  };
}

/**
 * Einstellungen › Projektarten (Brief 68): Liste der Arten mit Begriff, Zeiterfassung und Status, Reihenfolge,
 * «Neue Projektart», Bearbeiten (Name, Begriff, sichtbare Reiter, Schalter Zeit), Deaktivieren/Aktivieren und Löschen
 * (nur eigene Arten ohne Projekte; mitgelieferte nur deaktivieren). Ohne gebuchte Zeiterfassung sind die Zeit-Schalter
 * gesperrt mit Hinweis.
 */
export function ProjectTypesSettings({ initialTypes, timeBooked, canManage }: { initialTypes: ProjectTypeRead[]; timeBooked: boolean; canManage: boolean }) {
  const t = useTranslations("projects");
  const showToast = useToast();
  const confirm = useConfirm();
  const [types, setTypes] = useState<ProjectTypeRead[]>(() => [...initialTypes].sort((a, b) => a.sort_index - b.sort_index));
  const [draft, setDraft] = useState<Draft | null>(null);
  const [saving, setSaving] = useState(false);
  const [reordering, setReordering] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // Standard-Kreis: Auswahl der Kreise (ohne Recht darauf bleibt das Feld weg)
  const [circles, setCircles] = useState<{ id: string; name: string }[] | null>(null);
  useEffect(() => {
    if (!canManage) return;
    browserApiFetch<{ id: string; name: string; archived?: boolean; frozen?: boolean }[]>("/api/reading-circles?include_archived=false")
      .then((rows) => setCircles((rows ?? []).filter((row) => !row.archived && !row.frozen).map((row) => ({ id: row.id, name: row.name }))))
      .catch(() => setCircles(null));
  }, [canManage]);

  const replace = (row: ProjectTypeRead) => setTypes((current) => {
    const exists = current.some((item) => item.id === row.id);
    return (exists ? current.map((item) => (item.id === row.id ? row : item)) : [...current, row]).sort((a, b) => a.sort_index - b.sort_index);
  });

  async function save() {
    if (!draft || saving) return;
    setSaving(true);
    setError(null);
    const body: Record<string, unknown> = {
      term: draft.term,
      tabs: draft.tabs,
      time_enabled: draft.time_enabled,
      approval_required: draft.approval_required,
      project_required_for_time: draft.project_required_for_time,
    };
    if (circles) body.default_circle_id = draft.default_circle_id;
    // Mitgelieferte Art: leerer Name = übersetzte Standardbezeichnung
    body.name = draft.name.trim() || (draft.system_key ? null : "");
    try {
      const saved = draft.id
        ? await browserApiFetch<ProjectTypeRead>(`/api/project-types/${draft.id}`, { method: "PUT", body: JSON.stringify({ ...body, lock_version: draft.lock_version }) })
        : await browserApiFetch<ProjectTypeRead>("/api/project-types", { method: "POST", body: JSON.stringify({ ...body, sort_index: types.length * 10 }) });
      if (saved) replace(saved);
      setDraft(null);
      showToast(t("typeSettings.saved"), "success");
    } catch (err) {
      setError(apiErrorMessage(err, t, "errors", t("errors.saveFailed")));
    } finally {
      setSaving(false);
    }
  }

  async function setArchived(row: ProjectTypeRead, archived: boolean) {
    try {
      const saved = await browserApiFetch<ProjectTypeRead>(`/api/project-types/${row.id}/${archived ? "archive" : "restore"}`, { method: "POST" });
      if (saved) replace(saved);
      showToast(archived ? t("typeSettings.deactivated") : t("typeSettings.activated"), "success");
    } catch (err) {
      showToast(apiErrorMessage(err, t, "errors", t("errors.saveFailed")), "error");
    }
  }

  async function remove(row: ProjectTypeRead) {
    const ok = await confirm({ title: t("typeSettings.deleteTitle"), message: t("typeSettings.deleteText", { name: projectTypeName(row, t) }), confirmLabel: t("file.delete"), tone: "danger" });
    if (!ok) return;
    try {
      await browserApiFetch(`/api/project-types/${row.id}`, { method: "DELETE" });
      setTypes((current) => current.filter((item) => item.id !== row.id));
      showToast(t("typeSettings.deleted"), "success");
    } catch (err) {
      showToast(apiErrorMessage(err, t, "errors", t("errors.saveFailed")), "error");
    }
  }

  async function move(from: number, to: number) {
    // Ein Verschieben nach dem anderen: schnelle Klicks würden sonst mit veralteter Version speichern (409)
    if (reordering) return;
    setReordering(true);
    try {
      await reorder(from, to);
    } finally {
      setReordering(false);
    }
  }

  async function reorder(from: number, to: number) {
    const next = [...types];
    const [item] = next.splice(from, 1);
    next.splice(to, 0, item);
    setTypes(next);
    // Nur die Zeilen mit geänderter Position speichern
    for (const [index, row] of next.entries()) {
      const sortIndex = index * 10;
      if (row.sort_index === sortIndex) continue;
      try {
        const saved = await browserApiFetch<ProjectTypeRead>(`/api/project-types/${row.id}`, { method: "PUT", body: JSON.stringify({ sort_index: sortIndex, lock_version: row.lock_version }) });
        if (saved) setTypes((current) => current.map((entry) => (entry.id === saved.id ? saved : entry)));
      } catch (err) {
        showToast(apiErrorMessage(err, t, "errors", t("errors.saveFailed")), "error");
        return;
      }
    }
  }

  const showCounts = types.some((row) => row.project_count != null);

  const toggleTab = (tab: ProjectTab) => setDraft((current) => current && ({
    ...current, tabs: current.tabs.includes(tab) ? current.tabs.filter((item) => item !== tab) : PROJECT_TABS.filter((item) => item === tab || current.tabs.includes(item)),
  }));

  return (
    <div className="grid project-types">
      <div className="page-header">
        <div>
          <h1 className="page-title">{t("typeSettings.title")}</h1>
          <p className="muted">{t("typeSettings.lead")}</p>
        </div>
        {canManage ? (
          <button type="button" className="button-primary" onClick={() => setDraft(draftOf(null))} data-help-id="projects.types.new">{t("typeSettings.new")}</button>
        ) : null}
      </div>

      <DataTable columns={[
        { key: "order", label: t("typeSettings.colOrder") },
        { key: "name", label: t("typeSettings.colName") },
        { key: "term", label: t("typeSettings.colTerm") },
        { key: "time", label: t("typeSettings.colTime") },
        ...(showCounts ? [{ key: "count", label: t("typeSettings.colProjects"), numeric: true }] : []),
        { key: "status", label: t("typeSettings.colActive") },
        { key: "actions", label: t("links.colActions") },
      ]}>
        {types.map((row, index) => {
          const items: ActionMenuItem[] = [
            { label: t("file.edit"), onClick: () => setDraft(draftOf(row)) },
            row.archived_at
              ? { label: t("typeSettings.activate"), onClick: () => void setArchived(row, false) }
              : { label: t("typeSettings.deactivate"), onClick: () => void setArchived(row, true) },
            // Mitgelieferte und verwendete Arten lassen sich nur deaktivieren
            ...(row.system_key || row.project_count ? [] : [{ label: t("file.delete"), onClick: () => void remove(row), danger: true, separatorBefore: true }]),
          ];
          return (
            <tr key={row.id}>
              <td>{canManage ? <ReorderButtons itemKey={row.id} name={projectTypeName(row, t)} index={index} count={types.length} onMove={move} disabled={reordering} /> : null}</td>
              <td>
                {canManage ? (
                  <button type="button" className="table-row-link" onClick={() => setDraft(draftOf(row))}>{projectTypeName(row, t)}</button>
                ) : projectTypeName(row, t)}
                {row.system_key ? <span className="muted projects-cell-sub project-types-sub">{t("typeSettings.system")}</span> : null}
              </td>
              <td>{t(`terms.${row.term}`)}</td>
              <td>{row.time_enabled ? (row.approval_required ? t("typeSettings.timeWithApproval") : t("typeSettings.timeOn")) : t("typeSettings.timeOff")}</td>
              {showCounts ? <td className="num num-end">{row.project_count ?? "–"}</td> : null}
              <td>
                {canManage ? (
                  <Switch
                    checked={!row.archived_at}
                    onChange={(value) => void setArchived(row, !value)}
                    label={row.archived_at ? t("typeSettings.inactive") : t("typeSettings.active")}
                    ariaLabel={t("typeSettings.activeFor", { name: projectTypeName(row, t) })}
                  />
                ) : row.archived_at ? <Badge variant="neutral">{t("typeSettings.inactive")}</Badge> : <Badge variant="success">{t("typeSettings.active")}</Badge>}
              </td>
              <td>{canManage ? <ActionMenu items={items} ariaLabel={t("links.rowActions", { title: projectTypeName(row, t) })} /> : null}</td>
            </tr>
          );
        })}
      </DataTable>
      <p className="field-help">{t("typeSettings.hint")}</p>

      {draft ? (
        <Modal open size="m" title={draft.id ? t("typeSettings.editTitle", { name: draft.name || projectTypeName(draft, t) }) : t("typeSettings.new")} onClose={() => setDraft(null)}>
          <form className="project-dialog" onSubmit={(event) => { event.preventDefault(); void save(); }}>
            {error ? <StatusBanner tone="error" message={error} /> : null}
            <div className="field-stack">
              <label className="field-stack">
                <span className="field-label">{t("typeSettings.name")}{draft.system_key ? null : <span className="project-req" aria-hidden="true">*</span>}</span>
                <input
                  value={draft.name}
                  maxLength={100}
                  required={!draft.system_key}
                  placeholder={draft.system_key ? projectTypeName({ name: null, system_key: draft.system_key }, t) : undefined}
                  onChange={(event) => setDraft({ ...draft, name: event.target.value })}
                  aria-describedby={draft.system_key ? "project-type-name-help" : undefined}
                  autoFocus
                />
              </label>
              {draft.system_key ? <span className="field-help" id="project-type-name-help">{t("typeSettings.nameSystemHelp")}</span> : null}
            </div>
            <div className="field-stack">
              <label className="field-stack">
                <span className="field-label">{t("typeSettings.term")}</span>
                <Select value={draft.term} onChange={(event) => setDraft({ ...draft, term: event.target.value as ProjectTerm })} aria-describedby="project-type-term-help">
                  {TERMS.map((term) => <option key={term} value={term}>{t(`terms.${term}`)}</option>)}
                </Select>
              </label>
              <span className="field-help" id="project-type-term-help">{t("typeSettings.termHelp", { term: t(`terms.${draft.term}`) })}</span>
            </div>
            {draft.id && (draft.system_key || draft.project_count) ? (
              <StatusBanner tone="info" message={draft.project_count
                ? t("typeSettings.usedBanner", { count: draft.project_count })
                : t("typeSettings.systemBanner")} />
            ) : null}
            <fieldset className="project-types-tabs">
              <legend className="project-dialog-heading">{t("typeSettings.tabs")}</legend>
              {PROJECT_TABS.map((tab) => (
                <label key={tab} className="project-assign-row">
                  <input type="checkbox" checked={FIXED_TABS.includes(tab) || draft.tabs.includes(tab)} disabled={FIXED_TABS.includes(tab)} onChange={() => toggleTab(tab)} />
                  <span>{t(`file.tab.${tab}`)}</span>
                </label>
              ))}
              <span className="field-help">{t("typeSettings.tabsHelp")}</span>
            </fieldset>
            <div className="project-dialog-section">
              <h3 className="project-dialog-heading">{t("typeSettings.behaviour")}</h3>
              <Switch checked={draft.time_enabled} disabled={!timeBooked} onChange={(value) => setDraft({ ...draft, time_enabled: value })}
                label={t("typeSettings.timeEnabled")} help={timeBooked ? undefined : t("typeSettings.notBooked")} />
              <Switch checked={draft.approval_required} disabled={!timeBooked || !draft.time_enabled} onChange={(value) => setDraft({ ...draft, approval_required: value })}
                label={t("typeSettings.approvalRequired")} help={t("typeSettings.approvalHelp")} />
              <Switch checked={draft.project_required_for_time} disabled={!timeBooked || !draft.time_enabled} onChange={(value) => setDraft({ ...draft, project_required_for_time: value })}
                label={t("typeSettings.projectRequired")} />
            </div>
            {circles && circles.length > 0 ? (
              <div className="project-dialog-section">
                <h3 className="project-dialog-heading">{t("typeSettings.defaults")}</h3>
                <div className="field-stack">
                  <span className="field-label" id="project-type-circle">{t("typeSettings.defaultCircle")}</span>
                  <SearchableSelect<{ id: string; name: string }, string>
                    options={circles}
                    getId={(row) => row.id}
                    getLabel={(row) => row.name}
                    value={draft.default_circle_id}
                    onChange={(row) => setDraft({ ...draft, default_circle_id: row?.id ?? null })}
                    nullLabel={t("dialog.noCircle")}
                    placeholder={t("dialog.noCircle")}
                    searchPlaceholder={t("dialog.searchCircle")}
                    emptyLabel={t("filter.noMatches")}
                    triggerProps={{ "aria-labelledby": "project-type-circle" }}
                  />
                </div>
              </div>
            ) : null}
            <div className="modal-actions">
              <button type="button" className="button-ghost" onClick={() => setDraft(null)}>{t("dialog.cancel")}</button>
              <button type="submit" className="button-primary" disabled={saving || (!draft.system_key && !draft.name.trim())}>{t("dialog.save")}</button>
            </div>
          </form>
        </Modal>
      ) : null}
    </div>
  );
}
