"use client";

import { FormEvent, useMemo, useState } from "react";
import { useTranslations } from "next-intl";

import { ActionMenu } from "@/components/ui/action-menu";
import { Badge } from "@/components/ui/badge";
import { LockedField } from "@/components/ui/locked-field";
import { DataTable } from "@/components/ui/data-table";
import { Modal, ModalSaveForm } from "@/components/ui/modal";
import { SearchableMultiSelect } from "@/components/ui/searchable-select";
import { StatusBanner } from "@/components/ui/status-banner";
import { useConfirm } from "@/contexts/confirm-context";
import { useToast } from "@/contexts/toast-context";
import { browserApiFetch } from "@/lib/api/client";
import { apiErrorCode, apiErrorMessage } from "@/lib/api/error-message";
import { roleName } from "@/lib/permissions";
import type { CircleMember, CircleMemberOptions, CircleRead, CircleSourceSyncResult, StructuredListDefinition } from "@/types/api";

import { ReadingCircleHistory } from "./reading-circle-history";
import {
  applySourceDraft,
  CircleSetDialog,
  draftComplete,
  draftFromCircle,
  ReadingCircleSourceSection,
  sourceLabel,
  type SourceDraft,
} from "./reading-circle-source";
import { CircleMatrixSetDialog, MatrixPendingBadge } from "./reading-circle-source-matrix";

export type CirclePerson = { id: string; display_name: string };

type Props = {
  initialCircles: CircleRead[];
  /** null: Rollenliste nicht verfügbar (ohne access.manage) - gespeicherte Rollen bleiben erhalten */
  roles: CircleMemberOptions["roles"] | null;
  people: CirclePerson[];
  /** Listen für «Mitglieder aus Liste» (1.16); null = ohne «Sitzungen bearbeiten» nicht verfügbar */
  lists?: StructuredListDefinition[] | null;
};

type CircleForm = {
  id: string | null;
  name: string;
  description: string;
  roleIds: string[];
  personIds: string[];
  /** Gespeicherte Mitglieder (Namen für Rollen/Personen ausserhalb der Auswahllisten, Hinweis lacks_read) */
  members: CircleMember[];
  /** Gespeicherter Stand (null = neu) und Bindung an eine Liste (1.16, L3) */
  circle: CircleRead | null;
  source: SourceDraft;
};

const MEMBER_PREVIEW = 4;

function emptyForm(): CircleForm {
  return { id: null, name: "", description: "", roleIds: [], personIds: [], members: [], circle: null, source: draftFromCircle(null) };
}

function formFromCircle(circle: CircleRead): CircleForm {
  return {
    id: circle.id,
    name: circle.name,
    description: circle.description ?? "",
    roleIds: circle.members.filter((member) => member.kind === "role").map((member) => member.id),
    // Personen aus der Liste sind nicht von Hand gewählt (sonst würden sie beim Speichern zu Handeinträgen)
    personIds: circle.members.filter((member) => member.kind === "user" && !member.from_source).map((member) => member.id),
    members: circle.members,
    circle,
    source: draftFromCircle(circle),
  };
}

/** Zugriff › Lesekreise (1.15, K2): Kreise aus Rollen und Personen anlegen, ändern, archivieren,
 * löschen. Ein Lesekreis an einem Protokoll lässt nur seine Mitglieder lesen, und erst abgeschlossen. */
