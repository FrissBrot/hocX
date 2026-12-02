"use client";

import { useEffect, useState } from "react";
import { useTranslations } from "next-intl";

import { CyclePresetPicker, cyclePresetValue, type CyclePresetValue } from "@/components/cycles/cycle-preset-picker";
import { TASK_PACKAGE_STARTERS, starterItemPayloads } from "@/components/task-packages/task-package-starters";
import { useToast } from "@/contexts/toast-context";
import { browserApiFetch } from "@/lib/api/client";
import { primaryCycle } from "@/lib/cycles/primary";
import type { CycleConfigSummary, TaskPackage, TemplateSummary } from "@/types/api";

import { SetupCheckList, SetupChoiceList, SetupLinkCard } from "../setup-parts";
import { SetupStepForm, type SetupStepProps } from "../setup-step-form";

function pad(value: number): string {
  return String(value).padStart(2, "0");
}

/** Jahreszyklus: Vorlage wählen (Kalenderjahr, Scharjahr, Saison, GV-Jahr) und anlegen. Gibt es
 *  schon einen Zyklus, zeigt der Schritt den Hauptzyklus und geht weiter. */
export function CycleStep({ ctx }: SetupStepProps) {
  const t = useTranslations("setup.content.cycle");
  const tCycles = useTranslations("cycles");
  const showToast = useToast();
  const [configs, setConfigs] = useState<CycleConfigSummary[] | null>(null);
  const [value, setValue] = useState<CyclePresetValue>(() => cyclePresetValue("scoutYear", tCycles));

  useEffect(() => {
    let active = true;
    browserApiFetch<CycleConfigSummary[]>("/api/cycle-configs")
      .then((list) => active && setConfigs(list ?? []))
      .catch(() => active && setConfigs([]));
    return () => {
      active = false;
    };
  }, []);

  const primary = configs ? primaryCycle(configs) : null;
  return (
    <SetupStepForm
      ctx={ctx}
      submitDisabled={configs === null || (!primary && !value.name.trim())}
      onSubmit={async () => {
        if (primary) return true;
        const created = await browserApiFetch<CycleConfigSummary>("/api/cycle-configs", {
          method: "POST",
          body: JSON.stringify({
            name: value.name.trim(),
            reset_month: value.resetMonth,
            reset_day: value.resetDay,
            name_pattern: value.namePattern.trim() || null,
            is_primary: true,
          }),
        });
        showToast(t("created", { name: created.name }), "success");
        return true;
      }}
    >
      <p className="muted setup-step-intro">{t("intro")}</p>
      {primary ? (
        <p className="setup-step-fact">{t("existing", { name: primary.name, date: `${pad(primary.reset_day)}.${pad(primary.reset_month)}.` })}</p>
      ) : configs ? (
        <CyclePresetPicker value={value} onChange={setValue} />
      ) : null}
    </SetupStepForm>
  );
}

const TEMPLATE_PRESETS = ["leitersitzung", "vorstand", "gv", "leer"] as const;
type TemplatePreset = (typeof TEMPLATE_PRESETS)[number];

/** Protokollvorlage aus einem Preset (POST /api/templates/presets/{preset}). */
export function TemplateStep({ ctx }: SetupStepProps) {
  const t = useTranslations("setup.content.template");
  const showToast = useToast();
  const existing = ctx.step.detail?.count ?? 0;
  const [preset, setPreset] = useState<TemplatePreset | null>(existing > 0 ? null : "leitersitzung");
  return (
    <SetupStepForm
      ctx={ctx}
      nextLabel={preset ? t("create") : undefined}
      onSubmit={async () => {
        if (!preset) return true;
        const created = await browserApiFetch<TemplateSummary>(`/api/templates/presets/${preset}`, { method: "POST", body: JSON.stringify({}) });
        showToast(t("created", { name: created.name }), "success");
        return true;
      }}
    >
      <p className="muted setup-step-intro">{t("intro")}</p>
      {existing > 0 ? <p className="setup-step-fact">{t("existing", { count: existing })}</p> : null}
      <SetupChoiceList<TemplatePreset>
        legend={t("label")}
        value={preset}
        onChange={setPreset}
        options={TEMPLATE_PRESETS.map((key) => ({
          value: key,
          title: t(key),
          description: t(`${key}Desc`),
          meta: key === "leitersitzung" ? t("recommended") : undefined,
        }))}
      />
      <SetupLinkCard title={t("wordTitle")} description={t("wordText")} href="/tools/word-import" label={t("wordOpen")} />
    </SetupStepForm>
  );
}

