"use client";

import { FormEvent, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { ActionMenu } from "@/components/ui/action-menu";
import { Badge } from "@/components/ui/badge";
import { DataTable, DataToolbar } from "@/components/ui/data-table";
import { DateInput } from "@/components/ui/date-input";
import { FilterTabs } from "@/components/ui/filter-tabs";
import { Modal, ModalSaveForm } from "@/components/ui/modal";
import { Pagination } from "@/components/ui/pagination";
import { StatusBanner } from "@/components/ui/status-banner";
import { useConfirm } from "@/contexts/confirm-context";
import { useToast } from "@/contexts/toast-context";
import { stepUpFetch } from "@/lib/admin-step-up";
import { browserApiFetch } from "@/lib/api/client";
import { formatDate, formatDateTime } from "@/lib/utils/format";

export type AdminDpaVersion = {
  id: string;
  version: string;
  valid_from: string;
  title: string;
  source_ref: string | null;
  content_sha256: string;
  published_at: string | null;
  created_at: string;
  is_current: boolean;
  acceptance_count: number;
};

type AdminDpaVersionDetail = AdminDpaVersion & { body_markdown: string };

export type AdminDpaAcceptanceStatus = "all" | "current" | "outdated" | "none";

export type AdminDpaAcceptances = {
  items: { tenant_id: string; tenant_name: string; version: string | null; accepted_at: string | null; accepted_role: string | null; is_current: boolean }[];
  total: number;
  offset: number;
  limit: number;
  counts: { tenants: number; accepted_any: number; accepted_current: number };
  current_version: string | null;
};

type Form = { id: string | null; version: string; validFrom: string; title: string; sourceRef: string; body: string; published: boolean };

const API = "/api/admin/dpa";
const EMPTY: Form = { id: null, version: "", validFrom: "", title: "", sourceRef: "", body: "", published: false };
const VERSION_PATTERN = /^[0-9A-Za-z][0-9A-Za-z._-]{0,31}$/;

function errorText(error: unknown, fallback: string): string {
  return error instanceof Error && error.message ? error.message : fallback;
}

// Plattform-Admin › Rechtliches: AVV-Versionen (Entwurf → veröffentlicht) und Übersicht der Annahmen.
export function AdminDpa({ initialVersions, initialAcceptances }: { initialVersions: AdminDpaVersion[]; initialAcceptances: AdminDpaAcceptances }) {
  const t = useTranslations("admin.dpa");
  const tCommon = useTranslations("common");
  const locale = useLocale();
  const toast = useToast();
  const confirm = useConfirm();
  const [versions, setVersions] = useState(initialVersions);
  const [acceptances, setAcceptances] = useState(initialAcceptances);
  const [status, setStatus] = useState<AdminDpaAcceptanceStatus>("all");
  const [form, setForm] = useState<Form | null>(null);
  const [busy, setBusy] = useState(false);
  const hasPublished = versions.some((item) => item.published_at);
  const formValid = !!form && VERSION_PATTERN.test(form.version.trim()) && form.validFrom !== "" && form.title.trim() !== "" && form.body.trim() !== "";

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

  async function open(item: AdminDpaVersion) {
    try {
      const detail = await browserApiFetch<AdminDpaVersionDetail>(`${API}/versions/${item.id}`);
      if (!detail) return;
      setForm({
        id: detail.id, version: detail.version, validFrom: detail.valid_from, title: detail.title, sourceRef: detail.source_ref ?? "",
        body: detail.body_markdown, published: !!detail.published_at,
      });
    } catch (error) {
      toast(errorText(error, t("loadFailed")), "error");
    }
  }

  async function save(event: FormEvent) {
    event.preventDefault();
    if (!form || form.published || !formValid || busy) return;
    setBusy(true);
    try {
      const shared = { valid_from: form.validFrom, title: form.title.trim(), body_markdown: form.body, source_ref: form.sourceRef.trim() };
      if (form.id) {
        await stepUpFetch("platform-settings", `${API}/versions/${form.id}`, { method: "PATCH", body: JSON.stringify(shared) });
      } else {
        await stepUpFetch("platform-settings", `${API}/versions`, {
          method: "POST", body: JSON.stringify({ ...shared, version: form.version.trim(), source_ref: shared.source_ref || null }),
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

  async function publish(item: AdminDpaVersion) {
    if (!(await confirm({ message: t("publishConfirm", { version: item.version }), confirmLabel: t("publish"), tone: "danger" }))) return;
    try {
      await stepUpFetch("platform-settings", `${API}/versions/${item.id}/publish`, { method: "POST", body: "" });
      await reloadVersions();
      await loadAcceptances(status, 0);
      toast(t("published"), "success");
    } catch (error) {
      toast(errorText(error, t("saveFailed")), "error");
    }
  }

  async function remove(item: AdminDpaVersion) {
    if (!(await confirm({ message: t("deleteConfirm", { version: item.version }), confirmLabel: t("delete"), tone: "danger" }))) return;
    try {
      await stepUpFetch("platform-settings", `${API}/versions/${item.id}`, { method: "DELETE", body: "" });
      await reloadVersions();
      toast(t("deleted"), "success");
    } catch (error) {
      toast(errorText(error, t("saveFailed")), "error");
    }
  }

  function badge(item: AdminDpaVersion) {
    if (item.is_current) return <Badge variant="success" dot>{t("status.current")}</Badge>;
    if (item.published_at) return <Badge variant="info">{t("status.published")}</Badge>;
    return <Badge variant="neutral">{t("status.draft")}</Badge>;
  }

  return (
    <div className="grid">
      <div className="page-header">
        <div>
          <h1 className="page-title">{t("pageTitle")}</h1>
          <p className="muted">{t("pageHint")}</p>
        </div>
        <button type="button" className="button-primary" onClick={() => setForm(EMPTY)}>{t("newDraft")}</button>
      </div>

      {!hasPublished ? <StatusBanner tone="neutral" message={t("nothingPublished")} /> : null}

      <DataTable
        columns={[t("columns.version"), t("columns.title"), t("columns.validFrom"), t("columns.status"), t("columns.acceptances"), t("columns.actions")]}
        emptyMessage={t("empty")}
      >
        {versions.map((item) => (
          <tr key={item.id}>
            <td><button type="button" className="table-row-link" onClick={() => void open(item)}>{item.version}</button></td>
            <td>{item.title}</td>
            <td>{formatDate(item.valid_from)}</td>
            <td>{badge(item)}</td>
            <td>{item.acceptance_count}</td>
            <td>
              <ActionMenu
                ariaLabel={t("actionsFor", { version: item.version })}
                items={[
                  { label: item.published_at ? t("view") : t("edit"), onClick: () => void open(item) },
                  ...(item.published_at ? [] : [
                    { label: t("publish"), onClick: () => void publish(item) },
                    { label: t("delete"), onClick: () => void remove(item), danger: true },
                  ]),
                ]}
              />
            </td>
          </tr>
        ))}
      </DataTable>

      <DataToolbar
        title={t("acceptances.title")}
        description={t("acceptances.summary", {
          current: acceptances.counts.accepted_current, any: acceptances.counts.accepted_any, tenants: acceptances.counts.tenants,
          version: acceptances.current_version ?? "–",
        })}
      />
      <FilterTabs
        value={status}
        onChange={(next) => {
          setStatus(next);
          void loadAcceptances(next, 0);
        }}
        options={(["all", "current", "outdated", "none"] as const).map((value) => ({ value, label: t(`acceptances.filter.${value}`) }))}
      />
      <DataTable
        columns={[t("acceptances.columns.tenant"), t("acceptances.columns.version"), t("acceptances.columns.acceptedAt"), t("acceptances.columns.role"), t("acceptances.columns.state")]}
        emptyMessage={t("acceptances.empty")}
      >
        {acceptances.items.map((item) => (
          <tr key={item.tenant_id}>
            <td>{item.tenant_name}</td>
            <td>{item.version ?? "–"}</td>
            <td>{item.accepted_at ? formatDateTime(item.accepted_at, locale) : "–"}</td>
            <td>{item.accepted_role ?? "–"}</td>
            <td>
              {item.version === null ? <Badge variant="neutral">{t("acceptances.state.none")}</Badge>
                : item.is_current ? <Badge variant="success">{t("acceptances.state.current")}</Badge>
                : <Badge variant="warning">{t("acceptances.state.outdated")}</Badge>}
            </td>
          </tr>
        ))}
      </DataTable>
      <Pagination offset={acceptances.offset} limit={acceptances.limit} total={acceptances.total} onOffsetChange={(offset) => void loadAcceptances(status, offset)} />

      <Modal
        open={!!form}
        onClose={() => setForm(null)}
        title={form?.published ? t("form.viewTitle", { version: form.version }) : form?.id ? t("form.editTitle", { version: form.version }) : t("form.createTitle")}
        size="wide"
      >
        {form ? (
          <ModalSaveForm className="grid" onSubmit={save}>
            <StatusBanner tone="neutral" message={form.published ? t("form.publishedHint") : t("form.draftHint")} />
            <div className="two-col">
              <label className="field-stack">
                <span className="field-label">{t("form.version")}</span>
                <input value={form.version} maxLength={32} disabled={!!form.id} autoFocus={!form.id} onChange={(event) => setForm({ ...form, version: event.target.value })} />
                <span className="field-help">{t("form.versionHelp")}</span>
              </label>
              <label className="field-stack">
                <span className="field-label">{t("form.validFrom")}</span>
                <DateInput value={form.validFrom} disabled={form.published} onChange={(value) => setForm({ ...form, validFrom: value })} />
              </label>
            </div>
            <label className="field-stack">
              <span className="field-label">{t("form.title")}</span>
              <input value={form.title} maxLength={200} disabled={form.published} onChange={(event) => setForm({ ...form, title: event.target.value })} />
            </label>
            <label className="field-stack">
              <span className="field-label">{t("form.sourceRef")}</span>
              <input value={form.sourceRef} maxLength={300} disabled={form.published} onChange={(event) => setForm({ ...form, sourceRef: event.target.value })} />
              <span className="field-help">{t("form.sourceRefHelp")}</span>
            </label>
            <label className="field-stack">
              <span className="field-label">{t("form.body")}</span>
              <textarea className="admin-dpa-body" value={form.body} rows={16} maxLength={200000} readOnly={form.published} onChange={(event) => setForm({ ...form, body: event.target.value })} />
              <span className="field-help">{t("form.bodyHelp")}</span>
            </label>
            <div className="modal-actions">
              <button type="button" className="button-ghost" onClick={() => setForm(null)}>{form.published ? tCommon("close") : tCommon("cancel")}</button>
              {form.published ? null : (
                <button type="submit" className="button-primary" data-modal-save disabled={busy || !formValid}>{t("form.save")}</button>
              )}
            </div>
          </ModalSaveForm>
        ) : null}
      </Modal>
    </div>
  );
}