export function ReadingCircleManagement({ initialCircles, roles, people, lists = null }: Props) {
  const t = useTranslations("readingCircles");
  const tNav = useTranslations("nav");
  const showToast = useToast();
  const confirm = useConfirm();
  const [circles, setCircles] = useState(initialCircles);
  const [showArchived, setShowArchived] = useState(false);
  const [form, setForm] = useState<CircleForm | null>(null);
  const [busy, setBusy] = useState(false);
  const [setOpen, setSetOpen] = useState(false);
  const [matrixSetOpen, setMatrixSetOpen] = useState(false);
  const [historyCircle, setHistoryCircle] = useState<CircleRead | null>(null);

  const memberLabel = (member: Pick<CircleMember, "label" | "system_key">) =>
    member.label ?? roleName({ name: null, system_key: member.system_key }, tNav);

  // Auswahllisten plus gespeicherte Mitglieder, die dort fehlen (z. B. ehemalige Personen)
  const roleOptions = useMemo(() => {
    const options = (roles ?? []).map((role) => ({ id: role.id, label: roleName(role, tNav) }));
    for (const member of form?.members ?? []) {
      if (member.kind === "role" && !options.some((option) => option.id === member.id)) {
        options.push({ id: member.id, label: memberLabel(member) });
      }
    }
    return options;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [roles, form?.members, tNav]);
  const personOptions = useMemo(() => {
    const options = people.map((person) => ({ id: person.id, label: person.display_name }));
    for (const member of form?.members ?? []) {
      if (member.kind === "user" && !member.from_source && !options.some((option) => option.id === member.id)) {
        options.push({ id: member.id, label: member.label ?? "" });
      }
    }
    return options.sort((a, b) => a.label.localeCompare(b.label));
  }, [people, form?.members]);

  const visible = showArchived ? circles : circles.filter((circle) => !circle.archived);
  const lacksRead = (form?.members ?? []).filter(
    (member) => member.lacks_read && (member.kind === "role" ? form?.roleIds.includes(member.id) : form?.personIds.includes(member.id)),
  );

  function replace(saved: CircleRead) {
    setCircles((current) =>
      current.some((circle) => circle.id === saved.id)
        ? current.map((circle) => (circle.id === saved.id ? saved : circle))
        : [...current, saved].sort((a, b) => a.name.localeCompare(b.name)),
    );
  }

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!form || !form.name.trim()) return;
    const members = [
      ...form.roleIds.map((id) => ({ kind: "role" as const, id })),
      ...form.personIds.map((id) => ({ kind: "user" as const, id })),
    ];
    setBusy(true);
    try {
      let saved: CircleRead;
      if (form.id) {
        await browserApiFetch<CircleRead>(`/api/reading-circles/${form.id}`, {
          method: "PATCH",
          body: JSON.stringify(form.circle?.source_entry_id || form.circle?.source?.kind === "matrix_columns"
            ? { description: form.description.trim() || null }
            : { name: form.name.trim(), description: form.description.trim() || null }),
        });
        saved = await browserApiFetch<CircleRead>(`/api/reading-circles/${form.id}/members`, {
          method: "PUT",
          body: JSON.stringify({ members }),
        });
      } else {
        saved = await browserApiFetch<CircleRead>("/api/reading-circles", {
          method: "POST",
          body: JSON.stringify({ name: form.name.trim(), description: form.description.trim() || null, members }),
        });
      }
      const bound = await applySourceDraft(saved.id, form.circle, form.source, form.source.origin === "matrix" ? t("matrix.stepUp") : t("source.stepUp"));
      replace(bound ?? saved);
      showToast(form.id ? t("toasts.saved") : t("toasts.created"), "success");
      setForm(null);
    } catch (error) {
      showToast(apiErrorMessage(error, t, "apiErrors", t("toasts.saveFailed")), "error");
    } finally {
      setBusy(false);
    }
  }

  async function setArchived(circle: CircleRead, archived: boolean, confirmed = false) {
    if (archived && !confirmed) {
      const ok = await confirm({ message: t("archiveConfirm", { name: circle.name }), confirmLabel: t("actions.archive") });
      if (!ok) return;
    }
    try {
      const saved = await browserApiFetch<CircleRead>(`/api/reading-circles/${circle.id}`, {
        method: "PATCH",
        body: JSON.stringify({ archived }),
      });
      replace(saved);
      showToast(archived ? t("toasts.archived") : t("toasts.unarchived"), "success");
    } catch (error) {
      showToast(apiErrorMessage(error, t, "apiErrors", t("toasts.saveFailed")), "error");
    }
  }

  async function reload() {
    try {
      setCircles(await browserApiFetch<CircleRead[]>("/api/reading-circles?include_archived=true"));
    } catch {
      // Liste bleibt wie sie ist; die nächste Aktion lädt neu
    }
  }

  async function sync(circle: CircleRead) {
    if (!circle.source) return;
    try {
      const result = await browserApiFetch<CircleSourceSyncResult>(`/api/reading-circle-sources/${circle.source.id}/sync`, {
        method: "POST",
        stepUpDescription: t("source.stepUp"),
      });
      showToast(t("source.synced", { added: result.added, removed: result.removed }), "success");
      await reload();
    } catch (error) {
      showToast(apiErrorMessage(error, t, "apiErrors", t("toasts.saveFailed")), "error");
    }
  }

  async function releaseSet(circle: CircleRead) {
    const source = circle.source;
    if (!source) return;
    const ok = await confirm({
      message: source.kind === "matrix_columns"
        ? t("matrix.releaseConfirm", { template: source.template_name ?? "" })
        : t("set.releaseConfirm", { list: source.list_name ?? "" }),
      confirmLabel: t("actions.releaseSet"),
    });
    if (!ok) return;
    try {
      // Kreise und Personen bleiben (als von Hand gewählt) - nichts fällt still weg
      await browserApiFetch(`/api/reading-circle-sources/${source.id}?keep_members=true`, { method: "DELETE", stepUpDescription: t("source.stepUp") });
      showToast(t("set.released"), "success");
      await reload();
    } catch (error) {
      showToast(apiErrorMessage(error, t, "apiErrors", t("toasts.saveFailed")), "error");
    }
  }

  async function applyPending(circle: CircleRead) {
    if (!circle.source) return;
    try {
      const result = await browserApiFetch<CircleSourceSyncResult>(`/api/reading-circle-sources/${circle.source.id}/apply-pending`, {
        method: "POST",
        stepUpDescription: t("matrix.stepUp"),
      });
      showToast(t("source.synced", { added: result.added, removed: result.removed }), "success");
    } catch (error) {
      showToast(apiErrorMessage(error, t, "apiErrors", t("toasts.saveFailed")), "error");
    }
    await reload();
  }

  async function remove(circle: CircleRead) {
    const ok = await confirm({ message: t("deleteConfirm", { name: circle.name }), tone: "danger", confirmLabel: t("actions.delete") });
    if (!ok) return;
    try {
      await browserApiFetch(`/api/reading-circles/${circle.id}`, { method: "DELETE" });
      setCircles((current) => current.filter((item) => item.id !== circle.id));
      showToast(t("toasts.deleted"), "success");
    } catch (error) {
      // Noch verwendet: nur archivieren möglich - direkt anbieten
      if (apiErrorCode(error) === "circle_in_use" && !circle.archived) {
        const archive = await confirm({ message: t("inUseConfirm", { name: circle.name }), confirmLabel: t("actions.archive") });
        if (archive) await setArchived(circle, true, true);
        return;
      }
      showToast(apiErrorMessage(error, t, "apiErrors", t("toasts.deleteFailed")), "error");
    }
  }

  return (
    <div className="grid">
      <div className="page-header">
        <div>
          <h1 className="page-title">{t("pageTitle")}</h1>
          <p className="muted">{t("pageHint")}</p>
        </div>
        <div className="u-flex u-wrap u-gap-2">
          {lists !== null ? (
            <button type="button" className="button-secondary" data-help-id="reading_circles.from_list" onClick={() => setSetOpen(true)}>
              {t("set.open")}
            </button>
          ) : null}
          <button type="button" className="button-secondary" data-help-id="reading_circles.from_matrix" onClick={() => setMatrixSetOpen(true)}>
            {t("matrix.setOpen")}
          </button>
          <button type="button" className="button-primary" onClick={() => setForm(emptyForm())}>
            {t("newCircle")}
          </button>
        </div>
      </div>

      <label className="checkbox-row">
        <input type="checkbox" checked={showArchived} onChange={(event) => setShowArchived(event.target.checked)} />
        <span>{t("showArchived")}</span>
      </label>

      <DataTable
        className="data-table-lg"
        columns={[t("columns.name"), t("columns.members"), t("columns.usage"), t("columns.actions")]}
        emptyMessage={circles.length === 0 ? t("empty") : t("emptyFiltered")}
      >
        {visible.map((circle) => {
          const labels = circle.members.map(memberLabel).filter(Boolean);
          const missingRead = circle.members.filter((member) => member.lacks_read).length;
          return (
            <tr key={circle.id}>
              <td>
                <span className="u-flex u-wrap u-gap-2 u-center">
                  <button type="button" className="table-row-link" onClick={() => setForm(formFromCircle(circle))}>
                    <strong>{circle.name}</strong>
                  </button>
                  {circle.archived ? <Badge variant="neutral">{t("badges.archived")}</Badge> : null}
                  {circle.source ? (
                    <Badge variant={circle.source.missing ? "warning" : "info"}>{sourceLabel(circle.source, t)}</Badge>
                  ) : null}
                  <MatrixPendingBadge source={circle.source} />
                </span>
                {circle.description ? <span className="field-help">{circle.description}</span> : null}
              </td>
              <td>
                <span>
                  {labels.length === 0
                    ? t("noMembers")
                    : labels.slice(0, MEMBER_PREVIEW).join(", ")}
                  {labels.length > MEMBER_PREVIEW ? ` ${t("moreMembers", { count: labels.length - MEMBER_PREVIEW })}` : null}
                </span>
                {missingRead > 0 ? (
                  <span className="u-flex u-mt-1">
                    <Badge variant="warning">{t("lacksReadBadge", { count: missingRead })}</Badge>
                  </span>
                ) : null}
              </td>
              <td>{t("usage", { protocols: circle.protocol_count, templates: circle.template_count })}</td>
              <td>
                <ActionMenu
                  ariaLabel={t("actions.menu", { name: circle.name })}
                  items={[
                    { label: t("actions.edit"), onClick: () => setForm(formFromCircle(circle)) },
                    { label: t("actions.history"), onClick: () => setHistoryCircle(circle) },
                    ...(circle.source && !circle.source.missing ? [{ label: t("actions.sync"), onClick: () => void sync(circle) }] : []),
                    ...(circle.source?.pending_protocol_number ? [{ label: t("matrix.applyPending"), onClick: () => void applyPending(circle) }] : []),
                    ...(circle.source?.kind === "list_entries" || circle.source?.kind === "matrix_columns"
                      ? [{ label: circle.source.kind === "matrix_columns" ? t("matrix.releaseSet") : t("actions.releaseSet"), onClick: () => void releaseSet(circle) }]
                      : []),
                    circle.archived
                      ? { label: t("actions.unarchive"), onClick: () => void setArchived(circle, false) }
                      : { label: t("actions.archive"), onClick: () => void setArchived(circle, true) },
                    { label: t("actions.delete"), onClick: () => void remove(circle), danger: true, separatorBefore: true },
                  ]}
                />
              </td>
            </tr>
          );
        })}
      </DataTable>

      <Modal
        open={!!form}
        onClose={() => setForm(null)}
        title={form?.id ? t("form.editTitle") : t("form.createTitle")}
        description={t("form.description")}
        size="wide"
      >
        {form ? (
          <ModalSaveForm className="grid" onSubmit={save}>
            {form.circle?.source_entry_id || form.circle?.source?.kind === "matrix_columns" ? (
              <>
                <LockedField label={t("form.name")} value={form.name} reasonId="reading-circle-name-locked" />
                <span className="field-help" id="reading-circle-name-locked">{form.circle?.source?.kind === "matrix_columns" ? t("matrix.nameFromMatrix") : t("source.nameFromList")}</span>
              </>
            ) : (
              <label className="field-stack">
                <span className="field-label">{t("form.name")}</span>
                <input
                  value={form.name}
                  maxLength={120}
                  required
                  autoFocus
                  onChange={(event) => setForm((current) => (current ? { ...current, name: event.target.value } : current))}
                />
              </label>
            )}
            <label className="field-stack">
              <span className="field-label">{t("form.descriptionLabel")}</span>
              <textarea
                rows={3}
                maxLength={1000}
                value={form.description}
                onChange={(event) => setForm((current) => (current ? { ...current, description: event.target.value } : current))}
              />
            </label>
            <div className="field-stack">
              <span className="field-label" id="reading-circle-roles-label">{t("form.roles")}</span>
              <SearchableMultiSelect
                options={roleOptions}
                getId={(option) => option.id}
                getLabel={(option) => option.label}
                values={form.roleIds}
                onChange={(ids) => setForm((current) => (current ? { ...current, roleIds: ids } : current))}
                placeholder={t("form.rolesPlaceholder")}
                disabled={roles === null}
                triggerProps={{ "aria-labelledby": "reading-circle-roles-label" }}
              />
              <span className="field-help">{roles === null ? t("form.rolesUnavailable") : t("form.rolesHelp")}</span>
            </div>
            <div className="field-stack">
              <span className="field-label" id="reading-circle-people-label">{t("form.people")}</span>
              <SearchableMultiSelect
                options={personOptions}
                getId={(option) => option.id}
                getLabel={(option) => option.label}
                values={form.personIds}
                onChange={(ids) => setForm((current) => (current ? { ...current, personIds: ids } : current))}
                placeholder={t("form.peoplePlaceholder")}
                triggerProps={{ "aria-labelledby": "reading-circle-people-label" }}
              />
              <span className="field-help">{t("form.peopleHelp")}</span>
            </div>
            <ReadingCircleSourceSection
              circle={form.circle}
              draft={form.source}
              lists={lists}
              disabled={busy}
              onChange={(source) => setForm((current) => (current ? { ...current, source } : current))}
              onSynced={() => void reload()}
            />
            {lacksRead.length > 0 ? (
              <StatusBanner tone="info" message={t("form.lacksRead", { names: lacksRead.map(memberLabel).join(", ") })} />
            ) : null}
            <div className="modal-actions">
              <button type="button" className="button-ghost" onClick={() => setForm(null)}>
                {t("form.cancel")}
              </button>
              <button data-modal-save type="submit" className="button-primary" disabled={busy || !form.name.trim() || !draftComplete(form.source)}>
                {form.id ? t("form.save") : t("form.create")}
              </button>
            </div>
          </ModalSaveForm>
        ) : null}
      </Modal>

      {lists !== null ? <CircleSetDialog open={setOpen} onClose={() => setSetOpen(false)} lists={lists} onCreated={() => void reload()} /> : null}
      <CircleMatrixSetDialog open={matrixSetOpen} onClose={() => setMatrixSetOpen(false)} onCreated={() => void reload()} />
      <ReadingCircleHistory circle={historyCircle} people={people} onClose={() => setHistoryCircle(null)} />
    </div>
  );
}
