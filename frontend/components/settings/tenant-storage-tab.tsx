"use client";

import { useEffect, useId, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { TrashModal } from "@/components/files/trash-modal";
import { MediaSettingsSection } from "@/components/settings/media-settings";
import { TextRecognitionCard } from "@/components/settings/text-recognition-card";
import { LazyPackageRequestPanel } from "@/components/settings/package-request-lazy";
import { CATEGORY_COLORS, categoryHints, categoryLabels } from "@/components/storage/storage-usage-view";
import { Badge } from "@/components/ui/badge";
import { DataTable } from "@/components/ui/data-table";
import { StatusBanner } from "@/components/ui/status-banner";
import { browserApiFetch } from "@/lib/api/client";
import { formatFileSize } from "@/lib/utils/format";
import type { StorageCategoryKey, StorageHistoryRead, StorageJumpRead, StorageUsageRead, TenantSubscription } from "@/types/api";

/** Ab diesem Anteil am Kontingent gilt der Speicher als «fast voll» (wie STORAGE_WARN_RATIO im Backend). */
export const STORAGE_WARN_RATIO = 0.85;

type Props = {
  subscription: TenantSubscription;
  storageUsage: StorageUsageRead | null;
  canManageMedia: boolean;
  canOpenTrash: boolean;
  /** settings.manage: «Paket anfragen» (1.17 B2) */
  canRequestPackages?: boolean;
};

/** Anteil am Kontingent (0–1+), oder null ohne Kontingent. */
export function storageShare(usedBytes: number, quotaBytes: number | null): number | null {
  return quotaBytes ? usedBytes / quotaBytes : null;
}

/**
 * Reiter «Speicher» von Abo & Nutzung (1.11): wofür der Platz gebraucht wird (Ring + Tabelle je
 * Kategorie), woraus sich das Kontingent zusammensetzt, Verlauf 12 Monate mit Prognose aus der
 * täglichen Messung, Video-Einstellung «Abspielkopien» und der Weg zu mehr Platz.
 */
export function TenantStorageTab({ subscription, storageUsage, canManageMedia, canOpenTrash, canRequestPackages = false }: Props) {
  const [history, setHistory] = useState<StorageHistoryRead | null>(null);
  const [historyFailed, setHistoryFailed] = useState(false);

  useEffect(() => {
    let cancelled = false;
    browserApiFetch<StorageHistoryRead>("/api/storage/history")
      .then((data) => { if (!cancelled) setHistory(data); })
      .catch(() => { if (!cancelled) setHistoryFailed(true); });
    return () => {
      cancelled = true;
    };
  }, []);

  const usedBytes = storageUsage?.total_bytes ?? subscription.storage_used_bytes ?? 0;
  const quotaBytes = storageUsage?.quota_bytes ?? null;
  const share = storageShare(usedBytes, quotaBytes);
  const nearlyFull = share !== null && share >= STORAGE_WARN_RATIO;

  return (
    <div className="tenant-abo-stack">
      <StorageCompositionCard subscription={subscription} storageUsage={storageUsage} usedBytes={usedBytes} quotaBytes={quotaBytes} nearlyFull={nearlyFull} />
      <StorageTrendCard history={history} failed={historyFailed} usedBytes={usedBytes} quotaBytes={quotaBytes} />
      <TextRecognitionCard />
      <div className="tenant-abo-columns">
        <MediaCard canManageMedia={canManageMedia} />
        <MoreStorageCard nearlyFull={nearlyFull} canOpenTrash={canOpenTrash} canRequestPackages={canRequestPackages} />
      </div>
    </div>
  );
}

function StorageCompositionCard({
  subscription,
  storageUsage,
  usedBytes,
  quotaBytes,
  nearlyFull,
}: {
  subscription: TenantSubscription;
  storageUsage: StorageUsageRead | null;
  usedBytes: number;
  quotaBytes: number | null;
  nearlyFull: boolean;
}) {
  const t = useTranslations("tenantSettings.storageTab");
  const tStorage = useTranslations("storage");
  const locale = useLocale();
  const labels = categoryLabels(tStorage);
  const hints = categoryHints(tStorage);
  const titleId = useId();
  const categories = (storageUsage?.categories ?? []).filter((category) => category.bytes > 0).sort((a, b) => b.bytes - a.bytes);
  const denominator = Math.max(quotaBytes ?? 0, usedBytes, 1);
  const freeBytes = quotaBytes !== null ? Math.max(quotaBytes - usedBytes, 0) : null;
  const trashBytes = storageUsage?.categories.find((category) => category.key === "trash")?.bytes ?? 0;
  const percent = quotaBytes ? Math.round((usedBytes / quotaBytes) * 100) : null;
  const size = (bytes: number) => formatFileSize(bytes, locale);
  const pct = (bytes: number) => (quotaBytes ? t("percent", { value: Math.round((bytes / quotaBytes) * 100) }) : "");
  const planBytes = subscription.included_storage_bytes ?? 0;
  const packageBytes = subscription.package_storage_bytes ?? 0;
  const composition = planBytes + packageBytes;

  return (
    <section className="card tenant-storage-card" aria-labelledby={titleId}>
      <div className="tenant-plan-head tenant-storage-head">
        <div className="tenant-plan-title">
          <span className="eyebrow">{t("eyebrow")}</span>
          <h2 id={titleId} className="tenant-charges-heading">{t("title")}</h2>
        </div>
        {nearlyFull ? <Badge variant="warning" dot>{t("nearlyFull")}</Badge> : null}
      </div>
      <div className="tenant-storage-split">
        <div className="tenant-storage-donut-wrap">
          <StorageDonut
            categories={categories.map((category) => ({ key: category.key, bytes: category.bytes }))}
            denominator={denominator}
            label={t("donutLabel", {
              used: size(usedBytes),
              quota: quotaBytes !== null ? size(quotaBytes) : t("noQuota"),
              parts: categories.map((category) => `${labels[category.key]} ${size(category.bytes)}`).join(", "),
            })}
          />
          <div className="tenant-storage-donut-center" aria-hidden="true">
            <strong className={nearlyFull ? "tenant-storage-warn-text" : undefined}>{size(usedBytes)}</strong>
            <span className="muted">{quotaBytes !== null ? t("ofQuota", { size: size(quotaBytes) }) : t("noQuota")}</span>
            {percent !== null ? <span className="muted">{t("percentUsed", { value: percent })}</span> : null}
          </div>
        </div>
        <div className="table-shell tenant-storage-table">
          <table className="data-table">
            <caption className="visually-hidden">{t("tableCaption")}</caption>
            <thead>
              <tr>
                <th scope="col">{t("columnCategory")}</th>
                <th scope="col" className="tenant-storage-num">{t("columnSize")}</th>
                {quotaBytes ? <th scope="col" className="tenant-storage-num tenant-storage-share">{t("columnShare")}</th> : null}
              </tr>
            </thead>
            <tbody>
              {categories.length === 0 ? (
                <tr>
                  <td colSpan={quotaBytes ? 3 : 2} className="muted">{t("empty")}</td>
                </tr>
              ) : null}
              {categories.map((category) => (
                <tr key={category.key}>
                  <td>
                    <span className="storage-legend-dot" style={{ background: CATEGORY_COLORS[category.key] }} />
                    {labels[category.key]}
                    <div className="muted storage-legend-hint">{hints[category.key]}</div>
                  </td>
                  <td className="tenant-storage-num">{size(category.bytes)}</td>
                  {quotaBytes ? <td className="tenant-storage-num tenant-storage-share muted">{pct(category.bytes)}</td> : null}
                </tr>
              ))}
              {freeBytes !== null ? (
                <tr>
                  <td>
                    <span className="storage-legend-dot tenant-storage-free-dot" />
                    {t("free")}
                    <div className="muted storage-legend-hint">{t("freeHint")}</div>
                  </td>
                  <td className="tenant-storage-num">{size(freeBytes)}</td>
                  {quotaBytes ? <td className="tenant-storage-num tenant-storage-share muted">{pct(freeBytes)}</td> : null}
                </tr>
              ) : null}
            </tbody>
          </table>
        </div>
      </div>
      {quotaBytes !== null ? (
        <div className="tenant-storage-quota">
          <div className="tenant-storage-quota-head">
            <strong>{t("quotaTitle", { size: size(quotaBytes) })}</strong>
            {trashBytes > 0 ? <span className="muted">{t("trashNote", { size: size(trashBytes) })}</span> : null}
          </div>
          {composition > 0 ? (
            <>
              <div className="tenant-storage-quota-bar" aria-hidden="true">
                <div className="tenant-storage-quota-plan" style={{ width: `${(planBytes / composition) * 100}%` }} />
                {packageBytes > 0 ? <div className="tenant-storage-quota-package" style={{ width: `${(packageBytes / composition) * 100}%` }} /> : null}
              </div>
              <ul className="tenant-storage-quota-legend">
                <li><span className="storage-legend-dot tenant-storage-quota-plan" />{t("fromPlan", { size: size(planBytes) })}</li>
                {packageBytes > 0 ? <li><span className="storage-legend-dot tenant-storage-quota-package" />{t("fromPackages", { size: size(packageBytes) })}</li> : null}
              </ul>
            </>
          ) : null}
        </div>
      ) : null}
    </section>
  );
}

/** Ring je Kategorie (SVG, Umfang 100): Anteil am Kontingent bzw. am Verbrauch, wenn er darüber liegt. */
function StorageDonut({ categories, denominator, label }: { categories: { key: StorageCategoryKey; bytes: number }[]; denominator: number; label: string }) {
  let offset = 0;
  return (
    <svg className="tenant-storage-donut" viewBox="0 0 42 42" role="img" aria-label={label}>
      <circle className="tenant-storage-donut-track" cx="21" cy="21" r="15.915" />
      {categories.map((category) => {
        const part = (category.bytes / denominator) * 100;
        const visible = Math.max(part - 0.6, 0.3);
        const segment = (
          <circle
            key={category.key}
            className="tenant-storage-donut-segment"
            cx="21"
            cy="21"
            r="15.915"
            style={{ stroke: CATEGORY_COLORS[category.key] }}
            strokeDasharray={`${visible} ${100 - visible}`}
            strokeDashoffset={25 - offset}
          />
        );
        offset += part;
        return segment;
      })}
    </svg>
  );
}

/** Monatsname kurz in der UI-Sprache aus JJJJ-MM. */
function monthLabel(month: string, locale: string, withYear = false, long = false): string {
  const date = new Date(Number(month.slice(0, 4)), Number(month.slice(5, 7)) - 1, 1);
  return new Intl.DateTimeFormat(locale, withYear ? { month: "long", year: "numeric" } : { month: long ? "long" : "short" }).format(date);
}

/** «Der Sprung im Juli kommt vor allem von Fotos zum Termin «…» (8 GB).» - Titel nur, wenn das
 * Backend ihn für diese Person liefert (Rechte), sonst generisch. */
export function jumpSentence(
  t: (key: string, values?: Record<string, string | number>) => string,
  jump: StorageJumpRead,
  locale: string,
): string {
  return t(`jump.${jump.kind}`, {
    month: monthLabel(jump.month, locale, false, true),
    title: jump.title ?? "",
    named: jump.title ? "yes" : "no",
    size: formatFileSize(jump.bytes, locale),
  });
}

/** Text unter dem Verlauf: Reichweite, kein Wachstum oder noch zu wenig Messungen. */
export function trendNoteKey(history: StorageHistoryRead): { key: "noteMonthsLeft" | "noteFull" | "noteNoGrowth" | "noteNoForecast" | "noteNoQuota"; months?: number } {
  if (history.rate_bytes_per_month === null) return { key: "noteNoForecast" };
  if (history.rate_bytes_per_month <= 0) return { key: "noteNoGrowth" };
  if (history.quota_bytes === null || history.months_left === null) return { key: "noteNoQuota" };
  const months = Math.max(0, Math.round(history.months_left));
  return months < 1 ? { key: "noteFull" } : { key: "noteMonthsLeft", months };
}

function StorageTrendCard({ history, failed, usedBytes, quotaBytes }: { history: StorageHistoryRead | null; failed: boolean; usedBytes: number; quotaBytes: number | null }) {
  const t = useTranslations("tenantSettings.storageTab");
  const locale = useLocale();
  const summaryId = useId();
  const titleId = useId();
  const size = (bytes: number) => formatFileSize(bytes, locale);
  const points = history?.points ?? [];
  const note = history ? trendNoteKey(history) : null;
  const warn = note?.key === "noteFull" || (note?.key === "noteMonthsLeft" && (note.months ?? 99) <= 3);

  return (
    <section className="card tenant-storage-card" aria-labelledby={titleId}>
      <div className="tenant-plan-head tenant-storage-head">
        <div className="tenant-plan-title">
          <span className="eyebrow">{t("trendEyebrow")}</span>
          <h2 id={titleId} className="tenant-charges-heading">
            {history?.rate_bytes_per_month ? t("trendRate", { size: size(Math.abs(history.rate_bytes_per_month)), sign: history.rate_bytes_per_month > 0 ? "plus" : "minus" }) : t("trendTitle")}
          </h2>
        </div>
      </div>
      {failed ? <StatusBanner tone="error" message={t("trendLoadFailed")} /> : null}
      {history && points.length === 0 ? <p className="muted">{t("trendEmpty")}</p> : null}
      {history && points.length > 0 ? (
        <>
          <p id={summaryId} className="visually-hidden">
            {t("trendSummary", {
              from: monthLabel(points[0].month, locale, true),
              to: monthLabel(points[points.length - 1].month, locale, true),
              start: size(points[0].bytes),
              end: size(points[points.length - 1].bytes),
              quota: quotaBytes !== null ? size(quotaBytes) : t("noQuota"),
            })}
          </p>
          <StorageTrendChart history={history} usedBytes={usedBytes} quotaBytes={quotaBytes} describedBy={summaryId} locale={locale} quotaLabel={quotaBytes !== null ? t("quotaLine", { size: size(quotaBytes) }) : ""} />
          <details className="tenant-storage-trend-table">
            <summary>{t("showTable")}</summary>
            <DataTable columns={[t("columnMonth"), { key: "used", label: t("columnUsed"), numeric: true }]}>
              {points.map((point) => (
                <tr key={point.month}>
                  <td>{monthLabel(point.month, locale, true)}</td>
                  <td className="num num-end">{size(point.bytes)}</td>
                </tr>
              ))}
            </DataTable>
          </details>
        </>
      ) : null}
      {note ? (
        <p className={warn ? "tenant-storage-note tenant-storage-note-warn" : "tenant-storage-note"}>
          {t(note.key, { months: note.months ?? 0 })}
          {history?.jump ? <> {jumpSentence(t, history.jump, locale)}</> : null}
        </p>
      ) : null}
    </section>
  );
}

/** Fläche + Linie je Monat, Kontingent als Linie, Prognose gestrichelt (~1.6 Monate voraus). */
function StorageTrendChart({
  history,
  usedBytes,
  quotaBytes,
  describedBy,
  locale,
  quotaLabel,
}: {
  history: StorageHistoryRead;
  usedBytes: number;
  quotaBytes: number | null;
  describedBy: string;
  locale: string;
  quotaLabel: string;
}) {
  const points = history.points;
  const rate = history.rate_bytes_per_month ?? 0;
  const projected = usedBytes + Math.max(rate, 0) * 1.6;
  const top = Math.max(quotaBytes ?? 0, projected, ...points.map((point) => point.bytes), 1) * 1.08;
  const slots = 13; // 12 Monate + Platz für die Prognose
  const x = (index: number) => 46 + index * (280 / slots);
  const y = (value: number) => 170 - (value / top) * 150;
  const coords = points.map((point, index) => [x(index), y(point.bytes)] as const);
  const line = coords.map(([px, py], index) => `${index ? "L" : "M"}${px.toFixed(1)} ${py.toFixed(1)}`).join(" ");
  const last = coords[coords.length - 1];
  const area = `M${coords[0][0].toFixed(1)} 170 ${coords.map(([px, py]) => `L${px.toFixed(1)} ${py.toFixed(1)}`).join(" ")} L${last[0].toFixed(1)} 170 Z`;
  const showProjection = rate > 0;
  const projectionEnd = [x(points.length - 1 + 1.6), y(Math.min(projected, top))] as const;
  const grid = [0, top / 2, top / 1.08];
  return (
    <svg className="tenant-storage-trend" viewBox="0 0 340 190" role="img" aria-describedby={describedBy}>
      {grid.map((value) => (
        <g key={value}>
          <line className="tenant-storage-trend-grid" x1="46" x2="330" y1={y(value)} y2={y(value)} />
          <text className="tenant-storage-trend-axis" x="42" y={y(value) + 3} textAnchor="end">{formatFileSize(value, locale)}</text>
        </g>
      ))}
      {quotaBytes !== null ? (
        <g>
          <line className="tenant-storage-trend-quota" x1="46" x2="330" y1={y(quotaBytes)} y2={y(quotaBytes)} />
          <text className="tenant-storage-trend-axis" x="330" y={y(quotaBytes) - 4} textAnchor="end">{quotaLabel}</text>
        </g>
      ) : null}
      <path className="tenant-storage-trend-area" d={area} />
      <path className="tenant-storage-trend-line" d={line} />
      {showProjection ? (
        <path className="tenant-storage-trend-projection" d={`M${last[0].toFixed(1)} ${last[1].toFixed(1)} L${projectionEnd[0].toFixed(1)} ${projectionEnd[1].toFixed(1)}`} />
      ) : null}
      <circle className="tenant-storage-trend-dot" cx={last[0]} cy={last[1]} r="3" />
      {points.map((point, index) =>
        index % 2 === (points.length - 1) % 2 ? (
          <text key={point.month} className="tenant-storage-trend-axis" x={x(index)} y="184" textAnchor="middle">{monthLabel(point.month, locale)}</text>
        ) : null,
      )}
    </svg>
  );
}

function MediaCard({ canManageMedia }: { canManageMedia: boolean }) {
  const t = useTranslations("tenantSettings.storageTab");
  return (
    <section className="card tenant-storage-side-card">
      {canManageMedia ? (
        <>
          <p className="muted">{t("mediaIntro")}</p>
          <MediaSettingsSection showStatus />
        </>
      ) : (
        <>
          <div className="eyebrow">{t("mediaTitle")}</div>
          <p className="muted">{t("mediaNoPermission")}</p>
        </>
      )}
    </section>
  );
}

function MoreStorageCard({ nearlyFull, canOpenTrash, canRequestPackages }: { nearlyFull: boolean; canOpenTrash: boolean; canRequestPackages: boolean }) {
  const t = useTranslations("tenantSettings.storageTab");
  const [trashOpen, setTrashOpen] = useState(false);
  return (
    <section className={nearlyFull ? "card tenant-storage-side-card tenant-storage-more-warn" : "card tenant-storage-side-card"}>
      <div className="eyebrow">{t("moreTitle")}</div>
      <p className="muted">{t("moreText")}</p>
      {canRequestPackages ? <LazyPackageRequestPanel kind="storage" /> : null}
      {canOpenTrash ? (
        <div>
          <button type="button" className="button-secondary" onClick={() => setTrashOpen(true)}>
            {t("openTrash")}
          </button>
          {trashOpen ? <TrashModal open onClose={() => setTrashOpen(false)} onRestored={() => undefined} /> : null}
        </div>
      ) : null}
    </section>
  );
}
