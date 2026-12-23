"use client";

import { useEffect, useState } from "react";
import { useTranslations } from "next-intl";

import { useToast } from "@/contexts/toast-context";
import { browserApiFetch } from "@/lib/api/client";
import { CALDAV_API } from "@/lib/caldav";

/**
 * Vereinseinstellung «Abhaken aus Kalender-Apps erlauben» (1.9, settings.manage) über den
 * Zugangslinks: aus = jede Verbindung «Pendenzen in Apple Erinnerungen» bleibt nur lesend, egal wie
 * die Person sie eingestellt hat. Speichert sofort.
 */
export function CalDavTenantSettings() {
  const t = useTranslations("tenantSettings.caldav");
  const showToast = useToast();
  const [allowed, setAllowed] = useState<boolean | null>(null);
  const [failed, setFailed] = useState(false);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let cancelled = false;
    browserApiFetch<{ write_allowed: boolean }>(CALDAV_API.settings)
      .then((data) => { if (!cancelled) setAllowed(data.write_allowed); })
      .catch(() => { if (!cancelled) setFailed(true); });
    return () => {
      cancelled = true;
    };
  }, []);

  async function save(next: boolean) {
    setBusy(true);
    try {
      const data = await browserApiFetch<{ write_allowed: boolean }>(CALDAV_API.settings, { method: "PATCH", body: JSON.stringify({ write_allowed: next }) });
      setAllowed(data.write_allowed);
      showToast(t("saved"), "success");
    } catch (error) {
      showToast(error instanceof Error && error.message ? error.message : t("saveFailed"), "error");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="tenant-caldav-settings" id="caldav-settings" data-search-anchor="caldav-settings">
      <div className="eyebrow">{t("title")}</div>
      {failed ? (
        <p className="muted">{t("loadFailed")}</p>
      ) : (
        <label className="docverify-toggle">
          <input type="checkbox" role="switch" disabled={busy || allowed === null} checked={allowed ?? true} onChange={(event) => void save(event.target.checked)} />
          <span className="album-picker-switch-track" aria-hidden="true" />
          <span className="docverify-toggle-text">
            <span className="docverify-toggle-label">{t("label")}</span>
            <span className="docverify-toggle-hint">{t("hint")}</span>
          </span>
        </label>
      )}
    </div>
  );
}
