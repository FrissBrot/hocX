"use client";

import { useState } from "react";
import { useLocale, useTranslations } from "next-intl";
import { useConfirm } from "@/contexts/confirm-context";
import { useToast } from "@/contexts/toast-context";
import { ActionIcon } from "@/components/ui/action-icons";
import { Badge } from "@/components/ui/badge";
import {
  CyclePresetPicker,
  cyclePresetBody,
  cyclePresetValid,
  cyclePresetValue,
  type CyclePresetValue,
} from "@/components/cycles/cycle-preset-picker";
import { HelpPopover } from "@/components/ui/help-popover";
import { ApiError, browserApiFetch } from "@/lib/api/client";
import { CycleConfigSummary } from "@/types/api";
import { formatCycleName } from "@/lib/utils/cycle";

type CycleConfigForm = {
  name: string;
  reset_month: string;
  reset_day: string;
  name_pattern: string;
};

const emptyForm: CycleConfigForm = {
  name: "",
  reset_month: "7",
  reset_day: "31",
  name_pattern: "",
};

/** Hauptzyklus zuerst, dann nach Name (wie GET /api/cycle-configs). */
export function sortCycleConfigs(configs: CycleConfigSummary[]): CycleConfigSummary[] {
  return [...configs].sort((a, b) => Number(Boolean(b.is_primary)) - Number(Boolean(a.is_primary)) || a.name.localeCompare(b.name));
}

function apiErrorCode(err: unknown): string | null {
  if (!(err instanceof ApiError) || !err.detail || typeof err.detail !== "object") return null;
  const code = (err.detail as { code?: unknown }).code;
  return typeof code === "string" ? code : null;
}

function currentCycleYear(resetMonth: number): number {
  const today = new Date();
  return today.getMonth() + 1 > resetMonth ? today.getFullYear() : today.getFullYear() - 1;
}

function cyclePreview(form: CycleConfigForm): string {
  const year = currentCycleYear(Number(form.reset_month));
  return form.name_pattern ? formatCycleName(form.name_pattern, year) : `${year}/${year + 1}`;
}

function resetLabel(day: string, month: string, locale: string): string {
  const m = Number(month);
  const monthName = new Intl.DateTimeFormat(`${locale}-CH`, { month: "short" }).format(new Date(2000, (m - 1) % 12, 1));
  return `${day}. ${monthName}`;
}

function CycleForm({
  form,
  setForm,
  onSubmit,
  submitLabel,
  error,
  saving,
  onCancel,
}: {
  form: CycleConfigForm;
  setForm: (f: CycleConfigForm) => void;
  onSubmit: (e: React.FormEvent) => Promise<void>;
  submitLabel: string;
  error: string | null;
  saving: boolean;
  onCancel?: () => void;
}) {
  const t = useTranslations("cycles");
  const tCommon = useTranslations("common");
  return (
    <form onSubmit={(e) => void onSubmit(e)}>
      <div className="grid">
        <label className="field-stack">
          <span className="field-label">{t("nameLabel")}</span>
          <input
            required
            value={form.name}
            onChange={(e) => setForm({ ...form, name: e.target.value })}
            placeholder={t("namePlaceholder")}
          />
          <span className="field-help">{t("nameHelp")}</span>
        </label>

        <div className="two-col" style={{ gridTemplateColumns: "1fr 1fr" }}>
          <label className="field-stack">
            <span className="field-label">{t("resetMonthLabel")}</span>
            <input
              type="number"
              min={1}
              max={12}
              required
              value={form.reset_month}
              onChange={(e) => setForm({ ...form, reset_month: e.target.value })}
            />
          </label>
          <label className="field-stack">
            <span className="field-label">{t("resetDayLabel")}</span>
            <input
              type="number"
              min={1}
              max={31}
              required
              value={form.reset_day}
              onChange={(e) => setForm({ ...form, reset_day: e.target.value })}
            />
          </label>
        </div>
        <p className="field-help" style={{ marginTop: "calc(-1 * var(--space-2))" }}>
          {t("resetHelp")}{" "}
          <HelpPopover topic={t("resetLabelHelpTopic")} docs={{ page: "zyklen", anchor: "stichtag" }}>
            {t("resetReassignHelp")}
          </HelpPopover>
        </p>

        <label className="field-stack">
          <span className="field-label">{t("patternLabel")}</span>
          <input
            value={form.name_pattern}
            onChange={(e) => setForm({ ...form, name_pattern: e.target.value })}
            placeholder={t("patternPlaceholder")}
          />
          <span className="field-help">
            <code style={{ fontSize: "0.82em" }}>[cy]</code> {t("patternHelpCy")}{" "}{/* i18n-ok: literales Muster-Platzhaltersyntax, keine Prosa */}
            <code style={{ fontSize: "0.82em" }}>[cy_end]</code> {t("patternHelpCyEnd")}{/* i18n-ok: literales Muster-Platzhaltersyntax, keine Prosa */}
            &nbsp;{t("patternHelpPreviewLabel")} <strong>{cyclePreview(form)}</strong>
          </span>
        </label>

        {error && <div className="form-error-banner">{error}</div>}

        <div
          style={{
            display: "flex",
            alignItems: "center",
            justifyContent: "flex-end",
            gap: "var(--space-3)",
            paddingTop: "var(--space-1)",
          }}
        >
          {onCancel && (
            <button type="button" className="button-ghost" onClick={onCancel}>
              {tCommon("cancel")}
            </button>
          )}
          <button type="submit" className="button-secondary" disabled={saving}>
            {saving ? t("saving") : submitLabel}
          </button>
        </div>
      </div>
    </form>
  );
}


