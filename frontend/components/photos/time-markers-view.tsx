"use client";

import type { Route } from "next";
import Link from "next/link";
import { FormEvent, useEffect, useRef, useState } from "react";
import { useTranslations } from "next-intl";

import { Badge } from "@/components/ui/badge";
import { DataTable } from "@/components/ui/data-table";
import { DateInput } from "@/components/ui/date-input";
import { Modal } from "@/components/ui/modal";
import { Pagination } from "@/components/ui/pagination";
import { SearchInput } from "@/components/ui/search-input";
import { Select } from "@/components/ui/select";
import { StatusBanner } from "@/components/ui/status-banner";
import { TimeInput } from "@/components/ui/time-input";
import { useConfirm } from "@/contexts/confirm-context";
import { useToast } from "@/contexts/toast-context";
import { ApiError, browserApiFetch, LONG_RUNNING_TIMEOUT_MS } from "@/lib/api/client";
import { formatMarkerRange, lastAllDayDate, shiftIsoDay, type TimeMarker, type TimeMarkerPage, type TimeMarkerSource } from "@/lib/photos/time-markers";

// Termine › «Aktivitäten» (hocX 1.7, seit 1.12 unter Termine statt Fotos, Design 53288f050355; backend routes/time_markers.py): Zeiträume mit Titel, denen
// Fotos über ihre Aufnahmezeit zugeordnet werden. Aus externen Quellen (eCamp) abgeglichene
// Aktivitäten sind hier nur lesbar; eigene lassen sich anlegen, ändern und per CSV einlesen.

const PAGE_SIZE = 50;
const MARKER_ERRORS = new Set([
  "title_required", "end_before_start", "range_too_long", "invalid_kind", "managed_externally", "bad_time",
  "csv_columns_missing", "csv_empty", "csv_invalid", "csv_too_large", "csv_too_many_rows", "too_many_markers",
]);
const ROW_ERRORS = new Set(["title_required", "invalid_date", "end_required", "end_before_start", "range_too_long"]);

type CsvPreviewRow = { line: number; title: string | null; starts_at: string | null; ends_at: string | null; all_day: boolean; location: string | null; error: string | null };
type CsvPreview = { columns: Record<string, string | null>; rows: CsvPreviewRow[]; valid: number; invalid: number };
type CsvImportResult = { created: number; skipped: number; invalid: number };

function codeOf(error: unknown): string | null {
  if (!(error instanceof ApiError)) return null;
  const detail = error.detail as { code?: unknown } | undefined;
  return detail && typeof detail.code === "string" ? detail.code : null;
}

type Dialog = { kind: "create" } | { kind: "edit"; marker: TimeMarker } | { kind: "csv" } | null;

