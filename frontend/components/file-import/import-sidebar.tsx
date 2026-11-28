"use client";

import { useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { Badge, type BadgeVariant } from "@/components/ui/badge";
import {
  isCloudSource,
  isEmptyCancelledDraft,
  jobLimitShare,
  MAX_JOB_BYTES,
  MAX_JOB_FILES,
  type CloudSelection,
  type ImportJob,
  type ImportJobStatus,
  type ImportSource,
} from "@/lib/files/file-import";
import { formatDate, formatFileSize, formatInteger } from "@/lib/utils/format";

import { ImportIcon, ImportSourceMark } from "./import-source-mark";

const STATUS_VARIANT: Record<ImportJobStatus, BadgeVariant> = {
  draft: "neutral",
  listing: "info",
  ready: "info",
  queued: "info",
  running: "info",
  needs_reauth: "warning",
  cancel_requested: "warning",
  cancelled: "neutral",
  done: "success",
  failed: "danger",
};

const HISTORY_PREVIEW = 5;

type Props = {
  /** Gewählte bzw. laufende Quelle. */
  source: ImportSource;
  job: ImportJob | null;
  /** Auswahl im Ordnerbaum (nur solange gewählt wird). */
  selection: CloudSelection;
  /** Einträge der Auswahl lassen sich entfernen (Unterschritt «Ordner wählen»). */
  canEditSelection: boolean;
  onRemoveSelection: (ref: string) => void;
  /** Bisherige Importe anzeigen (nur bei der Quellenwahl und im Bericht). */
  history: ImportJob[] | null;
  currentId: string | null;
  onOpen: (id: string) => void;
};

/** Rechte Spalte «Dein Import»: Konto, Auswahl, Umfang, Zusage zum Konto und bisherige Importe.
 *  Unter 900 px steht sie unter dem Schritt. */
export function ImportSidebar({ source, job, selection, canEditSelection, onRemoveSelection, history, currentId, onOpen }: Props) {
  const t = useTranslations("fileImport");
  const locale = useLocale();
  const [showAll, setShowAll] = useState(false);
  const cloud = isCloudSource(source);
  const connection = job?.connection ?? null;
  const connected = connection?.status === "active";
  const sourceName = t(job?.takeout ? "source.takeout" : cloud ? `source.provider.${source}` : `source.${source}`);

  let account: { text: string; tone: "ok" | "muted" };
  if (!cloud) account = { text: t("sidebar.fromDevice"), tone: "muted" };
  else if (job && !job.is_owner) account = { text: t("sidebar.preparedBy", { name: job.requested_by_name ?? t("someone") }), tone: "muted" };
  else if (connected) account = { text: connection?.account_label ?? t("sidebar.connected"), tone: "ok" };
  else if (job && job.status !== "draft") account = { text: t("sidebar.accessRemoved"), tone: "muted" };
  else account = { text: t("sidebar.notConnected"), tone: "muted" };

  const files = job?.total_items ?? 0;
  const bytes = job?.total_bytes ?? 0;
  const share = jobLimitShare(files, bytes);
  const entries = Array.from(selection.values());
  const savedSelection = job && isCloudSource(job.source) && job.status !== "draft" ? job.selection_count ?? 0 : 0;

  const visibleHistory = (history ?? []).filter((entry) => !isEmptyCancelledDraft(entry));
  const shownHistory = showAll ? visibleHistory : visibleHistory.slice(0, HISTORY_PREVIEW);

  return (
    <aside className="file-import-aside" aria-label={t("sidebar.label")}>
      <section className="file-import-aside-card" aria-labelledby="file-import-aside-title">
        <h2 className="file-import-eyebrow" id="file-import-aside-title">{t("sidebar.title")}</h2>
        <div className="file-import-aside-source">
          <ImportSourceMark source={source} />
          <span className="file-import-aside-source-text">
            <span className="file-import-aside-name">{sourceName}</span>
            <span className={account.tone === "ok" ? "file-import-aside-account file-import-aside-account-ok" : "file-import-aside-account"}>
              {account.tone === "ok" ? <span className="file-import-account-dot" aria-hidden="true" /> : null}
              {account.tone === "ok" ? <span className="visually-hidden">{t("sidebar.connected")}: </span> : null}
              {account.text}
            </span>
          </span>
        </div>

        <div className="file-import-aside-block">
          <h3 className="file-import-aside-label">{t("sidebar.selection")}</h3>
          {entries.length ? (
            <ul className="file-import-aside-list">
              {entries.map(({ node, trail }) => (
                <li key={node.ref}>
                  <ImportIcon name={node.kind === "folder" ? "folder" : "file"} className="file-import-aside-list-icon" />
                  <span className="file-import-aside-list-text">
                    <span className="file-import-aside-list-name">{node.name}</span>
                    <span className="file-import-aside-list-path">{trail.length ? trail.join(" / ") : "–" /* i18n-ok: Platzhalter */}</span>
                  </span>
                  {node.kind === "file" && node.size != null ? <span className="file-import-aside-list-meta">{formatFileSize(node.size, locale)}</span> : null}
                  {canEditSelection ? (
                    <button
                      type="button"
                      className="button-icon-soft button-icon-soft-sm"
                      aria-label={t("sidebar.remove", { name: node.name })}
                      onClick={() => onRemoveSelection(node.ref)}
                    >
                      <span aria-hidden="true">×{/* i18n-ok: Symbol */}</span>
                    </button>
                  ) : null}
                </li>
              ))}
            </ul>
          ) : savedSelection ? (
            <p className="file-import-aside-empty">{t("sidebar.savedSelection", { count: savedSelection })}</p>
          ) : !cloud && job && job.total_items ? (
            <p className="file-import-aside-empty">
              {job.source === "zip" ? t("sidebar.archives", { count: job.archives }) : t("sidebar.folderPicked")}
            </p>
          ) : (
            <p className="file-import-aside-empty">{t(cloud && !connected && (!job || job.status === "draft") ? "sidebar.selectionAfterConnect" : "sidebar.selectionEmpty")}</p>
          )}
        </div>

        <div className="file-import-aside-block">
          <div className="file-import-aside-row">
            <span className="muted">{t("sidebar.scope")}</span>
            <strong>{files ? t("sidebar.scopeValue", { count: files, size: formatFileSize(bytes, locale) }) : t("sidebar.scopeUnknown")}</strong>
          </div>
          <div
            className="file-import-meter"
            role="meter"
            aria-label={t("sidebar.scope")}
            aria-valuemin={0}
            aria-valuemax={100}
            aria-valuenow={Math.round(share)}
          >
            <span className={share > 90 ? "file-import-meter-part file-import-meter-over" : "file-import-meter-part file-import-meter-planned"} style={{ width: `${files ? Math.max(2, share) : 0}%` }} />
          </div>
          <span className="field-help">
            {t("sidebar.limit", { files: formatInteger(MAX_JOB_FILES, locale), size: formatFileSize(MAX_JOB_BYTES, locale) })}
          </span>
        </div>
      </section>

      {cloud ? (
        <section className="file-import-aside-card file-import-aside-promise" aria-labelledby="file-import-aside-promise">
          <h2 className="file-import-aside-promise-title" id="file-import-aside-promise">
            <ImportIcon name="shieldCheck" />
            {t("sidebar.promise.title")}
          </h2>
          <ul>
            <li>{t.rich("sidebar.promise.readOnly", { strong: (chunks) => <strong>{chunks}</strong> })}</li>
            <li>{t.rich("sidebar.promise.selection", { strong: (chunks) => <strong>{chunks}</strong> })}</li>
            <li>{t.rich("sidebar.promise.encrypted", { strong: (chunks) => <strong>{chunks}</strong> })}</li>
          </ul>
        </section>
      ) : null}

      {history !== null ? (
        <section className="file-import-aside-card" aria-labelledby="file-import-aside-history">
          <h2 className="file-import-eyebrow" id="file-import-aside-history">{t("history.title")}</h2>
          {shownHistory.length ? (
            <ul className="file-import-history-list">
              {shownHistory.map((entry) => (
                <li key={entry.id}>
                  <button
                    type="button"
                    className={entry.id === currentId ? "file-import-history-item file-import-history-item-current" : "file-import-history-item"}
                    aria-current={entry.id === currentId ? "true" : undefined}
                    onClick={() => onOpen(entry.id)}
                  >
                    <ImportSourceMark source={entry.source} size="sm" />
                    <span className="file-import-history-text">
                      <span className="file-import-history-title">
                        {t("history.entry", {
                          source: t(entry.takeout ? "source.takeout" : isCloudSource(entry.source) ? `source.providerShort.${entry.source}` : `source.${entry.source}`),
                          count: entry.total_items,
                        })}
                      </span>
                      <span className="file-import-history-meta">
                        {t("history.meta", { when: formatDate(entry.started_at ?? entry.created_at), by: entry.requested_by_name ?? "–" /* i18n-ok: Platzhalter */ })}
                      </span>
                    </span>
                    <Badge variant={STATUS_VARIANT[entry.status]}>{t(`status.${entry.status}`)}</Badge>
                  </button>
                </li>
              ))}
            </ul>
          ) : (
            <p className="file-import-aside-empty">{t("history.empty")}</p>
          )}
          {visibleHistory.length > HISTORY_PREVIEW ? (
            <button type="button" className="button-secondary button-ghost" aria-expanded={showAll} onClick={() => setShowAll((value) => !value)}>
              {showAll ? t("history.showLess") : t("history.showAll", { count: visibleHistory.length })}
            </button>
          ) : null}
        </section>
      ) : null}
    </aside>
  );
}
