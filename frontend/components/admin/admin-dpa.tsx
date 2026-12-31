"use client";

import Link from "next/link";
import type { Route } from "next";
import { FormEvent, useEffect, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { AdminCallout } from "@/components/admin/admin-callout";
import { ActionIcon } from "@/components/ui/action-icons";
import { Badge } from "@/components/ui/badge";
import { DataTable, DataToolbar } from "@/components/ui/data-table";
import { DateInput } from "@/components/ui/date-input";
import { FilterTabs } from "@/components/ui/filter-tabs";
import { Modal, ModalSaveForm } from "@/components/ui/modal";
import { Pagination } from "@/components/ui/pagination";
import { Switch } from "@/components/ui/switch";
import { useConfirm } from "@/contexts/confirm-context";
import { useToast } from "@/contexts/toast-context";
import { stepUpFetch } from "@/lib/admin-step-up";
import { browserApiFetch } from "@/lib/api/client";
import { DPA_ACCEPTANCE_STATUSES, type AdminDpaAcceptanceStatus } from "@/lib/admin/legal";
import { formatDate, formatDateTime, formatInteger, formatTimestampDate } from "@/lib/utils/format";

export type AdminDpaVersion = {
  id: string;
  version: string;
  valid_from: string;
  title: string;
  source_ref: string | null;
  /** «Was ist neu?» (1.10), kurze Änderungsübersicht */
  change_summary: string | null;
  content_sha256: string;
  published_at: string | null;
  created_at: string;
  is_current: boolean;
  acceptance_count: number;
};

type AdminDpaVersionDetail = AdminDpaVersion & { body_markdown: string };

export type { AdminDpaAcceptanceStatus };

export type AdminDpaAcceptances = {
  items: { tenant_id: string; tenant_name: string; version: string | null; accepted_at: string | null; accepted_role: string | null; is_current: boolean }[];
  total: number;
  offset: number;
  limit: number;
  counts: { tenants: number; accepted_any: number; accepted_current: number };
  current_version: string | null;
};

type Form = { id: string | null; version: string; validFrom: string; title: string; sourceRef: string; changeSummary: string; body: string };

const API = "/api/admin/dpa";
const EMPTY: Form = { id: null, version: "", validFrom: "", title: "", sourceRef: "", changeSummary: "", body: "" };
const VERSION_PATTERN = /^[0-9A-Za-z][0-9A-Za-z._-]{0,31}$/;
const BODY_MAX = 200000;

function errorText(error: unknown, fallback: string): string {
  return error instanceof Error && error.message ? error.message : fallback;
}

/** Prüfsumme kurz zum Wiedererkennen: «c90d…3381» (die volle steht in der Ansicht). */
export function shortHash(hash: string): string {
  return hash.length > 12 ? `${hash.slice(0, 4)}…${hash.slice(-4)}` : hash; // i18n-ok: Kurzform einer Prüfsumme
}

/** Heutiges Datum als JJJJ-MM-TT in der lokalen Zeitzone (Vergleich mit valid_from). */
function todayIso(): string {
  const now = new Date();
  const pad = (value: number) => String(value).padStart(2, "0");
  return `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}`; // i18n-ok: ISO-Datum für den Vergleich
}

type VersionState = "draft" | "current" | "planned" | "published";

function versionState(item: AdminDpaVersion, today: string): VersionState {
  if (!item.published_at) return "draft";
  if (item.is_current) return "current";
  return item.valid_from > today ? "planned" : "published";
}

function percent(part: number, total: number): number {
  return total > 0 ? Math.round((part / total) * 100) : 0;
}

/** Vertragstext als Datei speichern (kein Server-Export: der Text ist öffentlich für Organisationen
 * und enthält keine Personendaten). */
function downloadMarkdown(version: string, body: string) {
  const url = URL.createObjectURL(new Blob([body], { type: "text/markdown;charset=utf-8" }));
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = `avv-${version}.md`; // i18n-ok: Dateiname
  anchor.click();
  URL.revokeObjectURL(url);
}

// Plattform-Admin › Rechtliches › Auftragsbearbeitungsvertrag: Stand der aktuellen Version,
// Versionen (Entwurf → veröffentlicht, unveränderlich) und die Annahmen je Organisation.
export function AdminDpa({
  initialVersions,
  initialAcceptances,
  initialStatus = "all",
  onStatusChange,
  onChange,
}: {
  initialVersions: AdminDpaVersion[];
  initialAcceptances: AdminDpaAcceptances;
  /** Filter der Annahmen (steht in der URL, siehe AdminLegal) */
  initialStatus?: AdminDpaAcceptanceStatus;
  onStatusChange?: (status: AdminDpaAcceptanceStatus) => void;
  /** Meldet den neuen Stand, damit ein Reiterwechsel ihn nicht verliert */
  onChange?: (state: { versions: AdminDpaVersion[]; acceptances: AdminDpaAcceptances }) => void;
}) {
  const t = useTranslations("admin.dpa");
  const tCommon = useTranslations("common");
  const locale = useLocale();
  const toast = useToast();
  const confirm = useConfirm();
  const [versions, setVersions] = useState(initialVersions);
  const [acceptances, setAcceptances] = useState(initialAcceptances);
  const [status, setStatus] = useState<AdminDpaAcceptanceStatus>(initialStatus);
  const [form, setForm] = useState<Form | null>(null);
  const [viewing, setViewing] = useState<AdminDpaVersionDetail | null>(null);
  const [publishing, setPublishing] = useState<AdminDpaVersion | null>(null);
  // 1.10: Mail an die Vereins-Admins beim Veröffentlichen (Standard an) und Empfängerkreis vorab
  const [notify, setNotify] = useState(true);
  const [recipients, setRecipients] = useState<{ tenants: number; recipients: number } | null>(null);
  const [busy, setBusy] = useState(false);
  const today = todayIso();

  useEffect(() => {
    onChange?.({ versions, acceptances });
  }, [versions, acceptances, onChange]);

  useEffect(() => {
    if (!publishing) return;
    setNotify(true);
    setRecipients(null);
    const controller = new AbortController();
    browserApiFetch<{ tenants: number; recipients: number }>(`${API}/notify-preview`, { signal: controller.signal })
      .then(setRecipients)
      .catch(() => undefined);
    return () => controller.abort();
  }, [publishing]);

  const current = versions.find((item) => item.is_current) ?? null;
  const planned = versions
    .filter((item) => versionState(item, today) === "planned")
    .sort((a, b) => a.valid_from.localeCompare(b.valid_from))[0] ?? null;
  const hasPublished = versions.some((item) => item.published_at);
  const latestDraft = versions.filter((item) => !item.published_at).sort((a, b) => b.created_at.localeCompare(a.created_at))[0] ?? null;
  const { tenants, accepted_any: acceptedAny, accepted_current: acceptedCurrent } = acceptances.counts;
  const counts = { all: tenants, current: acceptedCurrent, outdated: Math.max(acceptedAny - acceptedCurrent, 0), none: Math.max(tenants - acceptedAny, 0) };
  const formValid = !!form && VERSION_PATTERN.test(form.version.trim()) && form.validFrom !== "" && form.title.trim() !== "" && form.body.trim() !== "";
  // Ist nichts veröffentlicht und liegt ein Entwurf bereit, ist «Veröffentlichen» die Hauptaktion
  const publishIsPrimary = !hasPublished && !!latestDraft;

  async function reloadVersions() {
    setVersions((await browserApiFetch<AdminDpaVersion[]>(`${API}/versions`)) ?? []);
  }

  async function loadAcceptances(nextStatus: AdminDpaAcceptanceStatus, offset: number) {
    try {
      const data = await browserApiFetch<AdminDpaAcceptances>(`${API}/acceptances?status=${nextStatus}&offset=${offset}&limit=${acceptances.limit}`);
      if (data) setAcceptances(data);
    } catch (error) {
      toast(errorText(error, t("loadFailed")), "error");
    }
  }

  function changeStatus(next: AdminDpaAcceptanceStatus) {
    setStatus(next);
    onStatusChange?.(next);
    void loadAcceptances(next, 0);
  }

  async function loadDetail(item: AdminDpaVersion): Promise<AdminDpaVersionDetail | null> {
    try {
      return await browserApiFetch<AdminDpaVersionDetail>(`${API}/versions/${item.id}`);
    } catch (error) {
      toast(errorText(error, t("loadFailed")), "error");
      return null;
    }
  }

  async function open(item: AdminDpaVersion) {
    const detail = await loadDetail(item);
    if (!detail) return;
    if (detail.published_at) {
      setViewing(detail);
      return;
    }
    setForm({ id: detail.id, version: detail.version, validFrom: detail.valid_from, title: detail.title, sourceRef: detail.source_ref ?? "", changeSummary: detail.change_summary ?? "", body: detail.body_markdown });
  }

  // «Neue Version daraus»: Text, Titel und Quelle einer veröffentlichten Version als neuer Entwurf
  function draftFrom(detail: AdminDpaVersionDetail) {
    setViewing(null);
    setForm({ ...EMPTY, title: detail.title, sourceRef: detail.source_ref ?? "", body: detail.body_markdown });
  }

  async function download(item: AdminDpaVersion) {
    const detail = await loadDetail(item);
    if (detail) downloadMarkdown(detail.version, detail.body_markdown);
  }

  async function save(event: FormEvent) {
    event.preventDefault();
    if (!form || !formValid || busy) return;
    setBusy(true);
    try {
      const shared = {
        valid_from: form.validFrom, title: form.title.trim(), body_markdown: form.body, source_ref: form.sourceRef.trim(),
        change_summary: form.changeSummary.trim(),
      };
      if (form.id) {
        await stepUpFetch("platform-settings", `${API}/versions/${form.id}`, { method: "PATCH", body: JSON.stringify(shared) });
      } else {
        await stepUpFetch("platform-settings", `${API}/versions`, {
          method: "POST", body: JSON.stringify({ ...shared, version: form.version.trim(), source_ref: shared.source_ref || null, change_summary: shared.change_summary || null }),
        });
      }
      await reloadVersions();
      setForm(null);
      toast(t("saved"), "success");
    } catch (error) {
      toast(errorText(error, t("saveFailed")), "error");
    } finally {
      setBusy(false);
    }
  }

  async function publish(event: FormEvent) {
    event.preventDefault();
    if (!publishing || busy) return;
    setBusy(true);
    try {
      const result = await stepUpFetch<AdminDpaVersionDetail & { notified_recipients: number | null }>(
        "platform-settings", `${API}/versions/${publishing.id}/publish`, { method: "POST", body: JSON.stringify({ notify }) },
      );
      setPublishing(null);
      await reloadVersions();
      await loadAcceptances(status, 0);
      toast(
        result?.notified_recipients != null ? t("publishedNotified", { count: result.notified_recipients }) : t("published"),
        "success",
      );
    } catch (error) {
      toast(errorText(error, t("saveFailed")), "error");
    } finally {
      setBusy(false);
    }
  }

  async function remove(item: AdminDpaVersion) {
    if (!(await confirm({ title: t("deleteTitle", { version: item.version }), message: t("deleteConfirm"), confirmLabel: t("deleteDraft"), tone: "danger" }))) return;
    try {
      await stepUpFetch("platform-settings", `${API}/versions/${item.id}`, { method: "DELETE", body: "" });
      await reloadVersions();
      toast(t("deleted"), "success");
    } catch (error) {
      toast(errorText(error, t("saveFailed")), "error");
    }
  }

  function badgeLabel(state: VersionState, item: AdminDpaVersion): string {
    if (state === "current") return t("status.current");
    if (state === "planned") return t("status.planned", { date: formatDate(item.valid_from) });
    return state === "published" ? t("status.published") : t("status.draft");
  }

  function badge(state: VersionState, item: AdminDpaVersion) {
    if (state === "current") return <Badge variant="success" dot>{t("status.current")}</Badge>;
    // Geplant: kurzes Badge, Datum darunter (das lange Badge sprengte die Tabelle bei 1440 px)
    if (state === "planned") return <><Badge variant="info">{t("status.published")}</Badge><div className="muted admin-legal-cell-sub">{t("status.from", { date: formatDate(item.valid_from) })}</div></>;
    if (state === "published") return <Badge variant="neutral">{t("status.published")}</Badge>;
    return <Badge variant="neutral">{t("status.draft")}</Badge>;
  }

  const bandItems: { key: AdminDpaAcceptanceStatus | "next"; label: string; value: string; tone: string }[] = [
    { key: "current", label: t("band.current"), value: t("band.currentValue", { count: counts.current, tenants, percent: percent(counts.current, tenants) }), tone: "success" },
    { key: "outdated", label: t("band.outdated"), value: t("band.tenants", { count: counts.outdated }), tone: "warning" },
    { key: "none", label: t("band.none"), value: t("band.tenants", { count: counts.none }), tone: "danger" },
    { key: "next", label: t("band.next"), value: planned ? t("band.nextValue", { version: planned.version, date: formatDate(planned.valid_from) }) : t("band.noNext"), tone: "info" },
  ];

  return (
    <div className="grid">
      {current ? (
        <section className="admin-legal-band" aria-labelledby="admin-legal-band-title">
          <div className="admin-legal-band-summary">
            <span className="admin-legal-eyebrow"><span className="admin-legal-dot" aria-hidden="true" />{t("band.eyebrow")}</span>
            <h2 id="admin-legal-band-title" className="admin-legal-band-title">{t("band.label", { version: current.version })}</h2>
            <p className="admin-legal-band-text">
              {t("band.text", { date: formatDate(current.valid_from) })}
              {planned ? ` ${t("band.textNext", { next: planned.version, version: current.version, date: formatDate(planned.valid_from) })}` : ""}
            </p>
            <span className="muted admin-legal-band-as-of">{t("band.checksum", { hash: shortHash(current.content_sha256) })}</span>
          </div>
          <div className="admin-legal-band-items">
            {bandItems.map((item) => {
              const body = (
                <>
                  <span className="admin-legal-band-item-label"><span className={`admin-legal-dot admin-legal-dot-${item.tone}`} aria-hidden="true" />{item.label}</span>
                  <strong className="admin-legal-band-item-value">{item.value}</strong>
                </>
              );
              return item.key === "next" ? (
                <div key={item.key} className="admin-legal-band-item">{body}</div>
              ) : (
                <button
                  key={item.key}
                  type="button"
                  className="admin-legal-band-item admin-legal-band-item-button"
                  aria-pressed={status === item.key}
                  onClick={() => changeStatus(item.key as AdminDpaAcceptanceStatus)}
                >
                  {body}
                </button>
              );
            })}
          </div>
        </section>
      ) : (
        <AdminCallout
          tone="warning"
          title={hasPublished ? t("noCurrent.title") : t("nothingPublished.title")}
          actions={latestDraft && !hasPublished ? (
            <>
              <button type="button" className="button-secondary" onClick={() => void open(latestDraft)}>{t("nothingPublished.viewDraft")}</button>
              <button type="button" className="button-primary" onClick={() => setPublishing(latestDraft)}>{t("publish")}</button>
            </>
          ) : undefined}
        >
          {hasPublished
            ? t("noCurrent.text", { date: planned ? formatDate(planned.valid_from) : "–" })
            : latestDraft ? t("nothingPublished.textDraft", { version: latestDraft.version }) : t("nothingPublished.text")}
        </AdminCallout>
      )}

      <DataToolbar
        title={t("versions.title")}
        description={t("versions.description")}
        actions={<button type="button" className={publishIsPrimary ? "button-secondary" : "button-primary"} onClick={() => setForm(EMPTY)}>{t("newDraft")}</button>}
      />
      <DataTable density="compact"
        columns={[t("columns.version"), t("columns.title"), { key: "validFrom", label: t("columns.validFrom") }, t("columns.status"), t("columns.acceptances"), t("columns.checksum"), t("columns.actions")]}
        emptyMessage={t("empty")}
        className="admin-legal-versions"
      >
        {versions.map((item) => {
          const state = versionState(item, today);
          return (
            <tr key={item.id} className={state === "current" ? "admin-legal-row-current" : undefined}>
              <td>
                <button type="button" className="table-row-link" onClick={() => void open(item)}>{t("versionLabel", { version: item.version })}</button>
                <div className="muted admin-legal-cell-sub">
                  {item.published_at ? t("publishedOn", { date: formatTimestampDate(item.published_at) }) : t("createdOn", { date: formatTimestampDate(item.created_at) })}
                </div>
              </td>
              <td>{item.title}</td>
              <td className="num">{formatDate(item.valid_from)}</td>
              <td>{badge(state, item)}</td>
              <td>
                {state === "draft" ? <span className="muted">–</span> : (
                  <div className="admin-legal-share">
                    <span>{t("acceptanceShare", { count: item.acceptance_count, tenants })}</span>
                    <span className="admin-legal-meter" aria-hidden="true">
                      <span className="admin-legal-meter-fill" style={{ width: `${percent(item.acceptance_count, tenants)}%` }} />
                    </span>
                  </div>
                )}
              </td>
              <td><code className="admin-legal-mono" title={state === "draft" ? undefined : item.content_sha256}>{state === "draft" ? "–" : shortHash(item.content_sha256)}</code></td>
              <td>
                <span className="admin-legal-row-actions">
                  {state === "draft" ? (
                    <>
                      <button type="button" className="button-secondary" onClick={() => setPublishing(item)}>{t("publish")}</button>
                      <button type="button" className="button-icon-soft button-icon-soft-danger" aria-label={t("deleteFor", { version: item.version })} title={t("deleteDraft")} onClick={() => void remove(item)}>
                        <ActionIcon name="delete" />
                      </button>
                    </>
                  ) : (
                    <button type="button" className="button-icon-soft" aria-label={t("downloadFor", { version: item.version })} title={t("download")} onClick={() => void download(item)}>
                      <ActionIcon name="download" />
                    </button>
                  )}
                </span>
              </td>
            </tr>
          );
        })}
      </DataTable>

      {hasPublished ? (
        <div className="admin-split admin-split-narrow-first">
          <section className="card admin-side-card" aria-labelledby="admin-legal-meter-title">
            <h3 id="admin-legal-meter-title" className="admin-side-card-title">{t("meter.title")}</h3>
            <div className="admin-legal-meter-value">{t("meter.value", { percent: percent(counts.current, tenants) })}</div>
            <p className="muted admin-legal-meter-sub">{current ? t("meter.sub", { version: current.version }) : t("meter.subNone")}</p>
            <div className="admin-legal-stack" aria-hidden="true">
              <span className="admin-legal-stack-part admin-legal-stack-success" style={{ width: `${percent(counts.current, tenants)}%` }} />
              <span className="admin-legal-stack-part admin-legal-stack-warning" style={{ width: `${percent(counts.outdated, tenants)}%` }} />
            </div>
            <ul className="admin-legal-legend">
              {(["current", "outdated", "none"] as const).map((key) => (
                <li key={key}>
                  <span className={`admin-legal-dot admin-legal-dot-${key === "current" ? "success" : key === "outdated" ? "warning" : "neutral"}`} aria-hidden="true" />
                  <span>{t(`meter.${key}`)}</span>
                  <strong>{formatInteger(counts[key], locale)}</strong>
                </li>
              ))}
            </ul>
          </section>
          <div className="grid">
            <DataToolbar title={t("acceptances.title")} description={t("acceptances.description")} />
            <FilterTabs
              value={status}
              onChange={changeStatus}
              options={DPA_ACCEPTANCE_STATUSES.map((value) => ({ value, label: t(`acceptances.filter.${value}`), count: counts[value] }))}
            />
            <DataTable density="compact"
              columns={[t("acceptances.columns.tenant"), t("acceptances.columns.version"), { key: "acceptedAt", label: t("acceptances.columns.acceptedAt") }, t("acceptances.columns.role"), t("acceptances.columns.state")]}
              emptyMessage={status === "all" ? t("acceptances.empty") : t("acceptances.emptyFiltered")}
            >
              {acceptances.items.map((item) => (
                <tr key={item.tenant_id}>
                  <td><Link className="table-row-link" href={`/admin/tenants/${item.tenant_id}` as Route}>{item.tenant_name}</Link></td>
                  <td><code className="admin-legal-mono">{item.version ?? "–"}</code></td>
                  <td className="num">{item.accepted_at ? formatDateTime(item.accepted_at, locale) : "–"}</td>
                  <td>{item.accepted_role ?? "–"}</td>
                  <td>
                    {item.version === null ? <Badge variant="neutral">{t("acceptances.state.none")}</Badge>
                      : item.is_current ? <Badge variant="success" dot>{t("acceptances.state.current")}</Badge>
                      : <Badge variant="warning">{t("acceptances.state.outdated")}</Badge>}
                  </td>
                </tr>
              ))}
            </DataTable>
            <Pagination offset={acceptances.offset} limit={acceptances.limit} total={acceptances.total} onOffsetChange={(offset) => void loadAcceptances(status, offset)} />
          </div>
        </div>
      ) : (
        <AdminCallout>{t("acceptances.afterPublish")}</AdminCallout>
      )}

      {/* Entwurf anlegen oder bearbeiten */}
      <Modal open={!!form} onClose={() => setForm(null)} title={form?.id ? t("form.editTitle", { version: form.version }) : t("form.createTitle")} description={t("form.eyebrow")} size="wide">
        {form ? (
          <ModalSaveForm className="grid" onSubmit={save}>
            <AdminCallout tone="info">{t("form.draftHint")}</AdminCallout>
            <div className="admin-legal-form-row">
              <label className="field-stack">
                <span className="field-label">{t("form.version")}</span>
                <input value={form.version} maxLength={32} disabled={!!form.id} autoFocus={!form.id} onChange={(event) => setForm({ ...form, version: event.target.value })} />
                <span className="field-help">{t("form.versionHelp")}</span>
              </label>
              <label className="field-stack">
                <span className="field-label">{t("form.validFrom")}</span>
                <DateInput value={form.validFrom} onChange={(value) => setForm({ ...form, validFrom: value })} />
              </label>
              <label className="field-stack">
                <span className="field-label">{t("form.title")}</span>
                <input value={form.title} maxLength={200} onChange={(event) => setForm({ ...form, title: event.target.value })} />
              </label>
            </div>
            <label className="field-stack">
              <span className="field-label">{t("form.sourceRef")}</span>
              <input className="admin-legal-mono-input" value={form.sourceRef} maxLength={300} onChange={(event) => setForm({ ...form, sourceRef: event.target.value })} />
              <span className="field-help">{t("form.sourceRefHelp")}</span>
            </label>
            <label className="field-stack">
              <span className="field-label">{t("form.changeSummary")}</span>
              <textarea rows={3} maxLength={2000} value={form.changeSummary} onChange={(event) => setForm({ ...form, changeSummary: event.target.value })} />
              <span className="field-help">{t("form.changeSummaryHelp")}</span>
            </label>
            <label className="field-stack">
              <span className="field-label">{t("form.body")}</span>
              <textarea className="admin-dpa-body" value={form.body} rows={16} maxLength={BODY_MAX} onChange={(event) => setForm({ ...form, body: event.target.value })} />
              <span className="field-help">
                {t("form.bodyHelp")} {t("form.length", { count: form.body.length, max: BODY_MAX })}
              </span>
            </label>
            <p className="field-help">{t("stepUpNote")}</p>
            <div className="modal-actions">
              <button type="button" className="button-ghost" onClick={() => setForm(null)}>{tCommon("cancel")}</button>
              <button type="submit" className="button-primary" data-modal-save disabled={busy || !formValid}>{t("form.save")}</button>
            </div>
          </ModalSaveForm>
        ) : null}
      </Modal>

      {/* Veröffentlichte Version ansehen (unveränderlich) */}
      <Modal
        open={!!viewing}
        onClose={() => setViewing(null)}
        title={viewing ? t("form.viewTitle", { version: viewing.version }) : ""}
        description={viewing ? `${t("form.eyebrow")} · ${badgeLabel(versionState(viewing, today), viewing)}` : undefined}
        size="wide"
      >
        {viewing ? (
          <div className="grid">
            <AdminCallout>{t("form.publishedHint")}</AdminCallout>
            <dl className="admin-key-value">
              <div><dt>{t("form.validFrom")}</dt><dd>{formatDate(viewing.valid_from)}</dd></div>
              <div><dt>{t("view.published")}</dt><dd>{viewing.published_at ? formatDateTime(viewing.published_at, locale) : "–"}</dd></div>
              <div><dt>{t("columns.acceptances")}</dt><dd>{t("view.acceptances", { count: viewing.acceptance_count })}</dd></div>
              <div><dt>{t("view.source")}</dt><dd>{viewing.source_ref ? <code>{viewing.source_ref}</code> : "–"}</dd></div>
              <div><dt>{t("form.changeSummary")}</dt><dd className="legal-notice-message">{viewing.change_summary ?? "–"}</dd></div>
              <div><dt>{t("view.checksum")}</dt><dd><code>{viewing.content_sha256}</code></dd></div>
            </dl>
            <section className="grid" aria-labelledby="admin-legal-view-body">
              <h3 id="admin-legal-view-body" className="admin-side-card-title">{t("view.body")}</h3>
              <pre className="admin-legal-code">{viewing.body_markdown}</pre>
            </section>
            <div className="modal-actions">
              <button type="button" className="button-secondary" onClick={() => downloadMarkdown(viewing.version, viewing.body_markdown)}>{t("download")}</button>
              <button type="button" className="button-secondary" onClick={() => draftFrom(viewing)}>{t("view.newFrom")}</button>
              <button type="button" className="button-primary" onClick={() => setViewing(null)}>{tCommon("close")}</button>
            </div>
          </div>
        ) : null}
      </Modal>

      {/* Veröffentlichen: nicht umkehrbar, mit Passkey */}
      <Modal open={!!publishing} onClose={() => setPublishing(null)} title={publishing ? t("publishDialog.title", { version: publishing.version }) : ""}>
        {publishing ? (
          <ModalSaveForm className="grid" onSubmit={publish}>
            <dl className="admin-key-value">
              <div><dt>{t("columns.version")}</dt><dd>{publishing.version}</dd></div>
              <div><dt>{t("columns.validFrom")}</dt><dd>{formatDate(publishing.valid_from)}</dd></div>
              <div><dt>{t("view.checksum")}</dt><dd><code title={publishing.content_sha256}>{shortHash(publishing.content_sha256)}</code></dd></div>
            </dl>
            <AdminCallout tone="warning" title={t("publishDialog.irreversible")}>
              <p>{publishing.valid_from > today
                ? t("publishDialog.textFuture", { date: formatDate(publishing.valid_from), tenants })
                : t("publishDialog.textNow", { tenants })}</p>
              <p className="prose">{t("publishDialog.legalCheck")}</p>
            </AdminCallout>
            <div className="grid">
              <span className="field-label">{t("form.changeSummary")}</span>
              {publishing.change_summary
                ? <p className="legal-notice-message prose">{publishing.change_summary}</p>
                : <p className="muted">{t("publishDialog.noChangeSummary")}</p>}
            </div>
            <Switch
              checked={notify}
              onChange={setNotify}
              label={t("publishDialog.notify")}
              help={recipients
                ? t("publishDialog.notifyHelp", { tenants: recipients.tenants, recipients: recipients.recipients })
                : t("publishDialog.notifyHelpUnknown")}
            />
            <p className="field-help">{t("stepUpNote")}</p>
            <div className="modal-actions">
              <button type="button" className="button-ghost" onClick={() => setPublishing(null)}>{tCommon("cancel")}</button>
              <button type="submit" className="button-primary" data-modal-save disabled={busy}>{t("publishDialog.confirm")}</button>
            </div>
          </ModalSaveForm>
        ) : null}
      </Modal>

    </div>
  );
}