export function TimeMarkersView({ canManage, canManageSources }: { canManage: boolean; canManageSources: boolean }) {
  const t = useTranslations("photos.activities");
  const showToast = useToast();
  const confirm = useConfirm();
  const [items, setItems] = useState<TimeMarker[]>([]);
  const [total, setTotal] = useState(0);
  const [offset, setOffset] = useState(0);
  const [search, setSearch] = useState("");
  // "all" | "manual" | ID einer Quelle
  const [scope, setScope] = useState("all");
  const [sources, setSources] = useState<TimeMarkerSource[]>([]);
  const [loading, setLoading] = useState(true);
  const [reloadKey, setReloadKey] = useState(0);
  const [dialog, setDialog] = useState<Dialog>(null);
  const requestRef = useRef(0);

  function errorText(error: unknown, fallback: string): string {
    const code = codeOf(error);
    return code && MARKER_ERRORS.has(code) ? t(`errors.${code}`) : fallback;
  }

  useEffect(() => {
    void browserApiFetch<TimeMarkerSource[]>("/api/time-markers/sources").then((result) => setSources(result ?? []), () => setSources([]));
  }, [reloadKey]);

  useEffect(() => {
    const request = ++requestRef.current;
    setLoading(true);
    const timer = setTimeout(async () => {
      const params = new URLSearchParams({ limit: String(PAGE_SIZE), offset: String(offset) });
      if (search.trim()) params.set("q", search.trim());
      if (scope === "manual") params.set("origin", "manual");
      else if (scope !== "all") params.set("source_id", scope);
      try {
        const page = await browserApiFetch<TimeMarkerPage>(`/api/time-markers?${params.toString()}`);
        if (request !== requestRef.current) return;
        setItems(page?.items ?? []);
        setTotal(page?.total ?? 0);
      } catch {
        if (request === requestRef.current) showToast(t("loadError"), "error");
      } finally {
        if (request === requestRef.current) setLoading(false);
      }
    }, 200);
    return () => clearTimeout(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [search, scope, offset, reloadKey]);

  function reload() {
    setReloadKey((key) => key + 1);
  }

  async function remove(marker: TimeMarker) {
    const ok = await confirm({
      title: t("deleteTitle"),
      message: t("deleteMessage", { title: marker.title, count: marker.photo_count }),
      confirmLabel: t("delete"),
      tone: "danger",
    });
    if (!ok) return;
    try {
      await browserApiFetch<null>(`/api/time-markers/${marker.id}`, { method: "DELETE" });
      showToast(t("deletedToast"), "success");
      reload();
    } catch (error) {
      showToast(errorText(error, t("deleteError")), "error");
    }
  }

  const columns = [t("columns.title"), t("columns.time"), t("columns.location"), t("columns.source"), t("columns.photos"), ...(canManage ? [t("columns.actions")] : [])];
  return (
    <div className="grid time-markers">
      <div className="page-header">
        <div>
          <Link className="upload-history-back" href={"/events" as Route}>{t("backToEvents")}</Link>
          <h1 className="page-title">{t("title")}</h1>
          <p className="muted">{t("description")}</p>
        </div>
        <div className="table-toolbar-actions">
          {canManageSources ? <Link className="button-secondary" href={"/tenant-settings/external-sources" as Route}>{t("sourcesLink")}</Link> : null}
          {canManage ? (
            <>
              <button type="button" className="button-secondary" onClick={() => setDialog({ kind: "csv" })}>{t("csvImport")}</button>
              <button type="button" className="button-primary" onClick={() => setDialog({ kind: "create" })}>{t("create")}</button>
            </>
          ) : null}
        </div>
      </div>

      <div className="list-filter-row time-markers-filters">
        <SearchInput value={search} onChange={(value) => { setSearch(value); setOffset(0); }} placeholder={t("searchPlaceholder")} clearLabel={t("clearSearch")} />
        <label className="field-stack time-markers-scope">
          <span className="field-label">{t("filter.label")}</span>
          <Select value={scope} onChange={(event) => { setScope(event.target.value); setOffset(0); }}>
            <option value="all">{t("filter.all")}</option>
            <option value="manual">{t("filter.manual")}</option>
            {sources.map((source) => <option key={source.id} value={source.id}>{source.title}</option>)}
          </Select>
        </label>
      </div>

      <DataTable
        columns={columns}
        emptyMessage={loading ? t("loading") : t(search.trim() || scope !== "all" ? "emptyFiltered" : "empty")}
        footer={<Pagination offset={offset} limit={PAGE_SIZE} total={total} onOffsetChange={setOffset} />}
      >
        {items.map((marker) => (
          <tr key={marker.id}>
            <td>
              <span className="time-markers-name">{marker.title}</span>
              {marker.kind === "period" ? <Badge variant="info" className="time-markers-kind">{t("kind.period")}</Badge> : null}
            </td>
            <td>{formatMarkerRange(marker)}</td>
            <td>{marker.location ?? "—"}</td>
            <td>
              {marker.source_title
                ? (marker.url ? <a href={marker.url} target="_blank" rel="noopener noreferrer">{marker.source_title}</a> : marker.source_title)
                : t(marker.origin === "csv" ? "origin.csv" : "origin.manual")}
            </td>
            <td>
              {marker.photo_count > 0
                ? <Link href={`/photos/activities/${marker.id}` as Route}>{t("photosLink", { count: marker.photo_count })}</Link>
                : t("noPhotos")}
            </td>
            {canManage ? (
              <td>
                {marker.editable ? (
                  <div className="table-actions table-actions-start">
                    <button type="button" className="button-secondary" onClick={() => setDialog({ kind: "edit", marker })}>{t("edit")}</button>
                    <button type="button" className="button-danger" onClick={() => void remove(marker)}>{t("delete")}</button>
                  </div>
                ) : <span className="muted">{t("managedExternally")}</span>}
              </td>
            ) : null}
          </tr>
        ))}
      </DataTable>

      {dialog?.kind === "create" || dialog?.kind === "edit" ? (
        <MarkerDialog
          marker={dialog.kind === "edit" ? dialog.marker : null}
          errorText={errorText}
          onClose={() => setDialog(null)}
          onSaved={() => { setDialog(null); showToast(t("savedToast"), "success"); reload(); }}
        />
      ) : null}
      {dialog?.kind === "csv" ? (
        <CsvDialog
          errorText={errorText}
          onClose={() => setDialog(null)}
          onImported={(result) => {
            setDialog(null);
            showToast(t("csv.importedToast", { created: result.created, skipped: result.skipped + result.invalid }), "success");
            setOffset(0);
            reload();
          }}
        />
      ) : null}
    </div>
  );
}

type ErrorText = (error: unknown, fallback: string) => string;

function MarkerDialog({ marker, errorText, onClose, onSaved }: { marker: TimeMarker | null; errorText: ErrorText; onClose: () => void; onSaved: () => void }) {
  const t = useTranslations("photos.activities");
  const [title, setTitle] = useState(marker?.title ?? "");
  const [allDay, setAllDay] = useState(marker?.all_day ?? false);
  const [startDate, setStartDate] = useState(marker?.starts_at.slice(0, 10) ?? "");
  const [startTime, setStartTime] = useState(marker && !marker.all_day ? marker.starts_at.slice(11, 16) : "");
  // Ganztägig: letzter Tag (inklusiv); das Backend speichert das Ende exklusiv (Folgetag 00:00).
  const [endDate, setEndDate] = useState(marker ? (marker.all_day ? lastAllDayDate(marker) : marker.ends_at.slice(0, 10)) : "");
  const [endTime, setEndTime] = useState(marker && !marker.all_day ? marker.ends_at.slice(11, 16) : "");
  const [location, setLocation] = useState(marker?.location ?? "");
  const [description, setDescription] = useState(marker?.description ?? "");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const lastDay = endDate || startDate;
  const startsAt = allDay ? `${startDate}T00:00` : `${startDate}T${startTime}`;
  const endsAt = allDay ? `${lastDay ? shiftIsoDay(lastDay, 1) : ""}T00:00` : `${lastDay}T${endTime}`;
  const complete = title.trim().length > 0 && startDate !== "" && (allDay || (startTime !== "" && endTime !== ""));
  const ordered = complete && endsAt > startsAt;

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (busy || !ordered) return;
    setBusy(true);
    setError(null);
    try {
      await browserApiFetch<TimeMarker>(marker ? `/api/time-markers/${marker.id}` : "/api/time-markers", {
        method: marker ? "PATCH" : "POST",
        body: JSON.stringify({
          title: title.trim(), starts_at: startsAt, ends_at: endsAt, all_day: allDay,
          kind: allDay ? "period" : marker && marker.kind !== "period" ? marker.kind : "activity",
          location: location.trim() || null, description: description.trim() || null,
        }),
      });
      onSaved();
    } catch (caught) {
      setError(errorText(caught, t("saveError")));
      setBusy(false);
    }
  }

  return (
    <Modal open title={t(marker ? "editTitle" : "createTitle")} description={t("form.description")} onClose={onClose}>
      <form className="section-stack" onSubmit={(event) => void submit(event)}>
        <label className="field-stack">
          <span className="field-label">{t("form.title")}</span>
          <input type="text" value={title} onChange={(event) => setTitle(event.target.value)} maxLength={300} required disabled={busy} />
        </label>
        <label className="checkbox-row">
          <input type="checkbox" checked={allDay} onChange={(event) => setAllDay(event.target.checked)} disabled={busy} />
          <span>{t("form.allDay")}</span>
        </label>
        <div className="two-col">
          <label className="field-stack">
            <span className="field-label">{t("form.startDate")}</span>
            <DateInput value={startDate} onChange={setStartDate} disabled={busy} aria-label={t("form.startDate")} />
          </label>
          <label className="field-stack">
            <span className="field-label">{t(allDay ? "form.lastDate" : "form.endDate")}</span>
            <DateInput value={endDate} onChange={setEndDate} min={startDate || undefined} disabled={busy} aria-label={t(allDay ? "form.lastDate" : "form.endDate")} />
          </label>
        </div>
        {allDay ? null : (
          <div className="two-col">
            <label className="field-stack">
              <span className="field-label">{t("form.startTime")}</span>
              <TimeInput value={startTime} onChange={setStartTime} disabled={busy} aria-label={t("form.startTime")} />
            </label>
            <label className="field-stack">
              <span className="field-label">{t("form.endTime")}</span>
              <TimeInput value={endTime} onChange={setEndTime} disabled={busy} aria-label={t("form.endTime")} />
            </label>
          </div>
        )}
        {complete && !ordered ? <StatusBanner tone="warning" message={t("errors.end_before_start")} /> : null}
        <label className="field-stack">
          <span className="field-label">{t("form.location")}</span>
          <input type="text" value={location} onChange={(event) => setLocation(event.target.value)} maxLength={200} disabled={busy} />
        </label>
        <label className="field-stack">
          <span className="field-label">{t("form.notes")}</span>
          <textarea value={description} onChange={(event) => setDescription(event.target.value)} maxLength={2000} rows={3} disabled={busy} />
        </label>
        {error ? <StatusBanner tone="error" message={error} /> : null}
        <div className="modal-actions">
          <button type="button" className="button-ghost" onClick={onClose} disabled={busy}>{t("cancel")}</button>
          <button type="submit" className="button-primary" disabled={busy || !ordered}>{t("save")}</button>
        </div>
      </form>
    </Modal>
  );
}

function csvRequest(file: File) {
  const body = new FormData();
  body.append("file", file);
  return { method: "POST", body, timeoutMs: LONG_RUNNING_TIMEOUT_MS };
}

function CsvDialog({ errorText, onClose, onImported }: { errorText: ErrorText; onClose: () => void; onImported: (result: CsvImportResult) => void }) {
  const t = useTranslations("photos.activities");
  const [file, setFile] = useState<File | null>(null);
  const [preview, setPreview] = useState<CsvPreview | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function choose(chosen: File | null) {
    setFile(chosen);
    setPreview(null);
    setError(null);
    if (!chosen) return;
    setBusy(true);
    try {
      setPreview(await browserApiFetch<CsvPreview>("/api/time-markers/import-csv/preview", csvRequest(chosen)));
    } catch (caught) {
      setError(errorText(caught, t("csv.previewError")));
    } finally {
      setBusy(false);
    }
  }

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (busy || !file || !preview || preview.valid === 0) return;
    setBusy(true);
    setError(null);
    try {
      onImported(await browserApiFetch<CsvImportResult>("/api/time-markers/import-csv", csvRequest(file)));
    } catch (caught) {
      setError(errorText(caught, t("csv.importError")));
      setBusy(false);
    }
  }

  const problems = preview?.rows.filter((row) => row.error) ?? [];
  return (
    <Modal open title={t("csv.title")} description={t("csv.description")} onClose={onClose} size="wide">
      <form className="section-stack" onSubmit={(event) => void submit(event)}>
        <label className="field-stack">
          <span className="field-label">{t("csv.file")}</span>
          <input type="file" accept=".csv,text/csv" disabled={busy} onChange={(event) => void choose(event.target.files?.[0] ?? null)} />
          <span className="field-help">{t("csv.fileHint")}</span>
        </label>
        {preview ? (
          <>
            <p className="muted" role="status">{t("csv.summary", { valid: preview.valid, invalid: preview.invalid })}</p>
            {problems.length > 0 ? (
              <ul className="time-markers-csv-problems">
                {problems.slice(0, 20).map((row) => (
                  <li key={row.line}>
                    {t("csv.problemLine", { line: row.line })}{" "}
                    {t(`csv.rowErrors.${row.error && ROW_ERRORS.has(row.error) ? row.error : "unknown"}`)}
                  </li>
                ))}
              </ul>
            ) : null}
            <DataTable columns={[t("columns.title"), t("columns.time"), t("columns.location")]} emptyMessage={t("csv.noValidRows")}>
              {preview.rows.filter((row) => !row.error && row.starts_at && row.ends_at).slice(0, 20).map((row) => (
                <tr key={row.line}>
                  <td>{row.title}</td>
                  <td>{formatMarkerRange({ starts_at: row.starts_at ?? "", ends_at: row.ends_at ?? "", all_day: row.all_day })}</td>
                  <td>{row.location ?? "—"}</td>
                </tr>
              ))}
            </DataTable>
          </>
        ) : null}
        {error ? <StatusBanner tone="error" message={error} /> : null}
        <div className="modal-actions">
          <button type="button" className="button-ghost" onClick={onClose} disabled={busy}>{t("cancel")}</button>
          <button type="submit" className="button-primary" disabled={busy || !preview || preview.valid === 0}>
            {preview ? t("csv.importCount", { count: preview.valid }) : t("csv.import")}
          </button>
        </div>
      </form>
    </Modal>
  );
}
