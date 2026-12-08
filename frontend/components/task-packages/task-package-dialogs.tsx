"use client";

import { showsCycleChoice } from "@/lib/cycles/primary";
import { FormEvent, useEffect, useId, useState } from "react";
import Link from "next/link";
import { useTranslations } from "next-intl";

import { Badge } from "@/components/ui/badge";
import { LoadState } from "@/components/ui/load-state";
import { DataTable } from "@/components/ui/data-table";
import { Modal, ModalSaveForm } from "@/components/ui/modal";
import { SegmentedControl } from "@/components/ui/segmented-control";
import { StatusBanner } from "@/components/ui/status-banner";
import { Switch } from "@/components/ui/switch";
import { TagInput } from "@/components/ui/tag-input";
import { formatCycleName } from "@/lib/utils/cycle";
import { formatDate } from "@/lib/utils/format";
import type {
  CycleConfigSummary,
  TaskPackage,
  TaskPackageEventTag,
  TaskPackagePreview,
  TaskPackageRemovalImpact,
  TaskPackageTodoDeleteMode,
} from "@/types/api";
import { currentCycleYear, cycleStartDate, previewDate, quotedTags, splitTags } from "@/components/task-packages/task-package-labels";

// ── Paket anlegen / bearbeiten ─────────────────────────────────────────────

export type PackageForm = { name: string; description: string; isActive: boolean };

/** Vorlage «pro Termin»: einmal fragen, für welche Termine (Termin-Tags, kommagetrennt). */
export type StarterEventTagField = { value: string; onChange: (value: string) => void; eventTags: TaskPackageEventTag[] };

function StarterEventTagInput({ field }: { field: StarterEventTagField }) {
  const t = useTranslations("taskPackages");
  const selected = splitTags(field.value);
  const counts = new Map(field.eventTags.map((info) => [info.tag, info.event_count]));
  const unknown = selected.filter((tag) => !counts.get(tag));
  const matching = selected.reduce((sum, tag) => sum + (counts.get(tag) ?? 0), 0);
  return (
    <div className="field-stack">
      <span className="field-label" id="task-package-starter-tags">{t("starterEventTagLabel")}</span>
      <div className="task-package-event-tags" aria-labelledby="task-package-starter-tags">
        <TagInput
          value={field.value}
          onChange={field.onChange}
          suggestions={field.eventTags.map((info) => info.tag)}
          offerCreate
          placeholder={selected.length ? t("eventTagAdd") : t("eventTagPlaceholder")}
          alwaysShowPlaceholder
        />
      </div>
      {selected.length === 0 ? (
        <span className="field-help">{t("starterEventTagHelp")}</span>
      ) : (
        <span className="field-help">{t("eventTagsMatch", { count: matching, tags: selected.length })}</span>
      )}
      {unknown.length ? (
        <span className="task-package-field-warning" role="status">
          {t("eventTagsUnknown", { count: unknown.length, tags: quotedTags(unknown, t) })}
        </span>
      ) : null}
      <span className="field-help">{t("starterEventTagNote")}</span>
    </div>
  );
}

