"use client";

import { useEffect, useState } from "react";
import { useTranslations } from "next-intl";

import { ClassificationBadge } from "@/components/ui/classification-badge";
import { DataTable } from "@/components/ui/data-table";
import { useToast } from "@/contexts/toast-context";
import { browserApiFetch } from "@/lib/api/client";
import { apiErrorMessage } from "@/lib/api/error-message";
import { formatDate } from "@/lib/utils/format";
import type { ClassificationDeviation, ClassificationPolicy } from "@/types/api";

/**
 * Klassifizierung der Organisation (1.15, K3), Zugriff › Sicherheit (settings.manage):
 * - Ausnahme «Protokolle dürfen trotz Bussen oder Ein- und Austritten intern bleiben» (global;
 *   wirksam erst je Sitzungsvorlage). Einschalten verlangt Bestätigung (Step-up im API-Client).
 * - Übersicht «Klassifizierungs-Abweichungen»: abgeschlossene Protokolle, deren Inhalt eine höhere
 *   Stufe verlangt als das Protokoll trägt (Ausnahme oder Bestand vor 1.15).
 */
export function ClassificationSettings({ initialPolicy }: { initialPolicy: ClassificationPolicy }) {
  const t = useTranslations("users.security.classification");
  const showToast = useToast();
  const [allowed, setAllowed] = useState(initialPolicy.sensitive_internal_allowed);
  const [busy, setBusy] = useState(false);
  const [deviations, setDeviations] = useState<ClassificationDeviation[] | null>(null);
  const [loadFailed, setLoadFailed] = useState(false);

  useEffect(() => {
    let cancelled = false;
    browserApiFetch<ClassificationDeviation[]>("/api/classification/deviations")
      .then((rows) => { if (!cancelled) setDeviations(rows ?? []); })
      .catch(() => { if (!cancelled) { setDeviations([]); setLoadFailed(true); } });
    return () => { cancelled = true; };
  }, []);

  async function toggle(next: boolean) {
    if (busy) return;
    setBusy(true);
    try {
      const saved = await browserApiFetch<ClassificationPolicy>("/api/classification/policy", {
        method: "PUT",
        body: JSON.stringify({ sensitive_internal_allowed: next }),
        stepUpDescription: t("stepUp"),
      });
      setAllowed(saved?.sensitive_internal_allowed ?? next);
      showToast(t(next ? "exceptionOn" : "exceptionOff"), "success");
    } catch (error) {
      showToast(apiErrorMessage(error, t, "apiErrors", t("saveFailed")), "error");
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="grid" aria-labelledby="access-security-classification">
      <h2 id="access-security-classification" className="section-title">{t("title")}</h2>
      <p className="field-help">{t("intro")}</p>
      <label className="profile-toggle">
        <span className="profile-toggle-text">
          <span>{t("exceptionTitle")}</span>
          <span className="field-help">{t("exceptionHelp")}</span>
        </span>
        <input type="checkbox" role="switch" checked={allowed} disabled={busy} onChange={(event) => void toggle(event.target.checked)} />
        <span className="album-picker-switch-track" aria-hidden="true" />
      </label>
      <h3 className="section-title">{t("deviationsTitle")}</h3>
      <p className="field-help">{t("deviationsHelp")}</p>
      {loadFailed ? <p className="field-help">{t("deviationsLoadFailed")}</p> : null}
      {deviations !== null ? (
        <DataTable
          columns={[t("columns.protocol"), t("columns.date"), t("columns.level"), t("columns.content"), t("columns.cause")]}
          emptyMessage={t("deviationsEmpty")}
        >
          {deviations.map((row) => (
            <tr key={row.protocol_id}>
              <td>
                <a className="table-row-link" href={`/protocols/${row.protocol_id}`}>
                  {row.title ? t("protocolLabel", { number: row.protocol_number, title: row.title }) : row.protocol_number}
                </a>
              </td>
              <td>{formatDate(row.protocol_date)}</td>
              <td><ClassificationBadge level={row.level} /></td>
              <td><ClassificationBadge level={row.content_level} /></td>
              <td>{t(`cause.${row.cause}`)}</td>
            </tr>
          ))}
        </DataTable>
      ) : null}
    </section>
  );
}