/** Termine: Import (Seite Termine), Feiertage/Schulferien und eCamp (Externe Quellen). */
export function EventsStep({ ctx }: SetupStepProps) {
  const t = useTranslations("setup.content.events");
  const existing = ctx.step.detail?.count ?? 0;
  const region = ctx.tenant.region_code;
  return (
    <SetupStepForm ctx={ctx}>
      <p className="muted setup-step-intro">{t("intro")}</p>
      {existing > 0 ? <p className="setup-step-fact">{t("existing", { count: existing })}</p> : null}
      <SetupLinkCard title={t("importTitle")} description={t("importDesc")} href="/events" label={t("importOpen")} />
      <SetupLinkCard
        title={t("holidaysTitle")}
        description={region ? t("holidaysDesc", { region }) : t("holidaysNoRegion")}
        href="/tenant-settings/external-sources"
        label={t("sourcesOpen")}
      />
      <SetupLinkCard title={t("ecampTitle")} description={t("ecampDesc")} href="/tenant-settings/external-sources" label={t("sourcesOpen")} />
    </SetupStepForm>
  );
}

const WIZARD_STARTERS = ["summerCamp", "clubYear", "parentsEvening"] as const;
type WizardStarter = (typeof WIZARD_STARTERS)[number];

/** Aufgabenpakete: Vorlagen ansehen und übernehmen (Mehrfachauswahl, Entscheid E4 + Nachtrag). */
export function PackagesStep({ ctx }: SetupStepProps) {
  const t = useTranslations("setup.content.packages");
  const tPackages = useTranslations("taskPackages");
  const showToast = useToast();
  const [selected, setSelected] = useState<WizardStarter[]>([]);
  const [eventTags, setEventTags] = useState<Record<string, string>>(() =>
    Object.fromEntries(TASK_PACKAGE_STARTERS.filter((starter) => starter.eventTag).map((starter) => [starter.id, starter.eventTag?.suggestion ?? ""]))
  );
  const starters = WIZARD_STARTERS.map((id) => TASK_PACKAGE_STARTERS.find((starter) => starter.id === id)).filter((starter) => starter !== undefined);

  async function create(): Promise<boolean> {
    let count = 0;
    for (const starter of starters.filter((entry) => selected.includes(entry.id as WizardStarter))) {
      let saved = await browserApiFetch<TaskPackage>("/api/task-packages", {
        method: "POST",
        body: JSON.stringify({
          name: tPackages(`starters.${starter.id}.name`),
          description: tPackages(`starters.${starter.id}.description`),
          is_active: true,
        }),
      });
      const tags = starter.eventTag ? [eventTags[starter.id] ?? ""].map((tag) => tag.trim()).filter(Boolean) : [];
      for (const payload of starterItemPayloads(starter, tPackages, tags)) {
        saved = await browserApiFetch<TaskPackage>(`/api/task-packages/${saved.id}/items`, { method: "POST", body: JSON.stringify(payload) });
      }
      count += 1;
    }
    if (count) showToast(t("created", { count }), "success");
    return true;
  }

  return (
    <SetupStepForm
      ctx={ctx}
      onSubmit={create}
      nextLabel={t("create", { count: selected.length })}
      submitDisabled={starters.some((starter) => starter.eventTag && selected.includes(starter.id as WizardStarter) && !(eventTags[starter.id] ?? "").trim())}
    >
      <p className="muted setup-step-intro">{t("intro")}</p>
      <SetupCheckList<WizardStarter>
        legend={t("label")}
        values={selected}
        onChange={setSelected}
        options={starters.map((starter) => ({
          value: starter.id as WizardStarter,
          title: tPackages(`starters.${starter.id}.name`),
          description: tPackages("starterSummary", { count: starter.items.length, description: tPackages(`starters.${starter.id}.description`) }),
          extra: (
            <>
              <details className="setup-preview-list">
                <summary>{t("preview")}</summary>
                <ul>
                  {starter.items.map((item) => (
                    <li key={item.key}>{tPackages(`starters.${starter.id}.items.${item.key}`)}</li>
                  ))}
                </ul>
              </details>
              {starter.eventTag && selected.includes(starter.id as WizardStarter) ? (
                <label className="field-stack">
                  <span className="field-label">{t("eventTag", { name: tPackages(`starters.${starter.id}.name`) })}</span>
                  <input value={eventTags[starter.id] ?? ""} onChange={(event) => setEventTags({ ...eventTags, [starter.id]: event.target.value })} />
                  <span className="field-help">{t("eventTagHelp")}</span>
                </label>
              ) : null}
            </>
          ),
        }))}
      />
      <SetupLinkCard title={t("responsible")} href="/task-packages" label={t("responsible")} />
    </SetupStepForm>
  );
}