export function PackageDialog({
  open,
  editing,
  form,
  onChange,
  nameTaken,
  starterItemCount,
  starterEventTag = null,
  busy,
  onClose,
  onSubmit,
}: {
  open: boolean;
  editing: boolean;
  form: PackageForm;
  onChange: (form: PackageForm) => void;
  nameTaken: boolean;
  /** Anzahl Aufgaben, die eine gewählte Vorlage mit anlegt */
  starterItemCount: number;
  /** nur bei einer Vorlage «pro Termin» */
  starterEventTag?: StarterEventTagField | null;
  busy: boolean;
  onClose: () => void;
  onSubmit: (event: FormEvent) => void;
}) {
  const t = useTranslations("taskPackages");
  const tCommon = useTranslations("common");
  const nameErrorId = useId();
  return (
    <Modal open={open} title={editing ? t("editTitle") : t("createTitle")} onClose={onClose}>
      <ModalSaveForm className="grid" onSubmit={onSubmit}>
        {nameTaken ? <StatusBanner tone="error" message={t("errors.name_taken")} /> : null}
        <label className="field-stack">
          <span className="field-label">{t("nameLabel")}</span>
          <input
            value={form.name}
            onChange={(event) => onChange({ ...form, name: event.target.value })}
            placeholder={t("namePlaceholder")}
            aria-invalid={nameTaken || undefined}
            aria-describedby={nameTaken ? nameErrorId : undefined}
            required
            autoFocus
          />
          {nameTaken ? <span id={nameErrorId} className="field-error">{t("nameTakenHelp")}</span> : null}
        </label>
        <label className="field-stack">
          <span className="field-label">{t("descriptionLabel")}</span>
          <textarea rows={3} value={form.description} placeholder={t("descriptionPlaceholder")} onChange={(event) => onChange({ ...form, description: event.target.value })} />
        </label>
        {starterEventTag ? <StarterEventTagInput field={starterEventTag} /> : null}
        <Switch checked={form.isActive} onChange={(isActive) => onChange({ ...form, isActive })} label={t("activeLabel")} help={t("activeHelp")} />
        <div className="modal-actions task-package-modal-actions">
          <span className="task-package-modal-note">
            {editing ? null : starterItemCount ? t("starterNote", { count: starterItemCount }) : t("createNote")}
          </span>
          <button type="button" className="button-ghost" onClick={onClose}>
            {tCommon("cancel")}
          </button>
          <button type="submit" className="button-primary" disabled={busy || !form.name.trim() || (starterEventTag ? splitTags(starterEventTag.value).length === 0 : false)}>
            {editing ? tCommon("save") : t("create")}
          </button>
        </div>
      </ModalSaveForm>
    </Modal>
  );
}

// ── Zyklus zuweisen ────────────────────────────────────────────────────────

export type CycleForm = { cycleConfigId: string | null; start: "current" | "next" };

function nextCycleDate(config: CycleConfigSummary): string {
  return cycleStartDate(config, currentCycleYear(config) + 1);
}

