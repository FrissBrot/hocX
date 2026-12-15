"use client";

// Einstellungen › Personen (1.17, P3): welche Liste die Funktions-Liste ist (Entscheid R4). Jede
// Organisation hat genau eine; ab Werk die leere System-Liste «Funktionen». Eine bestehende Liste
// mit Bezeichnung und Personenspalte kann die Rolle übernehmen - nur das Kennzeichen wandert,
// Einträge, Kreise, Abgaben und Verantwortliche bleiben. Ändern: settings.manage.
import { FormEvent, useEffect, useState } from "react";
import { useTranslations } from "next-intl";

import { ProfileSection } from "@/components/settings/profile-section";
import { Select } from "@/components/ui/select";
import { useConfirm } from "@/contexts/confirm-context";
import { useToast } from "@/contexts/toast-context";
import { browserApiFetch } from "@/lib/api/client";
import { apiErrorMessage } from "@/lib/api/error-message";
import type { FunctionListPreview, FunctionListSettings as Settings } from "@/types/api";

export function FunctionListSettings({ initial }: { initial: Settings | null }) {
  const t = useTranslations("tenantSettings.functionList");
  const showToast = useToast();
  const confirm = useConfirm();
  const [settings, setSettings] = useState(initial);
  const [chosen, setChosen] = useState(initial?.current?.id ?? "");
  const [saving, setSaving] = useState(false);
  useEffect(() => setChosen(settings?.current?.id ?? ""), [settings]);

  if (!settings) {
    return <ProfileSection id="function-list" title={t("title")} description={t("description")}><span className="muted">{t("loadFailed")}</span></ProfileSection>;
  }
  const dirty = Boolean(chosen) && chosen !== settings.current?.id;
  const target = settings.candidates.find((option) => option.id === chosen);

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!dirty || !target) return;
    // Zahlen für die Rückfrage; ohne sie (Fehler) fragt der Dialog ohne Zahlen
    const preview = await browserApiFetch<FunctionListPreview>(`/api/settings/function-list/preview?list_id=${encodeURIComponent(chosen)}`).catch(() => null);
    const ok = await confirm({
      title: t("confirmTitle"),
      message: preview
        ? t("confirmWithNumbers", { list: target.name, entries: preview.entries, circles: preview.circles, people: preview.people, previous: settings?.current?.name ?? "" })
        : t("confirm", { list: target.name, previous: settings?.current?.name ?? "" }),
      confirmLabel: t("confirmLabel"),
    });
    if (!ok) return;
    setSaving(true);
    try {
      const saved = await browserApiFetch<Settings>("/api/settings/function-list", { method: "PUT", body: JSON.stringify({ list_id: chosen }) });
      setSettings(saved);
      showToast(t("saved", { list: saved.current?.name ?? target.name }), "success");
    } catch (error) {
      showToast(apiErrorMessage(error, t, "errors", t("saveFailed")), "error");
    } finally {
      setSaving(false);
    }
  }

  return (
    <ProfileSection id="function-list" title={t("title")} description={t("description")}>
      <form className="grid" onSubmit={save}>
        <label className="field-stack">
          <span className="field-label">{t("label")}</span>
          <Select value={chosen} onChange={(event) => setChosen(event.target.value)}>
            {settings.candidates.map((option) => (
              <option key={option.id} value={option.id}>{t("option", { name: option.name, count: option.entries })}</option>
            ))}
          </Select>
          <span className="field-help">{t("help")}</span>
        </label>
        <div className="field-stack">
          <h3 className="field-label" id="function-list-changes">{t("changesTitle")}</h3>
          <ul className="field-help" aria-labelledby="function-list-changes">
            <li>{t("changeProfile")}</li>
            <li>{t("changeBindings")}</li>
            <li>{t("changePrevious")}</li>
          </ul>
        </div>
        <div className="table-actions table-actions-start">
          <button type="submit" className="button-primary" disabled={saving || !dirty}>{t("confirmLabel")}</button>
          {settings.current ? <a className="help-popover-link" href={`/lists?open=${encodeURIComponent(settings.current.id)}`}>{t("openList")}</a> : null}
        </div>
      </form>
    </ProfileSection>
  );
}
