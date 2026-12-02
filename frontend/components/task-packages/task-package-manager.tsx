"use client";

import { primaryCycleId } from "@/lib/cycles/primary";
import { FormEvent, useMemo, useState } from "react";
import { useTranslations } from "next-intl";

import { ActionIcon } from "@/components/ui/action-icons";
import { EmptyState } from "@/components/ui/empty-state";
import { FilterTabs } from "@/components/ui/filter-tabs";
import { SearchableSelect } from "@/components/ui/searchable-select";
import { Tabs } from "@/components/ui/tabs";
import { useConfirm } from "@/contexts/confirm-context";
import { useToast } from "@/contexts/toast-context";
import { ApiError, browserApiFetch } from "@/lib/api/client";
import { formatCycleName } from "@/lib/utils/cycle";
import {
  CycleConfigSummary,
  ParticipantSummary,
  StructuredListDefinition,
  StructuredListEntry,
  TaskPackage,
  TaskPackageEventTag,
  TaskPackageItem,
  TaskPackagePreview,
  TaskPackageRemovalImpact,
  TaskPackageTodoDeleteMode,
} from "@/types/api";
import { TaskPackageItemModal, TaskPackageItemPayload } from "@/components/task-packages/task-package-item-modal";
import { ResponsibleContext, currentCycleYear, splitTags } from "@/components/task-packages/task-package-labels";
import { TASK_PACKAGE_STARTERS, TaskPackageStarter, starterItemPayloads, suggestedStarterEventTag } from "@/components/task-packages/task-package-starters";
import {
  AssignCycleDialog,
  CycleForm,
  PackageDialog,
  PackageForm,
  PreviewDialog,
  RemovalDialog,
  RemovalTarget,
} from "@/components/task-packages/task-package-dialogs";
import { TaskPackageDetail } from "@/components/task-packages/task-package-detail";

const TASK_PACKAGE_ERROR_CODES = [
  "package_not_found", "item_not_found", "name_taken", "create_failed", "save_failed", "delete_failed", "generate_failed",
  "item_create_failed", "item_save_failed", "item_delete_failed", "order_incomplete", "order_failed", "cycle_not_found",
  "cycle_already_assigned", "cycle_assign_failed", "assignment_not_found", "assignment_save_failed", "assignment_delete_failed",
  "person_not_found", "list_row_not_found", "invalid_delete_mode", "invalid",
] as const;
type TaskPackageErrorCode = (typeof TASK_PACKAGE_ERROR_CODES)[number];

/** Bis zu so vielen Paketen als Reiter, darüber Paketwähler (Design 2026-11-30) */
const MAX_TABS = 6;

type PackageKind = "active" | "nocycle" | "paused";
type SwitcherFilter = "all" | "open" | "paused" | "nocycle";

type Props = {
  initialPackages: TaskPackage[];
  cycleConfigs: CycleConfigSummary[];
  responsibleLists: StructuredListDefinition[];
  entriesByList: Record<string, StructuredListEntry[]>;
  participants: ParticipantSummary[];
  eventTags: TaskPackageEventTag[];
  /** Abo-Feature nur lesend (nach Downgrade): alles sichtbar, nichts änderbar */
  readOnly?: boolean;
};

function sortPackages(packages: TaskPackage[]) {
  return [...packages].sort((a, b) => a.name.localeCompare(b.name));
}

function kindOf(pkg: TaskPackage): PackageKind {
  if (!pkg.is_active) return "paused";
  return pkg.cycles.length ? "active" : "nocycle";
}

function errorCode(error: unknown): string | undefined {
  const code = error instanceof ApiError ? (error.detail as { code?: unknown } | undefined)?.code : undefined;
  return typeof code === "string" ? code : undefined;
}

