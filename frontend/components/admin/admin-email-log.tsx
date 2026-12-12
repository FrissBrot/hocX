"use client";

import { useEffect, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { Badge } from "@/components/ui/badge";
import { DataTable, DataToolbar } from "@/components/ui/data-table";
import { FilterTabs } from "@/components/ui/filter-tabs";
import { Pagination } from "@/components/ui/pagination";
import { SearchInput } from "@/components/ui/search-input";
import { Select } from "@/components/ui/select";
import { StatTile } from "@/components/ui/stat-tile";
import { useConfirm } from "@/contexts/confirm-context";
import { useToast } from "@/contexts/toast-context";
import { browserApiFetch } from "@/lib/api/client";
import { apiErrorCode } from "@/lib/api/error-message";
import { formatDateTime, formatInteger } from "@/lib/utils/format";
import { NotificationLogEntry, NotificationLogPage } from "@/types/api";

const PAGE_SIZE = 50;

type StatusFilter = "all" | NotificationLogEntry["status"];

const STATUS_BADGE: Record<NotificationLogEntry["status"], "success" | "info" | "danger" | "neutral"> = {
  sent: "success",
  pending: "info",
  failed: "danger",
  skipped: "neutral",
};

// Arten für den Filter «Art»: alle Arten aus backend/app/notifications/catalog.py (KINDS), in
// fachlicher Reihenfolge. Die Beschriftung kommt aus emailLog.kinds - eine neue Art hier und in
// allen Sprachen ergänzen, sonst steht im Protokoll ihr Rohcode.
const KINDS = [
  "todo.assigned", "todo.due_soon", "todo.overdue", "todo.reminder_manual", "todo.submission_done", "fine.upcoming", "fine.issued", "submission.withdrawn",
  "account.invite", "account.password_reset", "account.email_change", "account.login_confirm", "account.passkey_reset",
  "security.password_changed", "security.mfa_added", "security.mfa_removed", "security.passkey_reset_notice", "security.email_change_requested", "security.email_changed",
  "security.login_new_device", "security.mfa_not_completed", "security.login_suspicious", "security.failed_attempts",
  "security.login_after_lockout", "security.password_breached", "security.incident_notice",
  "export.ready", "export.failed", "cloud_import.needs_reauth", "cloud_import.done", "cloud_import.failed", "integration.paused",
  "claude.connection_created", "claude.connection_widened", "claude.connection_revoked", "claude.connection_expiring", "claude.daily_limit",
  "platform.announcement", "platform.charge_reminder", "platform.subprocessors_changed", "platform.dpa_published", "platform.privacy_breach",
  "platform.nonprofit_lapsed", "platform.nonprofit_expiring",
] as const;
const KPI_STATUSES = ["sent", "pending", "failed", "skipped"] as const;

/** Versandprotokoll aller E-Mails (GET /api/admin/notifications/log): wer, was, wann, Ergebnis. */
export function AdminEmailLog() {
  const t = useTranslations("admin.emailLog");
  const locale = useLocale();
  const [status, setStatus] = useState<StatusFilter>("all");
  const [search, setSearch] = useState("");
  const [query, setQuery] = useState("");
  const [offset, setOffset] = useState(0);
  const [kind, setKind] = useState("");
  const [page, setPage] = useState<NotificationLogPage>({ items: [], total: 0 });
  const [loading, setLoading] = useState(true);
  const [reload, setReload] = useState(0);
  const [retrying, setRetrying] = useState<string | null>(null);
  const confirm = useConfirm();
  const showToast = useToast();

  // «Erneut senden» (1.10): nur fehlgeschlagene Mails; der Versand-Loop prüft Einstellungen und
  // Rechte beim Versand wie immer neu. Der Mailinhalt wird nicht gespeichert und erscheint nirgends.
  async function retry(entry: NotificationLogEntry) {
    const ok = await confirm({ title: t("retry.title"), message: t("retry.confirm", { name: entry.recipient_name }), confirmLabel: t("retry.button") });
    if (!ok) return;
    setRetrying(entry.id);
    try {
      await browserApiFetch(`/api/admin/notifications/log/${encodeURIComponent(entry.id)}/retry`, { method: "POST" });
      showToast(t("retry.done"), "success");
      setReload((value) => value + 1);
    } catch (error) {
      showToast(apiErrorCode(error) === "not_failed" ? t("retry.notFailed") : error instanceof Error ? error.message : t("retry.failed"), "error");
    } finally {
      setRetrying(null);
    }
  }

  // Suche erst nach einer kurzen Tipp-Pause abschicken
  useEffect(() => {
    const timer = setTimeout(() => {
      setQuery(search.trim());
      setOffset(0);
    }, 300);
    return () => clearTimeout(timer);
  }, [search]);

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    const params = new URLSearchParams({ limit: String(PAGE_SIZE), offset: String(offset) });
    if (status !== "all") params.set("status", status);
    if (kind) params.set("kind", kind);
    if (query) params.set("search", query);
    browserApiFetch<NotificationLogPage>(`/api/admin/notifications/log?${params.toString()}`)
      .then((result) => {
        if (!cancelled && result) setPage(result);
      })
      .catch(() => {
        // vorherige Seite stehen lassen statt die Tabelle zu leeren
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [status, kind, query, offset, reload]);

  // Arten wie «todo.due_soon»: Punkte würde next-intl als Verschachtelung lesen
  const label = (group: "kinds" | "reasons", key: string) => {
    const path = `${group}.${key.replace(/\./g, "_")}`;
    return t.has(path) ? t(path) : key;
  };

  return (
    <div className="grid">
      <DataToolbar title={t("title")} description={t("description")} />
      {page.counts ? (
        <section className="admin-kpi-row" aria-label={t("kpis.title")}>
          {KPI_STATUSES.map((value) => (
            <StatTile key={value} label={t(`status.${value}`)} value={formatInteger(page.counts?.[value] ?? 0, locale)} hint={value === "skipped" ? t("kpis.skippedHint") : undefined} />
          ))}
        </section>
      ) : null}
      <FilterTabs
        options={[
          { value: "all", label: t("status.all") },
          { value: "sent", label: t("status.sent") },
          { value: "pending", label: t("status.pending") },
          { value: "failed", label: t("status.failed") },
          { value: "skipped", label: t("status.skipped") },
        ]}
        value={status}
        onChange={(value) => {
          setStatus(value);
          setOffset(0);
        }}
      />
      <article className="card admin-filter-grid">
        <label className="field-stack">
          <span className="field-label">{t("searchLabel")}</span>
          <SearchInput value={search} onChange={setSearch} placeholder={t("searchPlaceholder")} />
        </label>
        <label className="field-stack">
          <span className="field-label">{t("colKind")}</span>
          <Select
            value={kind}
            onChange={(event) => {
              setKind(event.target.value);
              setOffset(0);
            }}
          >
            <option value="">{t("status.all")}</option>
            {KINDS.map((value) => (
              <option key={value} value={value}>{label("kinds", value)}</option>
            ))}
          </Select>
        </label>
      </article>
      <DataTable density="compact"
        columns={[t("colTime"), t("colTenant"), t("colRecipient"), t("colKind"), t("colStatus"), { key: "actions", label: t("colActions") }]}
        emptyMessage={loading ? t("loading") : status !== "all" || kind || query ? t("emptyFiltered") : t("empty")}
      >
        {page.items.map((entry) => (
          <tr key={entry.id}>
            <td>
              {formatDateTime(entry.sent_at ?? entry.deliver_after, locale)}
              {!entry.sent_at && entry.status === "pending" ? <div className="muted">{t("plannedHint")}</div> : null}
            </td>
            <td>{entry.tenant_name}</td>
            <td>
              <div>{entry.recipient_name}</div>
              {entry.recipient_email ? <div className="muted">{entry.recipient_email}</div> : null}
            </td>
            <td>{label("kinds", entry.kind)}</td>
            <td>
              <Badge variant={STATUS_BADGE[entry.status]}>{t(`status.${entry.status}`)}</Badge>
              {entry.skip_reason ? <div className="muted">{label("reasons", entry.skip_reason)}</div> : null}
              {entry.last_error && entry.status !== "sent" ? <div className="muted">{entry.last_error}</div> : null}
              {entry.attempts > 1 ? <div className="muted">{t("attempts", { count: entry.attempts })}</div> : null}
            </td>
            <td>
              {entry.can_retry ? (
                <button
                  type="button"
                  className="button-secondary"
                  disabled={retrying === entry.id}
                  aria-label={t("retry.buttonFor", { name: entry.recipient_name })}
                  onClick={() => void retry(entry)}
                >
                  {t("retry.button")}
                </button>
              ) : null}
            </td>
          </tr>
        ))}
      </DataTable>
      <Pagination offset={offset} limit={PAGE_SIZE} total={page.total} onOffsetChange={setOffset} />
    </div>
  );
}