export function AssignCycleDialog({
  pkg,
  available,
  form,
  onChange,
  busy,
  onClose,
  onSubmit,
}: {
  pkg: TaskPackage | null;
  available: CycleConfigSummary[];
  form: CycleForm;
  onChange: (form: CycleForm) => void;
  busy: boolean;
  onClose: () => void;
  onSubmit: (event: FormEvent) => void;
}) {
  const t = useTranslations("taskPackages");
  const tCommon = useTranslations("common");
  const config = available.find((candidate) => candidate.id === form.cycleConfigId) ?? null;
  const current = config ? currentCycleYear(config) : null;
  const itemCount = pkg?.items.length ?? 0;
  return (
    <Modal open={pkg !== null} title={t("assignTitle", { name: pkg?.name ?? "" })} onClose={onClose}>
      {available.length === 0 ? (
        <div className="grid">
          <StatusBanner tone="warning" message={t("noCycleConfigs")} />
          <div className="modal-actions">
            <button type="button" className="button-ghost" onClick={onClose}>
              {tCommon("cancel")}
            </button>
            <Link className="button-primary" href="/cycles">
              {t("setupCycles")}
            </Link>
          </div>
        </div>
      ) : (
        <ModalSaveForm className="grid" onSubmit={onSubmit}>
          {/* Auswahl nur bei mehr als einem freien Jahreszyklus (1.11); sonst gilt still der einzige */}
          {showsCycleChoice(available) ? (
          <fieldset className="task-package-fieldset">
            <legend className="field-label">{t("cycleLabel")}</legend>
            <div className="task-package-radio-grid">
              {available.map((candidate) => (
                <label key={candidate.id} className="field-radio-option">
                  <input type="radio" name="task-package-cycle" checked={candidate.id === form.cycleConfigId} onChange={() => onChange({ ...form, cycleConfigId: candidate.id })} />
                  <span>
                    <strong>{candidate.name}</strong>
                    <span className="field-help task-package-option-help">
                      {t("cycleStartsOn", { date: formatDate(cycleStartDate(candidate, currentCycleYear(candidate))).slice(0, 6) })}
                    </span>
                  </span>
                </label>
              ))}
            </div>
          </fieldset>
          ) : null}
          {config && current !== null ? (
            <fieldset className="task-package-fieldset">
              <legend className="field-label">{t("startLabel")}</legend>
              <div className="task-package-radio-grid">
                <label className="field-radio-option">
                  <input type="radio" name="task-package-start" checked={form.start === "current"} onChange={() => onChange({ ...form, start: "current" })} />
                  <span>
                    <strong>{formatCycleName(config.name_pattern, current)}</strong> <Badge variant="info">{t("cycleCurrentBadge")}</Badge>
                    <span className="field-help task-package-option-help">
                      {pkg?.is_active ? t("startCurrentHelp", { count: itemCount }) : t("startCurrentPausedHelp")}
                    </span>
                  </span>
                </label>
                <label className="field-radio-option">
                  <input type="radio" name="task-package-start" checked={form.start === "next"} onChange={() => onChange({ ...form, start: "next" })} />
                  <span>
                    <strong>{formatCycleName(config.name_pattern, current + 1)}</strong> <Badge variant="neutral">{t("cycleNextBadge")}</Badge>
                    <span className="field-help task-package-option-help">{t("startNextHelp", { date: formatDate(nextCycleDate(config)) })}</span>
                  </span>
                </label>
              </div>
            </fieldset>
          ) : null}
          <div className="modal-actions task-package-modal-actions">
            <span className="task-package-modal-note">{t("assignHelp")}</span>
            <button type="button" className="button-ghost" onClick={onClose}>
              {tCommon("cancel")}
            </button>
            <button type="submit" className="button-primary" disabled={busy || !form.cycleConfigId}>
              {t("assignConfirm")}
            </button>
          </div>
        </ModalSaveForm>
      )}
    </Modal>
  );
}

// ── Paket löschen / Zuweisung entfernen ────────────────────────────────────

export type RemovalTarget =
  | { kind: "package"; pkg: TaskPackage }
  | { kind: "cycle"; pkg: TaskPackage; cycleId: string; cycleName: string };

const DELETE_MODES: TaskPackageTodoDeleteMode[] = ["all", "future", "none"];

export function RemovalDialog({
  target,
  impact,
  mode,
  onModeChange,
  busy,
  onClose,
  onSubmit,
}: {
  target: RemovalTarget | null;
  /** null = wird geladen */
  impact: TaskPackageRemovalImpact | null;
  mode: TaskPackageTodoDeleteMode;
  onModeChange: (mode: TaskPackageTodoDeleteMode) => void;
  busy: boolean;
  onClose: () => void;
  onSubmit: (event: FormEvent) => void;
}) {
  const t = useTranslations("taskPackages");
  const tCommon = useTranslations("common");
  const total = impact ? impact.all.deleted + impact.all.kept : 0;
  const title = target?.kind === "cycle" ? t("unassignTitle", { cycle: target.cycleName }) : t("deleteTitle", { name: target?.pkg.name ?? "" });
  const confirmLabel = target?.kind === "cycle" ? t("unassignConfirm") : t("deleteConfirm");
  return (
    <Modal open={target !== null} title={title} onClose={onClose}>
      <ModalSaveForm className="grid" onSubmit={onSubmit}>
        {impact === null ? (
          <p className="muted">{t("previewLoading")}</p>
        ) : total === 0 ? (
          <p>{target?.kind === "cycle" ? t("unassignNoTodos") : t("deleteNoTodos", { count: target?.pkg.items.length ?? 0 })}</p>
        ) : (
          <fieldset className="task-package-fieldset">
            <legend>{t("removalQuestionCount", { count: total })}</legend>
            <div className="task-package-mode-list">
              {DELETE_MODES.map((candidate) => (
                <label key={candidate} className="field-radio-option">
                  <input type="radio" name="task-package-removal" value={candidate} checked={mode === candidate} onChange={() => onModeChange(candidate)} />
                  <span>
                    <strong>{t(`removalMode.${candidate}`)}</strong>
                    {candidate === "future" ? <> <Badge variant="info">{t("recommended")}</Badge></> : null}
                    <span className="field-help task-package-option-help">{t(`removalModeHelp.${candidate}`)}</span>
                  </span>
                </label>
              ))}
            </div>
          </fieldset>
        )}
        <div className="modal-actions task-package-modal-actions">
          <span className="task-package-modal-note" aria-live="polite">
            {impact && total > 0 ? t("removalCounts", { deleted: impact[mode].deleted, kept: impact[mode].kept }) : null}
          </span>
          <button type="button" className="button-ghost" onClick={onClose}>
            {tCommon("cancel")}
          </button>
          <button type="submit" className="button-danger" disabled={busy || impact === null}>
            {confirmLabel}
          </button>
        </div>
      </ModalSaveForm>
    </Modal>
  );
}