/** Neuer Jahreszyklus: Vorlage wählen, Name und Namensmuster anpassen, optional als Hauptzyklus. */
function CreateCycleForm({
  value,
  setValue,
  makePrimary,
  setMakePrimary,
  showPrimaryOption,
  onSubmit,
  error,
  saving,
  onCancel,
}: {
  value: CyclePresetValue;
  setValue: (value: CyclePresetValue) => void;
  makePrimary: boolean;
  setMakePrimary: (value: boolean) => void;
  showPrimaryOption: boolean;
  onSubmit: (e: React.FormEvent) => Promise<void>;
  error: string | null;
  saving: boolean;
  onCancel: () => void;
}) {
  const t = useTranslations("cycles");
  const tCommon = useTranslations("common");
  const preview = cyclePreview({
    name: value.name,
    reset_month: String(value.resetMonth),
    reset_day: String(value.resetDay),
    name_pattern: value.namePattern,
  });
  return (
    <form className="grid" onSubmit={(e) => void onSubmit(e)}>
      <CyclePresetPicker value={value} onChange={setValue} />
      <div className="two-col">
        <label className="field-stack">
          <span className="field-label">{t("nameLabel")}</span>
          <input required value={value.name} onChange={(e) => setValue({ ...value, name: e.target.value })} placeholder={t("namePlaceholder")} />
          <span className="field-help">{t("nameHelp")}</span>
        </label>
        <label className="field-stack">
          <span className="field-label">{t("patternLabel")}</span>
          <input value={value.namePattern} onChange={(e) => setValue({ ...value, namePattern: e.target.value })} placeholder={t("patternPlaceholder")} />
          <span className="field-help">
            {t("patternHelpPreviewLabel")} <strong>{preview}</strong>
          </span>
        </label>
      </div>
      {showPrimaryOption ? (
        <label className="checkbox-row">
          <input type="checkbox" checked={makePrimary} onChange={(e) => setMakePrimary(e.target.checked)} />
          <span>{t("primary.createOption")}</span>
        </label>
      ) : (
        <p className="field-help">{t("primary.firstIsPrimary")}</p>
      )}
      {error && <div className="form-error-banner">{error}</div>}
      <div className="cycle-form-actions">
        <button type="button" className="button-ghost" onClick={onCancel}>
          {tCommon("cancel")}
        </button>
        <button type="submit" className="button-secondary" disabled={saving || !cyclePresetValid(value)}>
          {saving ? t("saving") : t("createCycle")}
        </button>
      </div>
    </form>
  );
}

export type CycleDeleteImpact = {
  table_snapshot_count: number;
  task_package_count: number;
  album_count: number;
  album_photo_count: number;
  /** Geschäftsjahre der Finanzen am Zyklus (1.13): dann nicht löschbar. */
  fiscal_year_count?: number;
};

type CycleTFunc = (key: string, values?: Record<string, string | number | Date>) => string;

/** Text der Löschrückfrage: Grundsatz plus, was mit dem Zyklus wegfällt (Fotos bleiben). */
export function cycleDeleteMessage(t: CycleTFunc, impact: CycleDeleteImpact | null): string {
  const parts = [t("deleteConfirm")];
  if (impact === null) {
    parts.push(t("deleteImpactUnknown"));
  } else if (impact.table_snapshot_count + impact.task_package_count + impact.album_count > 0) {
    parts.push(
      t("deleteImpact", {
        snapshots: impact.table_snapshot_count,
        packages: impact.task_package_count,
        albums: impact.album_count,
        photos: impact.album_photo_count,
      })
    );
  }
  return parts.join(" ");
}

