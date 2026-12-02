"use client";

import { useEffect, useState } from "react";
import { useTranslations } from "next-intl";
import { SearchableSelect } from "@/components/ui/searchable-select";
import { browserApiFetch } from "@/lib/api/client";
import { CYCLE_OFFSET_OPTIONS, cycleOffsetLabel } from "@/lib/utils/cycle-offsets";
import { showsCycleChoice } from "@/lib/cycles/primary";
import type { CycleConfigSummary } from "@/types/api";

type CycleSelection = { cycle_config_id?: string | null; cycle_offset?: number };

export function ChartCycleSelection({ config, onChange }: { config: CycleSelection; onChange: (config: CycleSelection) => void }) {
  const t = useTranslations("submissionAssignments");
  const tChart = useTranslations("protocols.chart");
  const tCommon = useTranslations("common");
  const [configs, setConfigs] = useState<CycleConfigSummary[]>([]);
  useEffect(() => {
    let cancelled = false;
    browserApiFetch<CycleConfigSummary[]>("/api/cycle-configs")
      .then((rows) => { if (!cancelled) setConfigs(rows ?? []); })
      .catch(() => { if (!cancelled) setConfigs([]); });
    return () => { cancelled = true; };
  }, []);
  return (
    <div className="field-stack chart-cycle-selection">
      <span className="field-label">{t("cycleLabel")}</span>
      {showsCycleChoice(configs) || (configs.length === 1 && config.cycle_config_id && config.cycle_config_id !== configs[0].id) ? (
        <SearchableSelect
          options={configs}
          getId={(c) => c.id}
          getLabel={(c) => c.name}
          value={config.cycle_config_id || null}
          nullLabel={t("allCyclesNoFilter")}
          onChange={(c) => onChange({ cycle_config_id: c?.id ?? null, cycle_offset: config.cycle_offset ?? 0 })}
        />
      ) : configs.length === 1 ? (
        // Nur ein Jahreszyklus (1.11): keine Auswahl, nur ein- oder ausschalten
        <label className="checkbox-row">
          <input
            type="checkbox"
            checked={config.cycle_config_id === configs[0].id}
            onChange={(event) => onChange({ cycle_config_id: event.target.checked ? configs[0].id : null, cycle_offset: config.cycle_offset ?? 0 })}
          />
          <span>{tCommon("cycleFilterOnly", { name: configs[0].name })}</span>
        </label>
      ) : null}
      {config.cycle_config_id && (
        <div className="chart-cycle-options" role="group" aria-label={t("cycleLabel")}>
          {CYCLE_OFFSET_OPTIONS.map((offset) => (
            <button key={offset} type="button" className={`button-pill${(config.cycle_offset ?? 0) === offset ? " button-pill-active" : ""}`}
              aria-pressed={(config.cycle_offset ?? 0) === offset}
              onClick={() => onChange({ ...config, cycle_offset: offset })}>
              {cycleOffsetLabel(offset, t)}
            </button>
          ))}
        </div>
      )}
      <span className="field-help">{tChart("cycleHelp")}</span>
    </div>
  );
}
