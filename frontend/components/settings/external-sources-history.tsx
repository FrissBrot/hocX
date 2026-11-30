"use client";

import { useEffect, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { Badge } from "@/components/ui/badge";
import { DataTable } from "@/components/ui/data-table";
import { Modal } from "@/components/ui/modal";
import { StatusBanner } from "@/components/ui/status-banner";
import { browserApiFetch } from "@/lib/api/client";
import { formatDateTime } from "@/lib/utils/format";
import type { SyncRun } from "@/types/api";

import { HOLIDAY_ERRORS, HOLIDAY_PROVIDER, KNOWN_ERRORS, type ExternalConnection } from "./external-sources-shared";

// Verlauf der Abgleiche einer Verbindung (backend routes/external_sources.py::list_sync_runs,
// Tabelle integration_sync_run): neueste zuerst, je Verbindung die letzten 50. Nur Zeitpunkt,
// Auslöser, Ergebnis, Zähler und ein Fehlercode - nie Zugangsdaten.

export const SYNC_HISTORY_LIMIT = 50;

export function SyncHistoryDialog({ connection, onClose }: { connection: ExternalConnection; onClose: () => void }) {
  const t = useTranslations("tenantSettings.externalSources");
  const locale = useLocale();
  const [runs, setRuns] = useState<SyncRun[] | null>(null);
  const [failed, setFailed] = useState(false);
  const holiday = connection.provider === HOLIDAY_PROVIDER;

  useEffect(() => {
    let cancelled = false;
    browserApiFetch<SyncRun[]>(`/api/integrations/connections/${connection.id}/runs?limit=${SYNC_HISTORY_LIMIT}`)
      .then((items) => {
        if (!cancelled) setRuns(items ?? []);
      })
      .catch(() => {
        if (!cancelled) setFailed(true);
      });
    return () => {
      cancelled = true;
    };
  }, [connection.id]);

  function errorLabel(code: string): string {
    if (holiday && HOLIDAY_ERRORS.has(code)) return t(`holidays.errors.${code}`);
    if (KNOWN_ERRORS.has(code)) return t(`errors.${code}`);
    return t("history.errorUnknown", { code });
  }

  function countsLabel(run: SyncRun): string {
    if (run.outcome !== "ok") return "–";
    const parts = [
      t("history.counts.changes", { created: run.created ?? 0, updated: run.updated ?? 0, deleted: run.deleted ?? 0 }),
      t("history.counts.unchanged", { count: run.unchanged ?? 0 }),
    ];
    if (run.kept) parts.push(t("history.counts.kept", { count: run.kept }));
    if (!holiday && run.sources !== null) parts.push(t("history.counts.sources", { count: run.sources }));
    return parts.join(" · ");
  }

  return (
    <Modal
      open
      title={t("history.title", { name: connection.display_name })}
      description={t("history.description", { count: SYNC_HISTORY_LIMIT })}
      onClose={onClose}
      size="wide"
      className="external-sources-history-modal"
    >
      <div className="section-stack external-sources-history-body">
        {failed ? <StatusBanner tone="error" message={t("history.failed")} /> : null}
        {runs === null && !failed ? <p className="muted" role="status">{t("history.loading")}</p> : null}
        {runs ? (
          <DataTable
            columns={[
              { key: "at", label: t("history.columns.at") },
              { key: "trigger", label: t("history.columns.trigger") },
              { key: "outcome", label: t("history.columns.outcome") },
              { key: "counts", label: t("history.columns.counts") },
            ]}
            emptyMessage={t("history.empty")}
          >
            {runs.map((run) => (
              <tr key={run.id}>
                <td>{formatDateTime(run.finished_at, locale)}</td>
                <td>{t(`history.trigger.${run.trigger}`)}</td>
                <td>
                  {run.outcome === "ok"
                    ? <Badge variant="success" dot>{t("history.outcome.ok")}</Badge>
                    : (
                      <span className="external-sources-history-error">
                        <Badge variant="danger" dot>{t("history.outcome.failed")}</Badge>
                        {run.error_code ? <span className="muted">{errorLabel(run.error_code)}</span> : null}
                      </span>
                    )}
                </td>
                <td>{countsLabel(run)}</td>
              </tr>
            ))}
          </DataTable>
        ) : null}
      </div>
    </Modal>
  );
}