export function CycleConfigManager({ initialConfigs }: { initialConfigs: CycleConfigSummary[] }) {
  const t = useTranslations("cycles");
  const tCommon = useTranslations("common");
  const locale = useLocale();
  const confirm = useConfirm();
  const showToast = useToast();
  const [configs, setConfigs] = useState(() => sortCycleConfigs(initialConfigs));
  const [showCreate, setShowCreate] = useState(false);
  const [createValue, setCreateValue] = useState<CyclePresetValue>(() => cyclePresetValue("calendar", t));
  const [makePrimary, setMakePrimary] = useState(false);
  const [editId, setEditId] = useState<string | null>(null);
  const [editForm, setEditForm] = useState<CycleConfigForm>(emptyForm);
  const [saving, setSaving] = useState(false);
  const [createError, setCreateError] = useState<string | null>(null);
  const [editError, setEditError] = useState<string | null>(null);
  const [deleteError, setDeleteError] = useState<string | null>(null);

  function openEdit(cfg: CycleConfigSummary) {
    setEditId(cfg.id);
    setEditForm({
      name: cfg.name,
      reset_month: String(cfg.reset_month),
      reset_day: String(cfg.reset_day),
      name_pattern: cfg.name_pattern ?? "",
    });
    setEditError(null);
    setShowCreate(false);
  }

  function cancelEdit() {
    setEditId(null);
    setEditError(null);
  }

  async function handleCreate(e: React.FormEvent) {
    e.preventDefault();
    setSaving(true);
    setCreateError(null);
    try {
      const created = await browserApiFetch<CycleConfigSummary>("/api/cycle-configs", {
        method: "POST",
        body: JSON.stringify(cyclePresetBody(createValue, { isPrimary: makePrimary })),
      });
      setConfigs((prev) =>
        sortCycleConfigs([...prev.map((c) => (created.is_primary ? { ...c, is_primary: false } : c)), created])
      );
      setCreateValue(cyclePresetValue("calendar", t));
      setMakePrimary(false);
      setShowCreate(false);
    } catch (err: unknown) {
      setCreateError(err instanceof Error ? err.message : t("createFailed"));
    } finally {
      setSaving(false);
    }
  }

  async function handleMakePrimary(id: string) {
    setDeleteError(null);
    try {
      const updated = await browserApiFetch<CycleConfigSummary>(`/api/cycle-configs/${id}/primary`, { method: "POST" });
      setConfigs((prev) => sortCycleConfigs(prev.map((c) => (c.id === id ? updated : { ...c, is_primary: false }))));
      showToast(t("primary.changed", { name: updated.name }), "success");
    } catch (err: unknown) {
      showToast(err instanceof Error ? err.message : t("saveFailed"), "error");
    }
  }

  async function handleSave(e: React.FormEvent) {
    e.preventDefault();
    if (editId === null) return;
    setSaving(true);
    setEditError(null);
    try {
      const updated = await browserApiFetch<CycleConfigSummary>(`/api/cycle-configs/${editId}`, {
        method: "PUT",
        body: JSON.stringify({
          name: editForm.name.trim(),
          reset_month: Number(editForm.reset_month),
          reset_day: Number(editForm.reset_day),
          name_pattern: editForm.name_pattern.trim() || null,
        }),
      });
      setConfigs((prev) =>
        sortCycleConfigs(prev.map((c) => (c.id === editId ? updated : c)))
      );
      setEditId(null);
    } catch (err: unknown) {
      setEditError(err instanceof Error ? err.message : t("saveFailed"));
    } finally {
      setSaving(false);
    }
  }

  async function handleDelete(id: string) {
    // Der Hauptzyklus bleibt, solange es andere gibt: zuerst einen anderen markieren (0511)
    const target = configs.find((c) => c.id === id);
    if (target?.is_primary && configs.length > 1) {
      setDeleteError(t("primary.deleteBlocked"));
      return;
    }
    // Was per Kaskade mitgeht, vorher nennen (Fachentscheid 2026-11-25, wie beim Termin)
    let impact: CycleDeleteImpact | null = null;
    try {
      impact = await browserApiFetch<CycleDeleteImpact>(`/api/cycle-configs/${id}/delete-impact`);
    } catch {
      impact = null;
    }
    // Geschäftsjahre der Finanzen hängen fest am Zyklus (1.13): gar nicht erst nachfragen
    if (impact && (impact.fiscal_year_count ?? 0) > 0) {
      setDeleteError(t("deleteFiscalYears"));
      return;
    }
    if (
      !(await confirm({
        message: cycleDeleteMessage(t, impact),
        tone: "danger",
        confirmLabel: tCommon("delete")
      }))
    )
      return;
    setDeleteError(null);
    try {
      await browserApiFetch(`/api/cycle-configs/${id}`, { method: "DELETE" });
      setConfigs((prev) => prev.filter((c) => c.id !== id));
      if (editId === id) setEditId(null);
    } catch (err: unknown) {
      setDeleteError(
        apiErrorCode(err) === "primary_cycle"
          ? t("primary.deleteBlocked")
          : apiErrorCode(err) === "fiscal_years"
          ? t("deleteFiscalYears")
          : err instanceof ApiError && err.status === 409
          ? t("deleteInUse")
          : err instanceof Error
            ? err.message
            : t("deleteFailedGeneric")
      );
    }
  }

  return (
    <div className="grid">
      <div className="page-header">
        <div>
          <h1 className="page-title">{t("pageTitle")}</h1>
          <p className="muted">{t("pageDescription")}</p>
        </div>
        {!showCreate && editId === null ? (
          <button
            type="button"
            className="button-primary"
            onClick={() => {
              setShowCreate(true);
              setCreateError(null);
            }}
          >
            {t("newCycle")}
          </button>
        ) : null}
      </div>

      {/* Create form */}
      {showCreate && (
        <div className="card">
          <div className="eyebrow">{t("newCycleEyebrow")}</div>
          <CreateCycleForm
            value={createValue}
            setValue={setCreateValue}
            makePrimary={makePrimary}
            setMakePrimary={setMakePrimary}
            showPrimaryOption={configs.length > 0}
            onSubmit={handleCreate}
            error={createError}
            saving={saving}
            onCancel={() => {
              setShowCreate(false);
              setCreateError(null);
            }}
          />
        </div>
      )}

      {/* Delete error banner */}
      {deleteError && <div className="form-error-banner">{deleteError}</div>}

      {/* Config list */}
      {configs.length === 0 && !showCreate ? (
        <div
          style={{
            padding: "var(--space-6) var(--space-5)",
            borderRadius: "var(--radius-xl)",
            border: "1px dashed var(--border)",
            color: "var(--muted)",
            textAlign: "center",
          }}
        >
          {t("noCycles")}
        </div>
      ) : (
        <div className="responsibility-list">
          {configs.map((cfg) => (
            <div key={cfg.id} className="responsibility-card">
              {editId === cfg.id ? (
                <>
                  <div className="eyebrow">{t("editCycleEyebrow")}</div>
                  <CycleForm
                    form={editForm}
                    setForm={setEditForm}
                    onSubmit={handleSave}
                    submitLabel={tCommon("save")}
                    error={editError}
                    saving={saving}
                    onCancel={cancelEdit}
                  />
                </>
              ) : (
                <div className="responsibility-card-head">
                  <div style={{ display: "grid", gap: "var(--space-1)" }}>
                    <div className="cycle-card-title">
                      <strong>{cfg.name}</strong>
                      {cfg.is_primary ? <Badge variant="info">{t("primary.badge")}</Badge> : null}
                    </div>
                    <div
                      style={{
                        display: "flex",
                        alignItems: "center",
                        gap: "var(--space-2)",
                        flexWrap: "wrap",
                        fontSize: "var(--text-sm)",
                        color: "var(--muted)",
                      }}
                    >
                      <span>{t("resetLabel", { date: resetLabel(String(cfg.reset_day), String(cfg.reset_month), locale) })}</span>
                      <span style={{ opacity: 0.4 }}>·</span>
                      <span>
                        {t("currentLabel")}{" "}
                        <strong style={{ color: "var(--text)", fontWeight: 600 }}>
                          {/* Was hardcoded getFullYear() - 1 regardless of reset_month/day
                              (audit finding, 2026-08-25) - showed the wrong, previous cycle
                              year for the whole second half of the year under the default
                              reset (31 July). Mirrors cyclePreview's reset_month-aware
                              computation instead. */}
                          {formatCycleName(cfg.name_pattern, currentCycleYear(Number(cfg.reset_month)))}
                        </strong>
                      </span>
                      {cfg.name_pattern && (
                        <>
                          <span style={{ opacity: 0.4 }}>·</span>
                          <code
                            style={{
                              fontSize: "0.78em",
                              padding: "1px var(--space-2)",
                              borderRadius: "var(--radius-sm)",
                              background: "color-mix(in srgb, var(--muted) 12%, transparent 88%)",
                              border: "1px solid color-mix(in srgb, var(--muted) 18%, transparent 82%)",
                            }}
                          >
                            {cfg.name_pattern}
                          </code>
                        </>
                      )}
                    </div>
                  </div>
                  <div className="responsibility-card-actions">
                    {!cfg.is_primary && configs.length > 1 ? (
                      <button type="button" className="button-ghost" onClick={() => void handleMakePrimary(cfg.id)}>
                        {t("primary.makePrimary")}
                      </button>
                    ) : null}
                    <button type="button" className="button-ghost" onClick={() => openEdit(cfg)}>
                      {t("editButton")}
                    </button>
                    <button
                      type="button"
                      className="button-ghost button-icon button-icon-danger"
                      title={tCommon("delete")}
                      aria-label={tCommon("delete")}
                      onClick={() => void handleDelete(cfg.id)}
                    >
                      <ActionIcon name="delete" />
                    </button>
                  </div>
                </div>
              )}
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
