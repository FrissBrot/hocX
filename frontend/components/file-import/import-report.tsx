"use client";

import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { Badge, type BadgeVariant } from "@/components/ui/badge";
import { DataTable } from "@/components/ui/data-table";
import { FilterTabs } from "@/components/ui/filter-tabs";
import { Pagination } from "@/components/ui/pagination";
import { useToast } from "@/contexts/toast-context";
import { browserApiBaseUrl, browserApiFetch } from "@/lib/api/client";
import { apiErrorCode, isCloudSource, type ImportItemStatus, type ImportJob, type ImportReportItem } from "@/lib/files/file-import";
import { formatDate, formatDateTime, formatFileSize, formatInteger } from "@/lib/utils/format";

import { ImportIcon } from "./import-source-mark";

const PAGE_SIZE = 50;
type ReportView = "all" | "imported" | "duplicate" | "skipped" | "failed";

const STATUS_VARIANT: Partial<Record<ImportItemStatus, BadgeVariant>> = {
  imported: "success",
  duplicate: "info",
  skipped: "neutral",
  failed: "danger",
  cancelled: "neutral",
};

export function ImportReport({ job, onJob }: { job: ImportJob; onJob: (job: ImportJob) => void }) {
  const t = useTranslations("fileImport");
  const locale = useLocale();
  const showToast = useToast();
  const [view, setView] = useState<ReportView>("all");
  const [offset, setOffset] = useState(0);
  const [items, setItems] = useState<ImportReportItem[]>([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(true);
  const genericError = useRef(t("errors.generic"));

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    const status = view === "all" ? "" : `&status=${view}`;
    browserApiFetch<{ items: ImportReportItem[]; total: number }>(`/api/cloud-import/jobs/${job.id}/items?offset=${offset}&limit=${PAGE_SIZE}${status}`)
      .then((result) => {
        if (cancelled) return;
        setItems(result.items);
        setTotal(result.total);
      })
      .catch((error) => showToast(error instanceof Error ? error.message : genericError.current, "error"))
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [job.id, offset, view, showToast]);

  async function handleResume() {
    try {
      onJob(await browserApiFetch<ImportJob>(`/api/cloud-import/jobs/${job.id}/resume`, { method: "POST" }));
    } catch (error) {
      const code = apiErrorCode(error);
      showToast(code && t.has(`errors.${code}`) ? t(`errors.${code}`) : error instanceof Error ? error.message : t("errors.generic"), "error");
    }
  }

  const counts = job.counts;
  const outcome = job.status === "done" || job.status === "failed" ? job.status : "cancelled";
  const errorKey = job.error ? `errors.${job.error}` : null;
  const sourceName = t(job.takeout ? "source.takeout" : isCloudSource(job.source) ? `source.provider.${job.source}` : `source.${job.source}`);
  const tiles = [
    { key: "imported", value: counts.imported ?? 0 },
    { key: "duplicates", value: counts.duplicate ?? 0 },
    { key: "skipped", value: counts.skipped ?? 0 },
    { key: "failed", value: counts.failed ?? 0 },
  ] as const;

  return (
    <div className="file-import-stack">
      <section className={`file-import-card file-import-report-card file-import-report-${outcome}`} aria-labelledby="file-import-report-title">
        <div className="file-import-report-head">
          <span className="file-import-report-icon" aria-hidden="true">
            <ImportIcon name={outcome === "done" ? "check" : "clock"} />
          </span>
          <div className="file-import-report-text">
            <h2 className="section-title file-import-card-title" id="file-import-report-title">{t(`report.heading.${outcome}`)}</h2>
            <p className="muted">
              {t("report.meta", { when: formatDateTime(job.finished_at, locale), source: sourceName })}
              {isCloudSource(job.source) && outcome !== "failed" ? ` ${t("report.accessRemoved")}` : null}
            </p>
            {errorKey && t.has(errorKey) ? <p className="muted">{t(errorKey)}</p> : null}
          </div>
          <div className="file-import-report-links">
            {(counts.imported ?? 0) > 0 ? <Link href="/photos" className="button-secondary">{t("report.toPhotos")}</Link> : null}
            <Link href="/files" className={job.status === "failed" && job.is_owner ? "button-secondary" : "button-primary"}>{t("backToFiles")}</Link>
            {job.status === "failed" && job.is_owner ? (
              <button type="button" className="button-primary" onClick={() => void handleResume()}>{t("report.resume")}</button>
            ) : null}
          </div>
        </div>
        <ul className="file-import-report-tiles">
          {tiles.map((tile) => (
            <li key={tile.key}>
              <span className="file-import-tile-stat-label">
                <span className={`file-import-legend-dot file-import-dot-${tile.key}`} aria-hidden="true" />
                {t(`report.tiles.${tile.key}`)}
              </span>
              <strong>{formatInteger(tile.value, locale)}</strong>
            </li>
          ))}
        </ul>
      </section>

      {job.albums.length || Object.keys(job.codes).length || counts.cancelled ? (
        <section className="section-card file-import-card" aria-labelledby="file-import-report-details">
          <h3 className="file-import-subtitle" id="file-import-report-details">{t(job.albums.length ? "report.albumsTitle" : "report.detailsTitle")}</h3>
          {job.albums.length ? (
            <ul className="file-import-album-report">
              {job.albums.map((album) => (
                <li key={album.name}>
                  {album.reused
                    ? t(album.candidates > 1 ? "report.albumReusedOldest" : "report.albumReused", { name: album.name, count: album.candidates })
                    : t("report.albumCreated", { name: album.name })}
                  {/* Importe vor 1.7 haben keine Zählung: dann ohne Zahl */}
                  {album.images != null ? <span> · {t("report.albumImages", { count: album.images })}</span> : null}
                </li>
              ))}
            </ul>
          ) : null}
          {counts.cancelled ? <p className="muted">{t("report.cancelledCount", { count: counts.cancelled })}</p> : null}
          {Object.keys(job.codes).length ? (
            <p className="muted">
              {Object.entries(job.codes)
                .map(([code, count]) => `${t.has(`codes.${code}`) ? t(`codes.${code}`) : code}: ${formatInteger(count, locale)}`)
                .join(" · ")}
            </p>
          ) : null}
        </section>
      ) : null}

      <section className="section-card file-import-card" aria-labelledby="file-import-report-files">
        <h3 className="file-import-subtitle" id="file-import-report-files">{t("report.title")}</h3>
        <FilterTabs<ReportView>
          value={view}
          onChange={(value) => { setView(value); setOffset(0); }}
          options={[
            { value: "all", label: t("report.views.all") },
            { value: "imported", label: t("report.views.imported"), count: counts.imported ?? 0 },
            { value: "duplicate", label: t("report.views.duplicate"), count: counts.duplicate ?? 0 },
            { value: "skipped", label: t("report.views.skipped"), count: counts.skipped ?? 0 },
            { value: "failed", label: t("report.views.failed"), count: counts.failed ?? 0 },
          ]}
        />
        <DataTable
          columns={[t("preview.columns.path"), t("report.columns.status"), t("report.columns.reason"), t("preview.columns.tags"), t("preview.columns.date"), { key: "size", label: t("report.columns.size"), numeric: true }]}
          emptyMessage={loading ? t("preview.loading") : t("report.empty")}
        >
          {items.map((item) => (
            <tr key={item.path}>
              <td className="file-import-path">
                {item.file_id ? (
                  <a href={`${browserApiBaseUrl}/api/stored-files/${item.file_id}/content`} target="_blank" rel="noopener noreferrer">
                    {item.path}
                  </a>
                ) : (
                  item.path
                )}
              </td>
              <td><Badge variant={STATUS_VARIANT[item.status] ?? "neutral"}>{t(`itemStatus.${item.status}`)}</Badge></td>
              <td>{item.result_code && t.has(`codes.${item.result_code}`) ? t(`codes.${item.result_code}`) : item.result_code ?? ""}</td>
              <td>{item.tags.join(", ")}</td>
              <td>
                {item.estimated_date ? formatDate(item.estimated_date) : ""}
                {item.estimated_date && item.date_source === "takeout" ? <span className="muted"> ({t("preview.fromTakeout")})</span> : null}
              </td>
              <td className="num num-end">{formatFileSize(item.size, locale)}</td>
            </tr>
          ))}
        </DataTable>
        <Pagination offset={offset} limit={PAGE_SIZE} total={total} onOffsetChange={setOffset} />
        <p className="field-help">{t("report.retention")}</p>
      </section>
    </div>
  );
}