// ── Vorschau ───────────────────────────────────────────────────────────────

export function PreviewDialog({
  pkg,
  cyclesById,
  readOnly,
  busy,
  load,
  onAssign,
  onSync,
  onClose,
}: {
  pkg: TaskPackage | null;
  cyclesById: Map<string, CycleConfigSummary>;
  readOnly: boolean;
  busy: boolean;
  load: (pkg: TaskPackage, cycleId: string, year: number) => Promise<TaskPackagePreview | null>;
  onAssign: (pkg: TaskPackage) => void;
  onSync: (pkg: TaskPackage) => Promise<boolean>;
  onClose: () => void;
}) {
  const t = useTranslations("taskPackages");
  const [cycleId, setCycleId] = useState<string | null>(null);
  const [yearMode, setYearMode] = useState<"current" | "next">("current");
  const [preview, setPreview] = useState<TaskPackagePreview | null>(null);
  const [reloadKey, setReloadKey] = useState(0);
  const [previewFailed, setPreviewFailed] = useState(false);

  useEffect(() => {
    setCycleId(pkg?.cycles[0]?.cycle_config_id ?? null);
    setYearMode("current");
    // eslint-disable-next-line react-hooks/exhaustive-deps -- nur beim Öffnen eines anderen Pakets zurücksetzen
  }, [pkg?.id]);

  const cycle = pkg?.cycles.find((candidate) => candidate.cycle_config_id === cycleId) ?? null;
  const year = cycle ? cycle.current_cycle_year + (yearMode === "next" ? 1 : 0) : null;

  useEffect(() => {
    if (!pkg || !cycle || year === null) return;
    let cancelled = false;
    setPreview(null);
    setPreviewFailed(false);
    void load(pkg, cycle.cycle_config_id, year).then((result) => {
      if (cancelled) return;
      setPreview(result);
      // null = Laden gescheitert (Fehler-Toast kommt aus run): «Erneut laden» statt endlos laden
      setPreviewFailed(result === null);
    });
    return () => {
      cancelled = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps -- neu laden bei Paket/Zyklus/Jahr
  }, [pkg?.id, cycle?.cycle_config_id, year, reloadKey]);

  const config = cycleId ? cyclesById.get(cycleId) : undefined;
  const entries = preview?.entries ?? [];
  const existing = entries.filter((entry) => entry.exists).length;
  const scheduled = entries.filter((entry) => !entry.exists && entry.scheduled).length;
  const fresh = entries.length - existing - scheduled;
  const canSync = !!pkg && pkg.is_active && !readOnly && yearMode === "current";
  const showNewHelp = preview !== null && fresh > 0 && canSync;

  return (
    <Modal open={pkg !== null} title={t("previewTitle", { name: pkg?.name ?? "" })} onClose={onClose} size="wide">
      {pkg && pkg.cycles.length === 0 ? (
        <div className="grid">
          <StatusBanner tone="warning" message={t("noCycles")} />
          {!readOnly ? (
            <div className="modal-actions">
              <button type="button" className="button-primary" onClick={() => onAssign(pkg)}>
                {t("assignCycle")}
              </button>
            </div>
          ) : null}
        </div>
      ) : pkg && cycle && config ? (
        <div className="grid">
          <div className="task-package-preview-controls">
            {pkg.cycles.length > 1 ? (
              <div className="field-stack">
                <span className="field-label" id="task-package-preview-cycle">{t("cycleLabel")}</span>
                <SegmentedControl
                  aria-labelledby="task-package-preview-cycle"
                  value={cycle.cycle_config_id}
                  onChange={setCycleId}
                  options={pkg.cycles.map((candidate) => ({ value: candidate.cycle_config_id, label: candidate.cycle_config_name }))}
                />
              </div>
            ) : null}
            <div className="field-stack">
              <span className="field-label" id="task-package-preview-year">{t("previewYearLabel")}</span>
              <SegmentedControl
                aria-labelledby="task-package-preview-year"
                value={yearMode}
                onChange={setYearMode}
                options={[
                  { value: "current", label: t("startCurrentShort", { label: formatCycleName(config.name_pattern, cycle.current_cycle_year) }) },
                  { value: "next", label: t("startNext", { label: formatCycleName(config.name_pattern, cycle.current_cycle_year + 1) }) },
                ]}
              />
            </div>
          </div>
          <dl className="task-package-kpis" aria-live="polite">
            <div>
              <dt>{t("kpiTotal")}</dt>
              <dd>{preview ? entries.length : "–"}</dd>
            </div>
            <div>
              <dt>{t("statusExists")}</dt>
              <dd>{preview ? existing : "–"}</dd>
            </div>
            <div>
              <dt>{t("kpiScheduled")}</dt>
              <dd>{preview ? scheduled : "–"}</dd>
            </div>
            <div>
              <dt>{t("statusNew")}</dt>
              <dd>{preview ? fresh : "–"}</dd>
              {showNewHelp ? <span className="field-help">{t("kpiNewHelp")}</span> : null}
            </div>
          </dl>
          <DataTable
            columns={[
              { key: "date", label: t("colDate"), numeric: true },
              { key: "task", label: t("colTask") },
              { key: "due", label: t("colDue"), numeric: true },
              { key: "status", label: t("colStatus") },
            ]}
            emptyMessage={preview ? t("previewEmpty") : <LoadState failed={previewFailed} onRetry={() => setReloadKey((value) => value + 1)} loadingLabel={t("previewLoading")} />}
          >
            {entries.map((entry) => (
              <tr key={`${entry.item_id}-${entry.occurrence_key}`}>
                <td className="muted num">{previewDate(entry.occurrence_date)}</td>
                <td>
                  <span className="task-package-cell-main">{entry.task}</span>
                  <span className="task-package-cell-sub">{entry.assignee_names.length ? entry.assignee_names.join(", ") : t("responsibleNone")}</span>
                </td>
                <td className={entry.due_date ? "num" : "num muted"}>{previewDate(entry.due_date)}</td>
                <td>
                  {entry.exists ? (
                    <Badge variant="success">{t("statusExists")}</Badge>
                  ) : entry.scheduled && entry.create_date ? (
                    <Badge variant="info">{t("statusScheduled", { date: previewDate(entry.create_date) })}</Badge>
                  ) : (
                    <Badge variant="neutral">{t("statusNew")}</Badge>
                  )}
                </td>
              </tr>
            ))}
          </DataTable>
          <p className="field-help">{t("previewHelp")}</p>
          {canSync ? (
            <div className="modal-actions">
              <button
                type="button"
                className="button-primary"
                disabled={busy}
                onClick={async () => {
                  if (await onSync(pkg)) setReloadKey((value) => value + 1);
                }}
              >
                {t("actionSync")}
              </button>
            </div>
          ) : null}
        </div>
      ) : null}
    </Modal>
  );
}
