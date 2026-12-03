"use client";

import type { Route } from "next";
import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { DataTable } from "@/components/ui/data-table";
import { DateInput } from "@/components/ui/date-input";
import { FilterTabs } from "@/components/ui/filter-tabs";
import { Select } from "@/components/ui/select";
import { useToast } from "@/contexts/toast-context";
import { browserApiFetch } from "@/lib/api/client";
import { AblageSubHeader } from "@/components/files/ablage-sub-header";
import { Badge, type BadgeVariant } from "@/components/ui/badge";
import type { ImportJob, ImportJobStatus } from "@/lib/files/file-import";
import { ALL_CHANNELS, FILE_CHANNELS, PHOTO_CHANNELS } from "@/lib/uploads/upload-jobs";
import { formatDate, formatDateTime } from "@/lib/utils/format";
import type { UploadChannel, UploadJob, UploadJobList } from "@/types/api";

import { actorLabel, resultSummary, UploadStatusBadge } from "./upload-labels";

const PAGE_SIZE = 50;

type HistoryKind = "all" | "uploads" | "imports";

const IMPORT_STATUS: Record<ImportJobStatus, { key: string; variant: BadgeVariant }> = {
  draft: { key: "draft", variant: "neutral" },
  ready: { key: "draft", variant: "neutral" },
  listing: { key: "running", variant: "info" },
  queued: { key: "running", variant: "info" },
  running: { key: "running", variant: "info" },
  cancel_requested: { key: "running", variant: "info" },
  needs_reauth: { key: "needsReauth", variant: "warning" },
  cancelled: { key: "cancelled", variant: "neutral" },
  done: { key: "done", variant: "success" },
  failed: { key: "failed", variant: "danger" },
};

/** Cloud-Importe, die zum Bereich passen: Fotos zeigt Importe mit Bildern/Videos, Dateien solche mit Dokumenten. */
export function importMatchesArea(job: Pick<ImportJob, "type_filter">, area: "photos" | "files"): boolean {
  if (job.type_filter === "all") return true;
  return area === "photos" ? job.type_filter !== "documents" : job.type_filter === "documents";
}

/** Importe des Bereichs im gewählten Zeitraum (ISO-Tage, leer = offen). */
export function filterImports(imports: ImportJob[], area: "photos" | "files", dateFrom: string, dateTo: string): ImportJob[] {
  return imports.filter((job) => {
    const day = job.created_at.slice(0, 10);
    if (dateFrom && day.localeCompare(dateFrom) < 0) return false;
    if (dateTo && day.localeCompare(dateTo) > 0) return false;
    return importMatchesArea(job, area);
  });
}

/** Verlauf (/photos/uploads, /files/uploads; Design 53288f050355): Uploads und Cloud-Importe in einer
 * Liste, Kanalfilter je Bereich vorbelegt. Uploads mit Keyset-Paginierung («Mehr laden»), keine
 * Gesamtzahl; Importe (wenige, files.import) vollständig. */
