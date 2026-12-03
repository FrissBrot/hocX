"use client";

// Einstellungen › Termine (1.12, vorher im Organisationsprofil): eigene Namen (Alias) und
// Sichtbarkeit der Spezialfelder der Termine. Gilt überall, wo Termine angezeigt oder bearbeitet
// werden (useEventFieldConfig). Zeilen nach Design «hocX Organisationsprofil»: Feld mit Art,
// eigener Name, Schalter «Sichtbar».
import { FormEvent, useEffect, useRef, useState } from "react";
import { useTranslations } from "next-intl";

import { ProfileSection } from "@/components/settings/profile-section";
import { DataTable } from "@/components/ui/data-table";
import { Switch } from "@/components/ui/switch";
import { useToast } from "@/contexts/toast-context";
import { browserApiFetch } from "@/lib/api/client";
import {
  EVENT_SPECIAL_FIELDS,
  EventFieldConfig,
  EventSpecialField,
  publishEventFieldConfig,
  useEventFieldConfig,
} from "@/lib/hooks/use-event-field-config";

/** Art des Spezialfelds für die zweite Zeile (Personen, Text, Uhrzeit). */
function fieldKind(field: EventSpecialField): "persons" | "text" | "time" {
  if (field.endsWith("_ids")) return "persons";
  return field.startsWith("spezial_time") ? "time" : "text";
}

function sameConfig(a: EventFieldConfig, b: EventFieldConfig): boolean {
  return EVENT_SPECIAL_FIELDS.every((field) => a[field].label === b[field].label && a[field].hidden === b[field].hidden);
}

export function EventFieldSettings() {
  const t = useTranslations("tenantSettings.eventFields");
  const tProfile = useTranslations("tenantSettings.profile");
  const tCommon = useTranslations("common");
  const showToast = useToast();
  const { config } = useEventFieldConfig();
  const [draft, setDraft] = useState<EventFieldConfig>(config);
  const [saving, setSaving] = useState(false);
  const dirty = !sameConfig(draft, config);

  // Neuer Stand vom Server (erstes Laden, Speichern): übernehmen, aber keine Eingaben überschreiben,
  // die schon vor dem Laden gemacht wurden (Tastatur ist schneller als die Antwort).
  const shownConfig = useRef(config);
  useEffect(() => {
    const previous = shownConfig.current;
    shownConfig.current = config;
    setDraft((current) => (sameConfig(current, previous) ? config : current));
  }, [config]);

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!dirty) return;
    setSaving(true);
    try {
      const saved = await browserApiFetch<EventFieldConfig>("/api/event-field-config", { method: "PUT", body: JSON.stringify(draft) });
      publishEventFieldConfig(saved);
      showToast(t("saved"), "success");
    } catch (error) {
      showToast(error instanceof Error ? error.message : t("saveFailed"), "error");
    } finally {
      setSaving(false);
    }
  }

  return (
    <ProfileSection id="event-fields" title={t("eyebrow")} description={t("description")}>
      <form className="grid" onSubmit={save}>
        <DataTable columns={[{ key: "field", label: t("columnField") }, { key: "alias", label: t("columnAlias") }, { key: "visible", label: t("columnVisible") }]} className="event-field-table">
          {EVENT_SPECIAL_FIELDS.map((field) => {
            const name = t(`defaults.${field}`);
            const hidden = draft[field].hidden;
            return (
              <tr key={field} className={hidden ? "event-field-row-hidden" : undefined}>
                <td className="event-field-name">
                  <span className="event-field-label">{name}</span>
                  <span className="event-field-kind">{t(`kinds.${fieldKind(field)}`)}</span>
                </td>
                <td className="event-field-alias">
                  <input
                    value={draft[field].label}
                    maxLength={60}
                    placeholder={name}
                    aria-label={t("aliasFor", { field: name })}
                    onChange={(event) => setDraft({ ...draft, [field]: { ...draft[field], label: event.target.value } })}
                  />
                </td>
                <td className="event-field-visible">
                  <Switch
                    checked={!hidden}
                    onChange={(visible) => setDraft({ ...draft, [field]: { ...draft[field], hidden: !visible } })}
                    label={hidden ? t("stateHidden") : t("stateVisible")}
                    ariaLabel={t("visibleFor", { field: name })}
                  />
                </td>
              </tr>
            );
          })}
        </DataTable>
        <span className="field-help">{t("help")}</span>
        <div className="table-actions table-actions-start">
          <button type="submit" className="button-primary" disabled={saving || !dirty}>
            {tCommon("save")}
          </button>
          <span className="muted tenant-profile-dirty" role="status">{dirty ? tProfile("unsavedChanges") : ""}</span>
        </div>
      </form>
    </ProfileSection>
  );
}
