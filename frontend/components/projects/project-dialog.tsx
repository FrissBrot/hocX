"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import { useTranslations } from "next-intl";

import { DateInput } from "@/components/ui/date-input";
import { KeywordInput } from "@/components/ui/keyword-input";
import { LockedField } from "@/components/ui/locked-field";
import { Modal } from "@/components/ui/modal";
import { SearchableSelect } from "@/components/ui/searchable-select";
import { SegmentedControl, useRadioGroupKeys } from "@/components/ui/segmented-control";
import { Select } from "@/components/ui/select";
import { StatusBanner } from "@/components/ui/status-banner";
import { useToast } from "@/contexts/toast-context";
import { ApiError, browserApiFetch } from "@/lib/api/client";
import { apiErrorMessage } from "@/lib/api/error-message";
import { parseAmountInput } from "@/lib/utils/amount";

import { projectNumber, projectTypeName } from "./project-labels";
import type { ProjectAccess, ProjectBillingMode, ProjectPartnerRef, ProjectPersonRef, ProjectRead, ProjectTypeRead } from "./types";

type Draft = {
  type_id: string | null;
  title: string;
  start_date: string;
  end_date: string;
  location: string;
  description: string;
  tags: string[];
  leader_id: string | null;
  deputy_id: string | null;
  partner: ProjectPartnerRef | null;
  circle_id: string | null;
  classification: number;
  billing_mode: ProjectBillingMode;
  budget_hours: string;
  budget_chf: string;
};

function hoursInput(minutes: number | null): string {
  if (minutes == null) return "";
  return String(Math.round((minutes / 60) * 100) / 100);
}

function chfInput(rappen: number | null): string {
  return rappen == null ? "" : (rappen / 100).toFixed(2);
}

/** «80» / «7.5» Stunden → Minuten; leer = null; ungültig = undefined. */
export function parseBudgetHours(value: string): number | null | undefined {
  const text = value.trim().replace(",", ".");
  if (!text) return null;
  if (!/^\d+(\.\d{1,2})?$/.test(text)) return undefined;
  return Math.round(Number(text) * 60);
}

/** «12'000.00» → Rappen; leer = null; ungültig = undefined. */
export function parseBudgetChf(value: string): number | null | undefined {
  const text = value.trim();
  if (!text) return null;
  if (/^0+([.,]0{1,2})?$/.test(text)) return 0;
  const amount = parseAmountInput(text);
  return amount == null ? undefined : Math.round(amount * 100);
}

function initialDraft(project: ProjectRead | null, types: ProjectTypeRead[], ownUserId: string | null): Draft {
  if (project) {
    return {
      type_id: project.type?.id ?? null,
      title: project.title,
      start_date: project.start_date ?? "",
      end_date: project.end_date ?? "",
      location: project.location ?? "",
      description: project.description ?? "",
      tags: project.tags,
      leader_id: project.leader?.id ?? null,
      deputy_id: project.deputy?.id ?? null,
      partner: project.partner,
      circle_id: project.circle_id,
      classification: project.classification,
      billing_mode: project.billing_mode ?? "none",
      budget_hours: hoursInput(project.budget_minutes),
      budget_chf: chfInput(project.budget_rappen),
    };
  }
  const fallback = types.find((type) => !type.archived_at && type.system_key === "general") ?? types.find((type) => !type.archived_at) ?? null;
  return {
    type_id: fallback?.id ?? null, title: "", start_date: "", end_date: "", location: "", description: "", tags: [],
    leader_id: ownUserId, deputy_id: null, partner: null, circle_id: fallback?.default_circle_id ?? null, classification: 1, billing_mode: "none", budget_hours: "", budget_chf: "",
  };
}

type T = (key: string, values?: Record<string, string | number>) => string;

/** «bringt mit: …» einer Projektart (Schritt 1): Kunde/Zeit/Verrechnung aus Art und Begriff, sonst die ersten Reiter. */
export function typeBrings(type: ProjectTypeRead, t: T, options: { partners: boolean; billing: boolean }): string {
  const parts: string[] = [];
  const order = type.term === "order" || type.term === "mandate";
  if (order && options.partners) parts.push(t("dialog.brings.customer"));
  if (type.time_enabled) parts.push(t("dialog.brings.time"));
  if (order && options.billing) parts.push(t("dialog.brings.billing"));
  for (const [tab, key] of [["events", "events"], ["todos", "todos"], ["files", "files"], ["finances", "budget"]] as const) {
    if (parts.length >= 3) break;
    if (type.tabs.includes(tab)) parts.push(t(`dialog.brings.${key}`));
  }
  return parts.join(", ");
}

