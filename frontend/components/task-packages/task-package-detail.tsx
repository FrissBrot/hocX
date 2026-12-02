"use client";

import { useTranslations } from "next-intl";

import { ActionIcon } from "@/components/ui/action-icons";
import { ActionMenu } from "@/components/ui/action-menu";
import { Badge } from "@/components/ui/badge";
import { DataTable, DataToolbar } from "@/components/ui/data-table";
import { ReorderButtons } from "@/components/ui/reorder-buttons";
import { formatCycleName } from "@/lib/utils/cycle";
import { formatDate } from "@/lib/utils/format";
import type { CycleConfigSummary, TaskPackage, TaskPackageEventTag, TaskPackageItem } from "@/types/api";
import {
  ResponsibleContext,
  dueBeforeCreation,
  dueRuleLabel,
  eventTagsOf,
  quotedTags,
  recurrenceDetail,
  recurrenceLabel,
  responsibleDetail,
  responsibleLabel,
} from "@/components/task-packages/task-package-labels";

function EyeIcon() {
  return (
    <svg viewBox="0 0 24 24" width={16} height={16} fill="none" stroke="currentColor" strokeWidth={1.9} strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d="M2 12s3.6-7 10-7 10 7 10 7-3.6 7-10 7S2 12 2 12zM12 15a3 3 0 100-6 3 3 0 000 6z" />
    </svg>
  );
}

function SyncIcon({ spinning }: { spinning: boolean }) {
  return (
    <svg className={spinning ? "task-package-spin" : undefined} viewBox="0 0 24 24" width={16} height={16} fill="none" stroke="currentColor" strokeWidth={1.9} strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d="M20 12a8 8 0 01-14.3 4.9M4 12a8 8 0 0114.3-4.9M18.5 3v4.5H14M5.5 21v-4.5H10" />
    </svg>
  );
}

export type DetailActions = {
  onPreview: () => void;
  onSync: () => void;
  onEdit: () => void;
  onToggleActive: () => void;
  onDuplicate: () => void;
  onDelete: () => void;
  onAssignCycle: () => void;
  onRemoveCycle: (cycleId: string, cycleName: string) => void;
  onAddItem: () => void;
  onEditItem: (item: TaskPackageItem) => void;
  onDeleteItem: (item: TaskPackageItem) => void;
  onMoveItem: (from: number, to: number) => Promise<unknown>;
};