export function UploadHistoryView({ area, canSeeAll, canImport = false }: { area: "photos" | "files"; canSeeAll: boolean; canImport?: boolean }) {
  const t = useTranslations("uploads");
  const tAdd = useTranslations("files.add");
  const [kind, setKind] = useState<HistoryKind>("all");
  const [imports, setImports] = useState<ImportJob[]>([]);
  const locale = useLocale();
  const showToast = useToast();
  const basePath = `/${area}/uploads`;
  const [scope, setScope] = useState<"mine" | "all">(canSeeAll ? "all" : "mine");
  const [channel, setChannel] = useState<"area" | UploadChannel>("area");
  const [problemsOnly, setProblemsOnly] = useState(false);
  const [dateFrom, setDateFrom] = useState("");
  const [dateTo, setDateTo] = useState("");
  const [jobs, setJobs] = useState<UploadJob[]>([]);
  const [cursor, setCursor] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const requestRef = useRef(0);

  function query(next: string | null) {
    const params = new URLSearchParams({ limit: String(PAGE_SIZE) });
    if (scope === "mine") params.set("mine", "true");
    (channel === "area" ? (area === "photos" ? PHOTO_CHANNELS : FILE_CHANNELS) : [channel]).forEach((value) => params.append("channel", value));
    if (problemsOnly) params.set("problems", "true");
    if (dateFrom) params.set("date_from", dateFrom);
    if (dateTo) params.set("date_to", dateTo);
    if (next) params.set("cursor", next);
    return `/api/upload-jobs?${params.toString()}`;
  }

  async function load(more: boolean) {
    const request = ++requestRef.current;
    setLoading(true);
    try {
      const list = await browserApiFetch<UploadJobList>(query(more ? cursor : null));
      if (request !== requestRef.current) return;
      setJobs((current) => (more ? [...current, ...(list?.items ?? [])] : list?.items ?? []));
      setCursor(list?.next_cursor ?? null);
    } catch (error) {
      if (request === requestRef.current) showToast(error instanceof Error && error.message ? error.message : t("loadError"), "error");
    } finally {
      if (request === requestRef.current) setLoading(false);
    }
  }

  useEffect(() => {
    void load(false);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [scope, channel, problemsOnly, dateFrom, dateTo]);

  useEffect(() => {
    if (!canImport) return;
    let cancelled = false;
    browserApiFetch<ImportJob[]>("/api/cloud-import/jobs")
      .then((list) => {
        if (!cancelled) setImports(list ?? []);
      })
      .catch(() => undefined);
    return () => {
      cancelled = true;
    };
  }, [canImport]);

  const visibleImports = kind === "uploads" || channel !== "area" || problemsOnly ? [] : filterImports(imports, area, dateFrom, dateTo);
  const visibleUploads = kind === "imports" ? [] : jobs;
  type Row = { at: string; upload?: UploadJob; job?: ImportJob };
  const rows: Row[] = [
    ...visibleUploads.map((upload) => ({ at: upload.created_at, upload })),
    ...visibleImports.map((job) => ({ at: job.created_at, job })),
  ].sort((a, b) => (a.at < b.at ? 1 : a.at > b.at ? -1 : 0));

  function importResult(job: ImportJob): string {
    const imported = job.counts.imported ?? 0;
    const duplicates = job.counts.duplicate ?? 0;
    return [t("imports.imported", { count: imported }), duplicates ? t("summary.duplicates", { count: duplicates }) : null].filter(Boolean).join(" · ");
  }

  return (
    <div className="grid upload-history">
      <AblageSubHeader area={area} title={t("title")} count={null} description={t(area === "photos" ? "descriptionPhotos" : "descriptionFiles")} />
      <div className="list-filter-row upload-history-filters">
        {canImport ? (
          <FilterTabs<HistoryKind>
            options={[
              { value: "all", label: t("imports.kindAll") },
              { value: "uploads", label: t("imports.kindUploads") },
              { value: "imports", label: t("imports.kindImports") },
            ]}
            value={kind}
            onChange={setKind}
          />
        ) : null}
        {canSeeAll ? (
          <FilterTabs<"mine" | "all">
            options={[
              { value: "all", label: t("filter.all") },
              { value: "mine", label: t("filter.mine") },
            ]}
            value={scope}
            onChange={setScope}
          />
        ) : null}
        <label className="field-stack upload-history-channel">
          <span className="field-label">{t("filter.channel")}</span>
          <Select value={channel} onChange={(event) => setChannel(event.target.value as "area" | UploadChannel)}>
            <option value="area">{t(area === "photos" ? "filter.areaPhotos" : "filter.areaFiles")}</option>
            {ALL_CHANNELS.map((value) => (
              <option key={value} value={value}>{t(`channel.${value}`)}</option>
            ))}
          </Select>
        </label>
        <div className="two-col upload-history-dates">
          <label className="field-stack">
            <span className="field-label">{t("filter.from")}</span>
            <DateInput value={dateFrom} onChange={setDateFrom} aria-label={t("filter.from")} />
          </label>
          <label className="field-stack">
            <span className="field-label">{t("filter.to")}</span>
            <DateInput value={dateTo} onChange={setDateTo} aria-label={t("filter.to")} />
          </label>
        </div>
        <label className="upload-history-problems">
          <input type="checkbox" checked={problemsOnly} onChange={(event) => setProblemsOnly(event.target.checked)} />
          {t("filter.problemsOnly")}
        </label>
      </div>
      <DataTable
        columns={[t("column.time"), t("column.person"), t("column.channel"), t("column.ref"), t("column.result"), t("column.status")]}
        emptyMessage={loading ? t("loading") : t("empty")}
      >
        {rows.map(({ upload: job, job: importJob }) => importJob ? (
          <tr key={`job:${importJob.id}`}>
            <td>
              <Link className="table-row-link" href={`/files/import?job=${importJob.id}` as Route}>{formatDateTime(importJob.created_at, locale)}</Link>
            </td>
            <td>{importJob.requested_by_name ?? t("actor.unknown")}</td>
            <td><Badge variant="neutral">{t("imports.channel")}</Badge></td>
            <td>{importJob.source === "folder" ? tAdd("folder") : tAdd(`providers.${importJob.source}.title`)}</td>
            <td>{importResult(importJob)}</td>
            <td><Badge variant={IMPORT_STATUS[importJob.status].variant} dot>{t(`imports.status.${IMPORT_STATUS[importJob.status].key}`)}</Badge></td>
          </tr>
        ) : job ? (
          <tr key={job.id}>
            <td>
              <Link className="table-row-link" href={`${basePath}/${job.id}` as Route}>{formatDateTime(job.created_at, locale)}</Link>
              {job.reconstructed ? <span className="muted upload-history-note">{t("reconstructed")}</span> : null}
            </td>
            <td>{actorLabel(job, t)}</td>
            <td><Badge variant="neutral">{t(`channel.${job.channel}`)}</Badge></td>
            <td>{job.ref ? [job.ref.label ?? t(`ref.${job.ref.kind}`), job.ref.on_date ? formatDate(job.ref.on_date) : null].filter(Boolean).join(" · ") : "–"}</td>
            <td>{resultSummary(job, t)}</td>
            <td><UploadStatusBadge status={job.status} /></td>
          </tr>
        ) : null)}
      </DataTable>
      {cursor && kind !== "imports" ? (
        <div className="load-more-row">
          <button type="button" className="button-secondary button-ghost" disabled={loading} onClick={() => void load(true)}>{t("loadMore")}</button>
        </div>
      ) : null}
    </div>
  );
}
