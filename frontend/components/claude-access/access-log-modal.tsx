"use client";

import { useEffect, useRef, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { Badge, type BadgeVariant } from "@/components/ui/badge";
import { DataTable } from "@/components/ui/data-table";
import { Modal } from "@/components/ui/modal";
import { StatusBanner } from "@/components/ui/status-banner";
import { CLAUDE_LOG_RETENTION_DAYS, type ClaudeAccessLogEntry, type ClaudeAccessOutcome, type ClaudeLogPage } from "@/lib/claude-access/types";
import { formatDateTime, formatInteger } from "@/lib/utils/format";

const OUTCOME_VARIANT: Record<ClaudeAccessOutcome, BadgeVariant> = { ok: "success", denied: "danger", limited: "warning", error: "danger", expired: "neutral" };

/**
 * Zugriffsprotokoll einer Verbindung: Zeitpunkt, Werkzeug, Bereich, Ergebnis, Anzahl. Ohne Inhalte,
 * Suchbegriffe und IP; für den Verein ohne Objekt-IDs (Entscheid 4). Aufbewahrung 90 Tage, neueste
 * zuerst, ältere Einträge seitenweise («Ältere laden», Cursor `before`).
 */
export function AccessLogModal({
  open,
  connectionName,
  load,
  onClose,
  drawer = false,
  eyebrow,
}: {
  open: boolean;
  connectionName: string;
  /** Rechts angedockte Schublade (Vereinsansicht) statt Dialog in der Mitte */
  drawer?: boolean;
  /** kleine Zeile über dem Titel, z. B. die Person der Verbindung */
  eyebrow?: string;
  load: (before: string | null) => Promise<ClaudeLogPage>;
  onClose: () => void;
}) {
  const t = useTranslations("claudeAccess.log");
  const tAccess = useTranslations("claudeAccess");
  const locale = useLocale();
  const [entries, setEntries] = useState<ClaudeAccessLogEntry[] | null>(null);
  const [nextBefore, setNextBefore] = useState<string | null>(null);
  const [failed, setFailed] = useState(false);
  const [loadingMore, setLoadingMore] = useState(false);
  // Neu laden nur beim Öffnen, nicht bei jeder neuen load-Funktion
  const loadRef = useRef(load);
  loadRef.current = load;

  useEffect(() => {
    if (!open) return;
    let cancelled = false;
    setEntries(null);
    setFailed(false);
    loadRef
      .current(null)
      .then((page) => {
        if (cancelled) return;
        setEntries(page?.items ?? []);
        setNextBefore(page?.next_before ?? null);
      })
      .catch(() => {
        if (!cancelled) setFailed(true);
      });
    return () => {
      cancelled = true;
    };
  }, [open]);

  async function loadMore() {
    if (!nextBefore) return;
    setLoadingMore(true);
    try {
      const page = await loadRef.current(nextBefore);
      setEntries((current) => [...(current ?? []), ...(page?.items ?? [])]);
      setNextBefore(page?.next_before ?? null);
    } catch {
      setFailed(true);
    } finally {
      setLoadingMore(false);
    }
  }

  function toolLabel(tool: string) {
    return t.has(`tools.${tool}`) ? t(`tools.${tool}`) : tool;
  }

  function outcomeLabel(entry: ClaudeAccessLogEntry) {
    // «Ausgelastet» ist kein erreichtes Limit, sondern vorübergehend (1.10.2): nur den Grund zeigen
    if (entry.deny_reason === "busy") return t("denyReasons.busy");
    const label = t(`outcome.${entry.outcome}`);
    if (!entry.deny_reason) return label;
    const reason = t.has(`denyReasons.${entry.deny_reason}`) ? t(`denyReasons.${entry.deny_reason}`) : null;
    return reason ? t("outcomeWithReason", { outcome: label, reason }) : label;
  }

  return (
    <Modal
      open={open}
      title={t("title", { name: connectionName })}
      description={t("description", { days: CLAUDE_LOG_RETENTION_DAYS })}
      onClose={onClose}
      size={drawer ? "default" : "wide"}
      className={drawer ? "claude-log-modal claude-drawer" : "claude-log-modal"}
      header={
        eyebrow ? (
          <div className="claude-drawer-head">
            <span className="eyebrow">{eyebrow}</span>
            <h2>{t("title", { name: connectionName })}</h2>
            <p className="muted">{t("description", { days: CLAUDE_LOG_RETENTION_DAYS })}</p>
          </div>
        ) : undefined
      }
    >
      <div className="section-stack claude-log-body">
        {failed ? <StatusBanner tone="error" message={t("failed")} /> : null}
        {entries === null && !failed ? <p className="muted" role="status">{t("loading")}</p> : null}
        {entries ? (
          <DataTable
            columns={[
              { key: "at", label: t("columns.at"), numeric: true },
              { key: "tool", label: t("columns.tool") },
              { key: "area", label: t("columns.area") },
              { key: "outcome", label: t("columns.outcome") },
              { key: "count", label: t("columns.count"), numeric: true },
            ]}
            emptyMessage={t("empty")}
          >
            {entries.map((entry, index) => (
              <tr key={`${entry.at}:${entry.tool}:${index}`}>
                <td className="num">{formatDateTime(entry.at, locale)}</td>
                <td>{toolLabel(entry.tool)}</td>
                <td>{entry.area ? tAccess(`areas.${entry.area}`) : "—"}</td>
                <td>
                  <Badge variant={OUTCOME_VARIANT[entry.outcome]}>{outcomeLabel(entry)}</Badge>
                </td>
                <td className="num">{formatInteger(entry.object_count, locale)}</td>
              </tr>
            ))}
          </DataTable>
        ) : null}
        {entries && nextBefore ? (
          <div className="table-actions table-actions-start">
            <button type="button" className="button-secondary" disabled={loadingMore} onClick={() => void loadMore()}>
              {t("loadMore")}
            </button>
          </div>
        ) : null}
      </div>
    </Modal>
  );
}