export function TaskPackageDetail({
  pkg,
  cyclesById,
  canAssignCycle,
  context,
  eventTags,
  readOnly,
  syncing,
  orderMode,
  onOrderModeChange,
  actions,
}: {
  pkg: TaskPackage;
  cyclesById: Map<string, CycleConfigSummary>;
  /** Es gibt noch Zyklen, denen das Paket nicht zugewiesen ist (oder gar keine: dann erklärt der Dialog) */
  canAssignCycle: boolean;
  context: ResponsibleContext;
  eventTags: TaskPackageEventTag[];
  readOnly: boolean;
  syncing: boolean;
  orderMode: boolean;
  onOrderModeChange: (value: boolean) => void;
  actions: DetailActions;
}) {
  const t = useTranslations("taskPackages");
  const tCommon = useTranslations("common");
  const knownTags = new Map(eventTags.map((info) => [info.tag, info.event_count]));
  const hasCycles = pkg.cycles.length > 0;

  return (
    <section className="section-card task-package-detail" aria-labelledby={`task-package-${pkg.id}`}>
      <div className="task-package-header">
        <div className="task-package-heading">
          <div className="task-package-title">
            <h2 id={`task-package-${pkg.id}`}>{pkg.name}</h2>
            <Badge variant={pkg.is_active ? "success" : "neutral"} dot>
              {pkg.is_active ? t("statusActive") : t("statusPaused")}
            </Badge>
          </div>
          {pkg.description ? <p className="muted task-package-description">{pkg.description}</p> : null}
          <div className="task-package-meta">
            <span className="task-package-cycles">
              <span className="task-package-meta-label">{t("cycleLabel")}</span>
              {pkg.cycles.map((cycle) => {
                const config = cyclesById.get(cycle.cycle_config_id);
                const startLabel = config ? formatCycleName(config.name_pattern, cycle.start_cycle_year) : String(cycle.start_cycle_year);
                const removeLabel = t("removeCycleLabel", { cycle: cycle.cycle_config_name });
                return (
                  <span key={cycle.id} className="task-package-cycle-chip">
                    {cycle.cycle_config_name}
                    <span className="task-package-cycle-from">{t("cycleFrom", { start: startLabel })}</span>
                    {!readOnly ? (
                      <button type="button" className="task-package-chip-remove" aria-label={removeLabel} title={removeLabel} onClick={() => actions.onRemoveCycle(cycle.id, cycle.cycle_config_name)}>
                        <ActionIcon name="close" width={12} height={12} />
                      </button>
                    ) : null}
                  </span>
                );
              })}
              {!hasCycles ? <span className="muted">{t("cycleNone")}</span> : null}
              {!readOnly && canAssignCycle ? (
                <button type="button" className="task-package-chip-add" aria-label={t("assignCycle")} title={t("assignCycle")} onClick={actions.onAssignCycle}>
                  <ActionIcon name="add" width={12} height={12} />
                  {!hasCycles ? <span>{t("assignShort")}</span> : null}
                </button>
              ) : null}
            </span>
            <span className="task-package-stat">
              {pkg.todo_count ? t("statOpen", { open: pkg.open_todo_count, total: pkg.todo_count }) : t("statNone")}
            </span>
            {pkg.next_due ? (
              <span className="task-package-stat">{t("statNextDue", { date: formatDate(pkg.next_due.due_date).slice(0, 6), task: pkg.next_due.task })}</span>
            ) : null}
          </div>
        </div>
        <div className="task-package-header-actions">
          <button type="button" className="button-secondary" onClick={actions.onPreview}>
            <EyeIcon />
            {t("actionPreview")}
          </button>
          {pkg.is_active && hasCycles && !readOnly ? (
            <button type="button" className="button-secondary" onClick={actions.onSync} disabled={syncing} aria-label={t("actionSync")}>
              <SyncIcon spinning={syncing} />
              {syncing ? t("syncing") : t("actionSyncShort")}
            </button>
          ) : null}
          {!readOnly ? (
            <ActionMenu
              ariaLabel={t("actionsLabel", { name: pkg.name })}
              items={[
                { label: tCommon("edit"), onClick: actions.onEdit },
                { label: pkg.is_active ? t("actionPause") : t("actionResume"), onClick: actions.onToggleActive },
                { label: t("actionDuplicate"), onClick: actions.onDuplicate },
                { label: tCommon("delete"), onClick: actions.onDelete, danger: true, separatorBefore: true },
              ]}
            />
          ) : null}
        </div>
      </div>

      {!pkg.is_active ? (
        <div className="task-package-notice task-package-notice-neutral" role="status">
          <span>{t("noticePaused")}</span>
          {!readOnly ? (
            <button type="button" className="button-secondary" onClick={actions.onToggleActive}>
              {t("actionResume")}
            </button>
          ) : null}
        </div>
      ) : !hasCycles ? (
        <div className="task-package-notice task-package-notice-warning" role="status">
          <span>{t("noCycles")}</span>
          {!readOnly && canAssignCycle ? (
            <button type="button" className="button-secondary" onClick={actions.onAssignCycle}>
              {t("assignCycle")}
            </button>
          ) : null}
        </div>
      ) : null}

      <DataToolbar
        title={t("itemsTitleCount", { count: pkg.items.length })}
        actions={
          readOnly ? undefined : orderMode ? (
            <button type="button" className="button-primary" onClick={() => onOrderModeChange(false)}>
              {t("orderDone")}
            </button>
          ) : (
            <>
              {pkg.items.length > 1 ? (
                <button type="button" className="button-secondary" onClick={() => onOrderModeChange(true)}>
                  {t("orderMode")}
                </button>
              ) : null}
              <button type="button" className="button-primary" onClick={actions.onAddItem}>
                {t("addItem")}
              </button>
            </>
          )
        }
      />
      <DataTable
        className="task-package-table"
        columns={[
          { key: "task", label: t("colTask") },
          { key: "responsible", label: t("colResponsible") },
          { key: "recurrence", label: t("colRecurrence") },
          { key: "due", label: t("colDue") },
          { key: "actions", label: t("colActions") },
        ]}
        emptyMessage={t("noItems")}
      >
        {pkg.items.map((item, index) => {
          const tags = eventTagsOf(item.recurrence);
          const missingTags = item.recurrence.type === "events" ? tags.filter((tag) => !knownTags.get(tag)) : [];
          const late = dueBeforeCreation(item.recurrence, item.due_rule);
          const sub = [...item.tags.map((tag) => t("hashTag", { tag })), item.reference_link ?? ""].filter(Boolean).join(" · ");
          return (
            <tr key={item.id}>
              <td>
                {readOnly || orderMode ? (
                  <span className="task-package-cell-main">{item.task}</span>
                ) : (
                  <button type="button" className="table-row-link task-package-cell-main" onClick={() => actions.onEditItem(item)}>
                    {item.task}
                  </button>
                )}
                {sub ? <span className="task-package-cell-sub">{sub}</span> : null}
              </td>
              <td>
                {item.responsible.length === 0 ? (
                  <span className="muted">{t("responsibleNone")}</span>
                ) : (
                  <>
                    <span className="task-package-cell-main">{item.responsible.map((entry) => responsibleLabel(entry, context, t)).join(", ")}</span>
                    <span className="task-package-cell-sub">{responsibleDetail(item.responsible, context, t)}</span>
                  </>
                )}
              </td>
              <td>
                <span className="task-package-cell-main">{recurrenceLabel(item.recurrence, t)}</span>
                {missingTags.length ? (
                  <span className="task-package-cell-sub task-package-cell-warning">{t("eventTagsUnknown", { count: missingTags.length, tags: quotedTags(missingTags, t) })}</span>
                ) : recurrenceDetail(item.recurrence, t) ? (
                  <span className="task-package-cell-sub">{recurrenceDetail(item.recurrence, t)}</span>
                ) : null}
              </td>
              <td>
                <span className={item.due_rule.type === "none" ? "muted" : "task-package-cell-main"}>{dueRuleLabel(item.due_rule, item.recurrence, t)}</span>
                {late ? <span className="task-package-cell-sub task-package-cell-warning">{t("dueBeforeCreationShort")}</span> : null}
              </td>
              <td>
                <div className="task-package-row-actions">
                  {readOnly ? null : orderMode ? (
                    <ReorderButtons itemKey={`task-package-item-${item.id}`} name={item.task} index={index} count={pkg.items.length} onMove={actions.onMoveItem} />
                  ) : (
                    <>
                      <button
                        type="button"
                        className="button-icon-soft button-icon-soft-sm"
                        aria-label={t("editItemLabel", { task: item.task })}
                        title={t("editItemLabel", { task: item.task })}
                        onClick={() => actions.onEditItem(item)}
                      >
                        <ActionIcon name="edit" />
                      </button>
                      <button
                        type="button"
                        className="button-icon-soft button-icon-soft-sm button-icon-soft-danger"
                        aria-label={t("removeItemLabel", { task: item.task })}
                        title={t("removeItemLabel", { task: item.task })}
                        onClick={() => actions.onDeleteItem(item)}
                      >
                        <ActionIcon name="delete" />
                      </button>
                    </>
                  )}
                </div>
              </td>
            </tr>
          );
        })}
      </DataTable>
    </section>
  );
}
