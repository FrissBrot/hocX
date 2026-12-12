"use client";

import { useState } from "react";
import { useTranslations } from "next-intl";

import { ProfileSection } from "@/components/settings/profile-section";
import { Switch } from "@/components/ui/switch";
import { useConfirm } from "@/contexts/confirm-context";
import { useToast } from "@/contexts/toast-context";
import { browserApiFetch } from "@/lib/api/client";
import { reloadForSession } from "@/lib/session-caches";

/**
 * Einstellungen › Finanzen › Bussen (1.15): das ganze Bussen-System der Organisation ein- oder
 * ausschalten (PUT /api/finance-settings/fines, settings.manage, auditiert). Aus heisst: alles mit
 * Bussen verschwindet aus hocX, die Daten bleiben und sind nach dem Einschalten wieder da.
 * `feature`: Buchungsstand des Abo-Features fines; ohne Buchung erscheint der Abschnitt nicht,
 * nur lesend gebucht ist der Schalter gesperrt. Nach dem Umschalten lädt die Seite neu, damit
 * Navigation und alle Ansichten die neue Session sehen.
 */
export function FinanceFinesSwitch({ initialEnabled, feature, readOnly = false }: { initialEnabled: boolean; feature: "full" | "read_only" | null; readOnly?: boolean }) {
  const t = useTranslations("tenantSettings.finance");
  const showToast = useToast();
  const confirm = useConfirm();
  const [enabled, setEnabled] = useState(initialEnabled);
  const [saving, setSaving] = useState(false);
  if (feature === null) return null;
  const locked = readOnly || feature !== "full";

  async function toggle(next: boolean) {
    if (locked || saving || next === enabled) return;
    if (!next) {
      const ok = await confirm({ title: t("finesOffConfirmTitle"), message: t("finesOffConfirmMessage"), confirmLabel: t("finesOffConfirmLabel") });
      if (!ok) return;
    }
    setSaving(true);
    try {
      const result = await browserApiFetch<{ fines_enabled: boolean }>("/api/finance-settings/fines", {
        method: "PUT",
        body: JSON.stringify({ enabled: next }),
      });
      setEnabled(result.fines_enabled);
      showToast(t(result.fines_enabled ? "finesOn" : "finesOff"), "success");
      // Session (Features) neu laden: Navigation, Seiten und Hooks zeigen danach den neuen Stand
      reloadForSession("/tenant-settings/finance");
    } catch (error) {
      showToast(error instanceof Error ? error.message : t("finesSaveFailed"), "error");
      setSaving(false);
    }
  }

  return (
    <ProfileSection id="fines" title={t("finesTitle")} description={t("finesDescription")}>
      <div className="tenant-profile-narrow">
        <Switch
          checked={enabled}
          disabled={locked || saving}
          onChange={(next) => void toggle(next)}
          label={t("finesLabel")}
          help={feature === "read_only" ? t("finesReadOnly") : t("finesHelp")}
        />
      </div>
    </ProfileSection>
  );
}