/**
 * Projekt anlegen und bearbeiten (Brief 64): Art (Karten, nur beim Anlegen frei wählbar), Allgemein, Team und
 * Sicht, Kunde (nur mit Geschäftspartnern und ausserhalb der Vereins-Sicht), Verrechnung und Budget. Ohne
 * «Projekte verwalten» (Leitung/Stellvertretung) sind Art, Leitung und Stellvertretung gesperrt; die Stufe darf die
 * Leitung nur erhöhen (Backend prüft).
 */
export function ProjectDialog({
  access,
  types,
  people,
  project,
  ownUserId = null,
  onClose,
  onSaved,
}: {
  access: ProjectAccess;
  types: ProjectTypeRead[];
  people: ProjectPersonRef[];
  project: ProjectRead | null;
  ownUserId?: string | null;
  onClose: () => void;
  onSaved: (project: ProjectRead) => void;
}) {
  const t = useTranslations("projects");
  const showToast = useToast();
  const [draft, setDraft] = useState<Draft>(() => initialDraft(project, types, ownUserId));
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const creating = project === null;
  const manage = access.manage || Boolean(project?.can_manage);
  const activeTypes = types.filter((type) => !type.archived_at || type.id === draft.type_id);
  const selectedType = types.find((type) => type.id === draft.type_id) ?? null;
  const eventLike = access.eventView || selectedType?.term === "event";
  // Kostenziel nur mit Recht auf die Nachkalkulation (Reiter Finanzen oder Verrechnung), Stundenbudget nur mit
  // Stunden-Sicht - beim Bearbeiten sagt es das Backend; ohne Sicht geht das Feld nicht mit (bleibt unverändert)
  const showChf = creating ? access.accounting || access.billingRead : Boolean(project?.finances_visible);
  const showHours = creating ? access.time : Boolean(project?.hours_visible) && access.time;
  const budgetMinutes = parseBudgetHours(draft.budget_hours);
  const budgetRappen = parseBudgetChf(draft.budget_chf);
  const endBeforeStart = Boolean(draft.start_date && draft.end_date && draft.end_date < draft.start_date);
  const valid = draft.title.trim().length > 0 && !endBeforeStart && budgetMinutes !== undefined && budgetRappen !== undefined;
  const patch = (values: Partial<Draft>) => setDraft((current) => ({ ...current, ...values }));
  const chooseType = (type: ProjectTypeRead) => patch({ type_id: type.id, circle_id: type.default_circle_id ?? null });
  const typeKeys = useRadioGroupKeys(activeTypes.length, activeTypes.findIndex((type) => type.id === draft.type_id),
    (index) => chooseType(activeTypes[index]));
  // Zwei Schritte beim Anlegen (Mockup 1.19): zuerst die Art, dann nur die Abschnitte dieser Art
  const withTypeStep = creating && manage && activeTypes.length > 1;
  const [step, setStep] = useState<"type" | "form">(withTypeStep ? "type" : "form");
  const [conflict, setConflict] = useState(false);
  const typeLocked = !creating && Boolean(project?.type_locked);
  // Kreis: nur wer Projekte verwaltet, ändert ihn (Backend); ohne Liste der Kreise bleibt das Feld weg
  const [circles, setCircles] = useState<{ id: string; name: string }[] | null>(null);
  useEffect(() => {
    if (!manage) return;
    const controller = new AbortController();
    browserApiFetch<{ id: string; name: string; archived?: boolean; frozen?: boolean }[]>("/api/reading-circles?include_archived=false", { signal: controller.signal })
      .then((rows) => setCircles((rows ?? []).filter((row) => !row.archived && !row.frozen).map((row) => ({ id: row.id, name: row.name }))))
      .catch(() => setCircles(null));
    return () => controller.abort();
  }, [manage]);

  const loadPartners = useCallback(async (q: string, signal: AbortSignal) => {
    const params = new URLSearchParams({ role: "customer", limit: "30" });
    if (q) params.set("q", q);
    const result = await browserApiFetch<{ items: ProjectPartnerRef[] }>(`/api/partners?${params.toString()}`, { signal });
    return result?.items ?? [];
  }, []);

  const peopleWithCurrent = useMemo(() => {
    const extra = [project?.leader, project?.deputy].filter((person): person is ProjectPersonRef => Boolean(person) && !people.some((p) => p.id === person?.id));
    return [...people, ...extra];
  }, [people, project]);

  async function save() {
    if (!valid || saving) return;
    setSaving(true);
    setError(null);
    setConflict(false);
    const body: Record<string, unknown> = {
      title: draft.title.trim(),
      start_date: draft.start_date || null,
      end_date: draft.end_date || null,
      location: draft.location.trim() || null,
      description: draft.description.trim() || null,
      tags: draft.tags,
      classification: draft.classification,
    };
    if (showHours) body.budget_minutes = budgetMinutes ?? null;
    if (showChf) body.budget_rappen = budgetRappen ?? null;
    if (manage) {
      if (!typeLocked) body.type_id = draft.type_id;
      if (circles) body.circle_id = draft.circle_id;
      body.leader_id = draft.leader_id;
      body.deputy_id = draft.deputy_id;
    }
    if (access.partners && !access.eventView) body.partner_id = draft.partner?.id ?? null;
    if (access.billingRead && showChf) body.billing_mode = draft.billing_mode;
    try {
      const saved = creating
        ? await browserApiFetch<ProjectRead>("/api/projects", { method: "POST", body: JSON.stringify(body) })
        : await browserApiFetch<ProjectRead>(`/api/projects/${project.id}`, { method: "PUT", body: JSON.stringify({ ...body, lock_version: project.lock_version }) });
      if (!saved) throw new Error(t("errors.saveFailed"));
      showToast(creating ? t("dialog.created") : t("dialog.saved"), "success");
      onSaved(saved);
    } catch (err) {
      const conflict = err instanceof ApiError && err.status === 409 && (err.detail as { code?: string } | undefined)?.code === "project_conflict";
      if (conflict) setConflict(true);
      else setError(apiErrorMessage(err, t, "errors", t("errors.saveFailed")));
    } finally {
      setSaving(false);
    }
  }

  const leaderName = (id: string | null) => peopleWithCurrent.find((person) => person.id === id)?.display_name ?? t("dialog.nobody");

  return (
    <Modal
      open
      size="m"
      title={creating ? (eventLike ? t("dialog.titleNewEvent") : t("dialog.titleNew")) : t("dialog.titleEdit")}
      description={creating ? undefined : project.title}
      onClose={onClose}
    >
      {step === "type" ? (
        <div className="project-dialog">
          <p className="muted">{t("dialog.typeLead")}</p>
          <div className="project-type-cards" role="radiogroup" aria-label={t("dialog.sectionType")}>
            {activeTypes.map((type, index) => {
              const { ref, ...keys } = typeKeys(index);
              return (
                <button
                  key={type.id}
                  ref={ref}
                  {...keys}
                  type="button"
                  role="radio"
                  aria-checked={draft.type_id === type.id}
                  className={draft.type_id === type.id ? "project-type-card project-type-card-active" : "project-type-card"}
                  onClick={() => chooseType(type)}
                >
                  <span className="project-type-card-name">{projectTypeName(type, t)}</span>
                  <span className="muted projects-cell-sub">
                    {t("dialog.bringsLine", { items: typeBrings(type, t, { partners: access.partners, billing: access.billingRead }) || t(`terms.${type.term}`) })}
                  </span>
                </button>
              );
            })}
          </div>
          <div className="modal-actions">
            <button type="button" className="button-ghost" onClick={onClose}>{t("dialog.cancel")}</button>
            <button type="button" className="button-primary" disabled={!draft.type_id} onClick={() => setStep("form")}>{t("dialog.next")}</button>
          </div>
        </div>
      ) : (
      <form
        className="project-dialog"
        onSubmit={(event) => {
          event.preventDefault();
          void save();
        }}
      >
        {error ? <StatusBanner tone="error" message={error} /> : null}

        {conflict ? (
          <div className="project-dialog-banner">
            <StatusBanner tone="error" message={t("dialog.conflict")} />
            <button type="button" className="button-secondary" onClick={() => window.location.reload()}>{t("dialog.reload")}</button>
          </div>
        ) : null}
        {typeLocked ? <div id="project-dialog-type-locked"><StatusBanner tone="info" message={t("dialog.typeLocked")} /></div> : null}

        {creating ? (
          withTypeStep ? (
            <div className="project-type-chip">
              <span className="projects-cell-main">
                <strong>{projectTypeName(selectedType, t)}</strong>
                <span className="muted projects-cell-sub">{t("dialog.sectionType")}</span>
              </span>
              <button type="button" className="button-secondary button-ghost" onClick={() => setStep("type")}>{t("dialog.changeType")}</button>
            </div>
          ) : null
        ) : (
          <section className="project-dialog-section">
            {manage && !typeLocked ? (
              <label className="field-stack">
                <span className="field-label">{t("dialog.type")}</span>
                <Select value={draft.type_id ?? ""} onChange={(event) => patch({ type_id: event.target.value || null })}>
                  {activeTypes.map((type) => <option key={type.id} value={type.id}>{projectTypeName(type, t)}</option>)}
                </Select>
              </label>
            ) : (
              <LockedField label={t("dialog.type")} value={projectTypeName(project.type, t)} reasonId={typeLocked ? "project-dialog-type-locked" : "project-dialog-manage-hint"} />
            )}
          </section>
        )}

        <section className="project-dialog-section">
          <h3 className="project-dialog-heading">{t("dialog.sectionGeneral")}</h3>
          <label className="field-stack">
            <span className="field-label">{t("dialog.title")}<span className="project-req" aria-hidden="true">*</span></span>
            <input value={draft.title} maxLength={400} required autoFocus onChange={(event) => patch({ title: event.target.value })} />
          </label>
          <div className="two-col">
            <label className="field-stack">
              <span className="field-label">{t("dialog.start")}</span>
              <DateInput value={draft.start_date} onChange={(value) => patch({ start_date: value })} />
            </label>
            <label className="field-stack">
              <span className="field-label">{t("dialog.end")}</span>
              <DateInput
                value={draft.end_date}
                onChange={(value) => patch({ end_date: value })}
                min={draft.start_date || undefined}
                aria-invalid={endBeforeStart || undefined}
                aria-describedby={endBeforeStart ? "project-dialog-end-error" : undefined}
              />
              {endBeforeStart ? <span className="field-error" id="project-dialog-end-error">{t("dialog.endBeforeStart")}</span> : null}
            </label>
          </div>
          <label className="field-stack">
            <span className="field-label">{t("dialog.location")}</span>
            <input value={draft.location} maxLength={400} onChange={(event) => patch({ location: event.target.value })} />
          </label>
          <label className="field-stack">
            <span className="field-label">{t("dialog.description")}</span>
            <textarea value={draft.description} maxLength={8000} rows={4} onChange={(event) => patch({ description: event.target.value })} />
          </label>
          <div className="field-stack">
            <span className="field-label">{t("dialog.tags")}</span>
            <KeywordInput value={draft.tags} onChange={(tags) => patch({ tags })} label={t("dialog.tags")} placeholder={t("dialog.tagsPlaceholder")} />
          </div>
        </section>

        <section className="project-dialog-section">
          <h3 className="project-dialog-heading">{t("dialog.sectionTeam")}</h3>
          <div className="two-col">
            {manage && peopleWithCurrent.length > 0 ? (
              <>
                <div className="field-stack">
                  <span className="field-label" id="project-dialog-leader">{t("dialog.leader")}</span>
                  <SearchableSelect<ProjectPersonRef, string>
                    options={peopleWithCurrent}
                    getId={(person) => person.id}
                    getLabel={(person) => person.display_name}
                    value={draft.leader_id}
                    onChange={(person) => patch({ leader_id: person?.id ?? null })}
                    nullLabel={t("dialog.nobody")}
                    placeholder={t("dialog.nobody")}
                    searchPlaceholder={t("filter.searchPerson")}
                    emptyLabel={t("filter.noMatches")}
                    triggerProps={{ "aria-labelledby": "project-dialog-leader" }}
                  />
                </div>
                <div className="field-stack">
                  <span className="field-label" id="project-dialog-deputy">{t("dialog.deputy")}</span>
                  <SearchableSelect<ProjectPersonRef, string>
                    options={peopleWithCurrent}
                    getId={(person) => person.id}
                    getLabel={(person) => person.display_name}
                    value={draft.deputy_id}
                    onChange={(person) => patch({ deputy_id: person?.id ?? null })}
                    nullLabel={t("dialog.nobody")}
                    placeholder={t("dialog.nobody")}
                    searchPlaceholder={t("filter.searchPerson")}
                    emptyLabel={t("filter.noMatches")}
                    triggerProps={{ "aria-labelledby": "project-dialog-deputy" }}
                  />
                </div>
              </>
            ) : (
              <>
                <LockedField label={t("dialog.leader")} value={leaderName(draft.leader_id)} reasonId="project-dialog-manage-hint" />
                <LockedField label={t("dialog.deputy")} value={leaderName(draft.deputy_id)} reasonId="project-dialog-manage-hint" />
              </>
            )}
          </div>
          {manage && circles && circles.length > 0 ? (
            <div className="field-stack">
              <span className="field-label" id="project-dialog-circle">{t("dialog.circle")}</span>
              <SearchableSelect<{ id: string; name: string }, string>
                options={circles}
                getId={(row) => row.id}
                getLabel={(row) => row.name}
                value={draft.circle_id}
                onChange={(row) => patch({ circle_id: row?.id ?? null })}
                nullLabel={t("dialog.noCircle")}
                placeholder={t("dialog.noCircle")}
                searchPlaceholder={t("dialog.searchCircle")}
                emptyLabel={t("filter.noMatches")}
                triggerProps={{ "aria-labelledby": "project-dialog-circle", "aria-describedby": "project-dialog-circle-help" }}
              />
              <span className="field-help" id="project-dialog-circle-help">{t("dialog.circleHelp")}</span>
            </div>
          ) : null}
          <label className="field-stack">
            <span className="field-label">{t("dialog.classification")}</span>
            <Select value={String(draft.classification)} onChange={(event) => patch({ classification: Number(event.target.value) })}>
              <option value="1">{t("dialog.classificationInternal")}</option>
              <option value="2">{t("dialog.classificationConfidential")}</option>
            </Select>
            <span className="field-help">{t("dialog.classificationHelp")}</span>
          </label>
          {!manage ? <p className="field-help" id="project-dialog-manage-hint">{t("dialog.manageHint")}</p> : null}
        </section>

        {access.partners && !eventLike ? (
          <section className="project-dialog-section">
            <h3 className="project-dialog-heading">{t("dialog.sectionCustomer")}</h3>
            <div className="field-stack">
              <span className="field-label" id="project-dialog-partner">{t("dialog.customer")}</span>
              <SearchableSelect<ProjectPartnerRef, string>
                options={[]}
                loadOptions={loadPartners}
                selectedOption={draft.partner}
                getId={(row) => row.id}
                getLabel={(row) => row.display_name}
                value={draft.partner?.id ?? null}
                onChange={(row) => patch({ partner: row })}
                nullLabel={t("dialog.noCustomer")}
                placeholder={t("dialog.noCustomer")}
                searchPlaceholder={t("filter.searchCustomer")}
                emptyLabel={t("filter.noMatches")}
                triggerProps={{ "aria-labelledby": "project-dialog-partner" }}
              />
              <span className="field-help">{t("dialog.customerHelp")}</span>
            </div>
          </section>
        ) : null}

        {showChf || showHours ? (
        <section className="project-dialog-section">
          <h3 className="project-dialog-heading">{t("dialog.sectionBudget")}</h3>
          {access.billingRead && showChf && !eventLike ? (
            <div className="field-stack">
              <span className="field-label" id="project-dialog-billing">{t("dialog.billingMode")}</span>
              <SegmentedControl<ProjectBillingMode>
                value={draft.billing_mode}
                onChange={(value) => patch({ billing_mode: value })}
                options={[{ value: "none", label: t("dialog.billingNone") }, { value: "effort", label: t("dialog.billingEffort") }]}
                aria-labelledby="project-dialog-billing"
              />
            </div>
          ) : null}
          <div className="two-col">
            {showHours ? (
              <label className="field-stack">
                <span className="field-label">{t("dialog.budgetHours")}</span>
                <input
                  inputMode="decimal"
                  value={draft.budget_hours}
                  onChange={(event) => patch({ budget_hours: event.target.value })}
                  aria-invalid={budgetMinutes === undefined || undefined}
                  aria-describedby={budgetMinutes === undefined ? "project-dialog-hours-error" : undefined}
                />
                {budgetMinutes === undefined ? <span className="field-error" id="project-dialog-hours-error">{t("dialog.invalidNumber")}</span> : null}
              </label>
            ) : null}
            {showChf ? (
            <label className="field-stack">
              <span className="field-label">{t("dialog.budgetChf")}</span>
              <input
                inputMode="decimal"
                value={draft.budget_chf}
                onChange={(event) => patch({ budget_chf: event.target.value })}
                aria-invalid={budgetRappen === undefined || undefined}
                aria-describedby={budgetRappen === undefined ? "project-dialog-chf-error" : "project-dialog-chf-help"}
              />
              {budgetRappen === undefined
                ? <span className="field-error" id="project-dialog-chf-error">{t("dialog.invalidAmount")}</span>
                : <span className="field-help" id="project-dialog-chf-help">{t("dialog.budgetChfHelp")}</span>}
            </label>
            ) : null}
          </div>
        </section>
        ) : null}

        <div className="modal-actions">
          <span className="muted num project-dialog-note">{creating ? t("dialog.numberHint") : projectNumber(project.number)}</span>
          <button type="button" className="button-ghost" onClick={onClose}>{t("dialog.cancel")}</button>
          <button type="submit" className="button-primary" disabled={!valid || saving}>
            {creating ? (eventLike ? t("dialog.createEvent") : t("dialog.create")) : t("dialog.save")}
          </button>
        </div>
      </form>
      )}
    </Modal>
  );
}