export function TaskPackageManager({ initialPackages, cycleConfigs, responsibleLists, entriesByList, participants, eventTags, readOnly = false }: Props) {
  const t = useTranslations("taskPackages");
  const confirm = useConfirm();
  const showToast = useToast();
  const [packages, setPackages] = useState(() => sortPackages(initialPackages));
  const [selectedId, setSelectedId] = useState<string | null>(() => sortPackages(initialPackages)[0]?.id ?? null);
  const [switcherFilter, setSwitcherFilter] = useState<SwitcherFilter>("all");
  const [orderMode, setOrderMode] = useState(false);
  const [syncingId, setSyncingId] = useState<string | null>(null);

  const [packageModal, setPackageModal] = useState<{ pkg: TaskPackage | null; starter: TaskPackageStarter | null } | null>(null);
  const [packageForm, setPackageForm] = useState<PackageForm>({ name: "", description: "", isActive: true });
  const [nameTaken, setNameTaken] = useState(false);
  const [starterEventTags, setStarterEventTags] = useState("");
  const [itemModal, setItemModal] = useState<{ pkg: TaskPackage; item: TaskPackageItem | null } | null>(null);
  const [cycleModal, setCycleModal] = useState<TaskPackage | null>(null);
  const [cycleForm, setCycleForm] = useState<CycleForm>({ cycleConfigId: null, start: "current" });
  const [removal, setRemoval] = useState<RemovalTarget | null>(null);
  const [removalMode, setRemovalMode] = useState<TaskPackageTodoDeleteMode>("future");
  const [removalImpact, setRemovalImpact] = useState<TaskPackageRemovalImpact | null>(null);
  const [previewTarget, setPreviewTarget] = useState<TaskPackage | null>(null);
  const [busy, setBusy] = useState(false);

  const context: ResponsibleContext = useMemo(
    () => ({
      listsById: new Map(responsibleLists.map((definition) => [definition.id, definition])),
      entriesByList,
      participantsById: new Map(participants.map((participant) => [participant.id, participant])),
    }),
    [responsibleLists, entriesByList, participants]
  );
  const cyclesById = useMemo(() => new Map(cycleConfigs.map((config) => [config.id, config])), [cycleConfigs]);
  const selected = packages.find((pkg) => pkg.id === selectedId) ?? packages[0] ?? null;

  function replacePackage(updated: TaskPackage) {
    setPackages((current) => sortPackages(current.some((pkg) => pkg.id === updated.id) ? current.map((pkg) => (pkg.id === updated.id ? updated : pkg)) : [...current, updated]));
  }

  /** Fehlercodes des Backends ({code, message}) übersetzen statt deutscher Texte anzuzeigen. */
  function errorText(error: unknown): string {
    const code = errorCode(error);
    if (code && (TASK_PACKAGE_ERROR_CODES as readonly string[]).includes(code)) return t(`errors.${code as TaskPackageErrorCode}`);
    return error instanceof Error ? error.message : t("errorGeneric");
  }

  async function run<T>(action: () => Promise<T>, successMessage?: string | ((result: T) => string), onError?: (error: unknown) => boolean): Promise<T | null> {
    setBusy(true);
    try {
      const result = await action();
      if (successMessage) showToast(typeof successMessage === "function" ? successMessage(result) : successMessage, "success");
      return result;
    } catch (error) {
      if (!onError?.(error)) showToast(errorText(error), "error");
      return null;
    } finally {
      setBusy(false);
    }
  }

  async function refresh(pkgId: string) {
    const refreshed = await run(() => browserApiFetch<TaskPackage>(`/api/task-packages/${pkgId}`));
    if (refreshed) replacePackage(refreshed);
  }

  // ── Pakete ──────────────────────────────────────────────────────────────

  function openPackageModal(pkg: TaskPackage | null, starter: TaskPackageStarter | null = null) {
    setNameTaken(false);
    setPackageForm(
      starter
        ? { name: t(`starters.${starter.id}.name`), description: t(`starters.${starter.id}.description`), isActive: true }
        : { name: pkg?.name ?? "", description: pkg?.description ?? "", isActive: pkg?.is_active ?? true }
    );
    setStarterEventTags(starter ? suggestedStarterEventTag(starter, eventTags) : "");
    setPackageModal({ pkg, starter });
  }

  async function savePackage(event: FormEvent) {
    event.preventDefault();
    if (!packageModal) return;
    const { pkg, starter } = packageModal;
    const body = JSON.stringify({ name: packageForm.name.trim(), description: packageForm.description.trim() || null, is_active: packageForm.isActive });
    const onError = (error: unknown) => {
      if (errorCode(error) !== "name_taken") return false;
      setNameTaken(true);
      return true;
    };
    let saved = await run(
      () => browserApiFetch<TaskPackage>(pkg ? `/api/task-packages/${pkg.id}` : "/api/task-packages", { method: pkg ? "PUT" : "POST", body }),
      starter ? undefined : pkg ? t("savedToast") : t("createdToast"),
      onError
    );
    if (!saved) return;
    if (starter) {
      // Vorlage: Aufgaben nacheinander anlegen (Reihenfolge = sort_index)
      for (const payload of starterItemPayloads(starter, t, splitTags(starterEventTags))) {
        const next = await run(() => browserApiFetch<TaskPackage>(`/api/task-packages/${saved?.id}/items`, { method: "POST", body: JSON.stringify(payload) }));
        if (!next) break;
        saved = next;
      }
      showToast(t("starterCreatedToast", { count: saved.items.length }), "success");
    }
    replacePackage(saved);
    setSelectedId(saved.id);
    setPackageModal(null);
  }

  async function toggleActive(pkg: TaskPackage) {
    const saved = await run(
      () => browserApiFetch<TaskPackage>(`/api/task-packages/${pkg.id}`, { method: "PUT", body: JSON.stringify({ is_active: !pkg.is_active }) }),
      pkg.is_active ? t("pausedToast") : t("resumedToast")
    );
    if (saved) replacePackage(saved);
  }

  async function duplicatePackage(pkg: TaskPackage) {
    const names = new Set(packages.map((candidate) => candidate.name));
    let name = t("copyName", { name: pkg.name });
    for (let index = 2; names.has(name); index += 1) name = t("copyNameNumbered", { name: pkg.name, number: index });
    const copy = await run(
      () => browserApiFetch<TaskPackage>(`/api/task-packages/${pkg.id}/duplicate`, { method: "POST", body: JSON.stringify({ name }) }),
      t("duplicatedToast", { name })
    );
    if (copy) {
      replacePackage(copy);
      setSelectedId(copy.id);
    }
  }

  async function syncPackage(pkg: TaskPackage): Promise<boolean> {
    setSyncingId(pkg.id);
    try {
      const result = await run(
        () => browserApiFetch<{ created: number; updated: number }>(`/api/task-packages/${pkg.id}/sync`, { method: "POST" }),
        (value) => t("syncedToast", { created: value.created, updated: value.updated })
      );
      if (result) await refresh(pkg.id);
      return result !== null;
    } finally {
      setSyncingId(null);
    }
  }

  // ── Aufgaben ────────────────────────────────────────────────────────────

  async function saveItem(payload: TaskPackageItemPayload) {
    if (!itemModal) return;
    const { pkg, item } = itemModal;
    const saved = await run(
      () =>
        browserApiFetch<TaskPackage>(item ? `/api/task-packages/${pkg.id}/items/${item.id}` : `/api/task-packages/${pkg.id}/items`, {
          method: item ? "PUT" : "POST",
          body: JSON.stringify(payload),
        }),
      item ? t("itemSavedToast") : t("itemAddedToast")
    );
    if (saved) {
      replacePackage(saved);
      setItemModal(null);
    }
  }

  async function deleteItem(pkg: TaskPackage, item: TaskPackageItem) {
    const ok = await confirm({ title: t("deleteItemTitle", { task: item.task }), message: t("deleteItemConfirm"), tone: "danger", confirmLabel: t("remove") });
    if (!ok) return;
    const saved = await run(() => browserApiFetch<TaskPackage>(`/api/task-packages/${pkg.id}/items/${item.id}`, { method: "DELETE" }), t("itemRemovedToast"));
    if (saved) replacePackage(saved);
  }

  async function moveItem(pkg: TaskPackage, from: number, to: number) {
    const ids = pkg.items.map((item) => item.id);
    if (to < 0 || to >= ids.length) return;
    const [moved] = ids.splice(from, 1);
    ids.splice(to, 0, moved);
    const saved = await run(() =>
      browserApiFetch<TaskPackage>(`/api/task-packages/${pkg.id}/items/reorder`, { method: "POST", body: JSON.stringify({ item_ids: ids }) })
    );
    if (saved) replacePackage(saved);
  }

  // ── Zyklen ──────────────────────────────────────────────────────────────

  function availableCycles(pkg: TaskPackage) {
    const assigned = new Set(pkg.cycles.map((cycle) => cycle.cycle_config_id));
    return cycleConfigs.filter((config) => !assigned.has(config.id));
  }

  function openCycleModal(pkg: TaskPackage) {
    setPreviewTarget(null);
    // Hauptzyklus vorausgewählt (1.11), sonst der erste noch freie Jahreszyklus
    setCycleForm({ cycleConfigId: primaryCycleId(availableCycles(pkg)), start: "current" });
    setCycleModal(pkg);
  }

  async function assignCycle(event: FormEvent) {
    event.preventDefault();
    const config = cycleForm.cycleConfigId ? cyclesById.get(cycleForm.cycleConfigId) : undefined;
    if (!cycleModal || !config) return;
    const current = currentCycleYear(config);
    const startYear = cycleForm.start === "next" ? current + 1 : current;
    const saved = await run(
      () =>
        browserApiFetch<TaskPackage>(`/api/task-packages/${cycleModal.id}/cycles`, {
          method: "POST",
          body: JSON.stringify({ cycle_config_id: config.id, start_cycle_year: startYear }),
        }),
      (value) => (cycleForm.start === "current" && value.is_active ? t("cycleAssignedCreatedToast", { count: value.todo_count }) : t("cycleAssignedToast"))
    );
    if (saved) {
      replacePackage(saved);
      setCycleModal(null);
    }
  }

  // ── Löschen ─────────────────────────────────────────────────────────────

  async function openRemoval(target: RemovalTarget) {
    setRemovalMode("future");
    setRemovalImpact(null);
    setRemoval(target);
    const query = target.kind === "cycle" ? `?package_cycle_id=${encodeURIComponent(target.cycleId)}` : "";
    const impact = await run(() => browserApiFetch<TaskPackageRemovalImpact>(`/api/task-packages/${target.pkg.id}/removal-impact${query}`));
    if (impact) setRemovalImpact(impact);
    else setRemoval(null);
  }

  async function confirmRemoval(event: FormEvent) {
    event.preventDefault();
    if (!removal) return;
    const total = removalImpact ? removalImpact.all.deleted + removalImpact.all.kept : 0;
    const mode = total === 0 ? "none" : removalMode;
    const path =
      removal.kind === "package"
        ? `/api/task-packages/${removal.pkg.id}?todos=${mode}`
        : `/api/task-packages/${removal.pkg.id}/cycles/${removal.cycleId}?todos=${mode}`;
    const result = await run(
      () => browserApiFetch<{ deleted: number; kept: number }>(path, { method: "DELETE" }),
      (value) => (total === 0 ? (removal.kind === "package" ? t("packageDeletedToast") : t("cycleRemovedToast")) : t("removedToast", { deleted: value.deleted, kept: value.kept }))
    );
    if (!result) return;
    if (removal.kind === "package") {
      setPackages((current) => current.filter((pkg) => pkg.id !== removal.pkg.id));
      setSelectedId(null);
    } else {
      await refresh(removal.pkg.id);
    }
    setRemoval(null);
  }

  // ── Vorschau ────────────────────────────────────────────────────────────

  async function loadPreview(pkg: TaskPackage, cycleId: string, year: number): Promise<TaskPackagePreview | null> {
    return run(() => browserApiFetch<TaskPackagePreview>(`/api/task-packages/${pkg.id}/preview?cycle_config_id=${encodeURIComponent(cycleId)}&cycle_year=${year}`));
  }

  // ── Ansicht ─────────────────────────────────────────────────────────────

  function selectPackage(id: string) {
    setSelectedId(id);
    setOrderMode(false);
  }

  function detailFor(pkg: TaskPackage) {
    return (
      <TaskPackageDetail
        pkg={pkg}
        cyclesById={cyclesById}
        canAssignCycle={cycleConfigs.length === 0 || availableCycles(pkg).length > 0}
        context={context}
        eventTags={eventTags}
        readOnly={readOnly}
        syncing={syncingId === pkg.id}
        orderMode={orderMode}
        onOrderModeChange={setOrderMode}
        actions={{
          onPreview: () => setPreviewTarget(pkg),
          onSync: () => void syncPackage(pkg),
          onEdit: () => openPackageModal(pkg),
          onToggleActive: () => void toggleActive(pkg),
          onDuplicate: () => void duplicatePackage(pkg),
          onDelete: () => void openRemoval({ kind: "package", pkg }),
          onAssignCycle: () => openCycleModal(pkg),
          onRemoveCycle: (cycleId, cycleName) => void openRemoval({ kind: "cycle", pkg, cycleId, cycleName }),
          onAddItem: () => setItemModal({ pkg, item: null }),
          onEditItem: (item) => setItemModal({ pkg, item }),
          onDeleteItem: (item) => void deleteItem(pkg, item),
          onMoveItem: (from, to) => moveItem(pkg, from, to),
        }}
      />
    );
  }

  const kindLabel = (kind: PackageKind) => t(`kind.${kind}`);
  const matchesFilter = (pkg: TaskPackage, filter: SwitcherFilter) =>
    filter === "all" || (filter === "open" ? pkg.open_todo_count > 0 : kindOf(pkg) === filter);
  const switcherOptions = packages
    .filter((pkg) => matchesFilter(pkg, switcherFilter) || pkg.id === selected?.id)
    .sort((a, b) => ["active", "nocycle", "paused"].indexOf(kindOf(a)) - ["active", "nocycle", "paused"].indexOf(kindOf(b)) || a.name.localeCompare(b.name));
  const selectedIndex = selected ? packages.findIndex((pkg) => pkg.id === selected.id) : -1;
  const kindCounts = (["active", "nocycle", "paused"] as PackageKind[])
    .map((kind) => ({ kind, count: packages.filter((pkg) => kindOf(pkg) === kind).length }))
    .filter((entry) => entry.count > 0);

  const itemCycle = itemModal?.pkg.cycles[0];
  const itemCycleConfig = itemCycle ? cyclesById.get(itemCycle.cycle_config_id) : undefined;

  return (
    <div className="grid task-package-page">
      <div className="page-header">
        <div>
          <h1 className="page-title">{t("pageTitle")}</h1>
          <p className="muted">{t("pageDescription")}</p>
        </div>
        {!readOnly ? (
          <button type="button" className="button-primary" onClick={() => openPackageModal(null)}>
            <ActionIcon name="add" />
            {t("newPackage")}
          </button>
        ) : null}
      </div>

      {packages.length === 0 ? (
        <EmptyState
          title={t("emptyTitle")}
          description={t("emptyDescription")}
          hint={
            readOnly ? undefined : (
              <div className="task-package-starters">
                <span className="field-label">{t("startersTitle")}</span>
                {TASK_PACKAGE_STARTERS.map((starter) => (
                  <button key={starter.id} type="button" className="task-package-starter" onClick={() => openPackageModal(null, starter)}>
                    <span className="task-package-starter-text">
                      <strong>{t(`starters.${starter.id}.name`)}</strong>
                      <span className="muted">{t("starterSummary", { count: starter.items.length, description: t(`starters.${starter.id}.description`) })}</span>
                    </span>
                    <span className="task-package-starter-action">{t("starterUse")}</span>
                  </button>
                ))}
              </div>
            )
          }
        />
      ) : packages.length <= MAX_TABS ? (
        <div className="task-package-tabs">
          <Tabs
            activeId={selected?.id}
            onChange={selectPackage}
            tabs={packages.map((pkg) => ({
              id: pkg.id,
              label: pkg.name,
              note: kindOf(pkg) === "active" ? null : kindLabel(kindOf(pkg)),
              count: pkg.open_todo_count,
              content: pkg.id === selected?.id ? detailFor(pkg) : null,
            }))}
          />
        </div>
      ) : (
        <div className="grid">
          <div className="task-package-switcher">
            <div className="field-stack task-package-switcher-select">
              <span className="field-label" id="task-package-switcher-label">{t("switcherLabel")}</span>
              <SearchableSelect
                options={switcherOptions}
                getId={(pkg) => pkg.id}
                getLabel={(pkg) =>
                  t("switcherOption", {
                    name: pkg.name,
                    state: pkg.open_todo_count ? t("openCount", { count: pkg.open_todo_count }) : kindLabel(kindOf(pkg)),
                  })
                }
                value={selected?.id ?? null}
                onChange={(pkg) => pkg && selectPackage(pkg.id)}
                searchPlaceholder={t("switcherSearch")}
                emptyLabel={t("switcherNone")}
                triggerProps={{ "aria-labelledby": "task-package-switcher-label" }}
              />
            </div>
            <div className="task-package-switcher-nav">
              <button
                type="button"
                className="button-icon"
                aria-label={t("previousPackage")}
                title={t("previousPackage")}
                onClick={() => selectPackage(packages[(selectedIndex - 1 + packages.length) % packages.length].id)}
              >
                <span aria-hidden="true">‹</span>
              </button>
              <button
                type="button"
                className="button-icon"
                aria-label={t("nextPackage")}
                title={t("nextPackage")}
                onClick={() => selectPackage(packages[(selectedIndex + 1) % packages.length].id)}
              >
                <span aria-hidden="true">›</span>
              </button>
              <span className="muted">{t("switcherPosition", { position: selectedIndex + 1, total: packages.length })}</span>
            </div>
            <span className="task-package-switcher-summary">
              {kindCounts.map((entry) => (
                <span key={entry.kind} className={`task-package-kind task-package-kind-${entry.kind}`}>
                  {t(`kindCount.${entry.kind}`, { count: entry.count })}
                </span>
              ))}
            </span>
          </div>
          <FilterTabs
            variant="chips"
            value={switcherFilter}
            onChange={setSwitcherFilter}
            options={(["all", "open", "paused", "nocycle"] as SwitcherFilter[]).map((filter) => ({
              value: filter,
              label: t(`switcherFilter.${filter}`),
              count: packages.filter((pkg) => matchesFilter(pkg, filter)).length,
            }))}
          />
          {selected ? detailFor(selected) : null}
        </div>
      )}

      <PackageDialog
        open={packageModal !== null}
        editing={!!packageModal?.pkg}
        form={packageForm}
        onChange={(form) => {
          setPackageForm(form);
          if (nameTaken && form.name !== packageForm.name) setNameTaken(false);
        }}
        nameTaken={nameTaken}
        starterItemCount={packageModal?.starter?.items.length ?? 0}
        starterEventTag={packageModal?.starter?.eventTag ? { value: starterEventTags, onChange: setStarterEventTags, eventTags } : null}
        busy={busy}
        onClose={() => setPackageModal(null)}
        onSubmit={savePackage}
      />

      <AssignCycleDialog
        pkg={cycleModal}
        available={cycleModal ? availableCycles(cycleModal) : []}
        form={cycleForm}
        onChange={setCycleForm}
        busy={busy}
        onClose={() => setCycleModal(null)}
        onSubmit={assignCycle}
      />

      <RemovalDialog
        target={removal}
        impact={removalImpact}
        mode={removalMode}
        onModeChange={setRemovalMode}
        busy={busy}
        onClose={() => setRemoval(null)}
        onSubmit={confirmRemoval}
      />

      <PreviewDialog
        pkg={previewTarget ? packages.find((pkg) => pkg.id === previewTarget.id) ?? previewTarget : null}
        cyclesById={cyclesById}
        readOnly={readOnly}
        busy={busy}
        load={loadPreview}
        onAssign={openCycleModal}
        onSync={syncPackage}
        onClose={() => setPreviewTarget(null)}
      />

      <TaskPackageItemModal
        open={itemModal !== null}
        item={itemModal?.item ?? null}
        packageName={itemModal?.pkg.name}
        responsibleLists={responsibleLists}
        entriesByList={entriesByList}
        participants={participants}
        eventTags={eventTags}
        exampleCycle={
          itemCycle && itemCycleConfig
            ? { config: itemCycleConfig, year: itemCycle.current_cycle_year, label: formatCycleName(itemCycleConfig.name_pattern, itemCycle.current_cycle_year) }
            : null
        }
        onClose={() => setItemModal(null)}
        onSave={saveItem}
      />
    </div>
  );
}
