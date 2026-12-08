"use client";

import { FormEvent, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { BulkResultList } from "@/components/admin/bulk-selection";
import { Badge } from "@/components/ui/badge";
import { DataTable } from "@/components/ui/data-table";
import { Modal } from "@/components/ui/modal";
import { Select } from "@/components/ui/select";
import { StatusBanner } from "@/components/ui/status-banner";
import { useToast } from "@/contexts/toast-context";
import { stepUpFetch } from "@/lib/admin-step-up";
import { browserApiFetch } from "@/lib/api/client";
import { apiErrorCode } from "@/lib/api/error-message";
import { featureName } from "@/lib/feature-labels";
import { formatFileSize, formatRappen } from "@/lib/utils/format";
import type { AdminPlan, BulkAnnouncementPreview, BulkAnnouncementResult, BulkResult, BulkSubscriptionPreview } from "@/types/api";

/**
 * Sammelaktionen der Mandantenliste (1.10, Plan Admin-Panel §6.1): Plan ändern und Mitteilung an die
 * Vereins-Admins. Immer zuerst eine Vorschau (ohne Passkey), dann eine Ausführung mit einer
 * Passkey-Bestätigung für die ganze Aktion (Backend: require_step_up("tenant-bulk")).
 */

type ModalProps = { open: boolean; tenantIds: string[]; onClose: () => void; onDone: () => void };

export function BulkPlanModal({ open, tenantIds, plans, onClose, onDone }: ModalProps & { plans: AdminPlan[] }) {
  const t = useTranslations("admin.bulk.plan");
  const tCommon = useTranslations("admin.bulk");
  const tFeatures = useTranslations("common");
  const locale = useLocale();
  const showToast = useToast();
  const [planCode, setPlanCode] = useState("");
  const [preview, setPreview] = useState<BulkSubscriptionPreview | null>(null);
  const [result, setResult] = useState<BulkResult | null>(null);
  const [busy, setBusy] = useState(false);

  function reset() {
    setPlanCode("");
    setPreview(null);
    setResult(null);
  }

  function close() {
    if (busy) return;
    reset();
    onClose();
  }

  async function loadPreview(event: FormEvent) {
    event.preventDefault();
    if (!planCode) return;
    setBusy(true);
    try {
      setPreview(await browserApiFetch<BulkSubscriptionPreview>("/api/admin/tenants/bulk/subscription/preview", {
        method: "POST",
        body: JSON.stringify({ tenant_ids: tenantIds, plan_code: planCode }),
      }));
    } catch (error) {
      showToast(error instanceof Error ? error.message : t("previewFailed"), "error");
    } finally {
      setBusy(false);
    }
  }

  async function apply() {
    setBusy(true);
    try {
      const outcome = await stepUpFetch<BulkResult>("tenant-bulk", "/api/admin/tenants/bulk/subscription", {
        method: "POST",
        body: JSON.stringify({ tenant_ids: tenantIds, plan_code: planCode }),
      });
      setResult(outcome);
      showToast(t("done", { count: outcome.succeeded }), outcome.failed ? "info" : "success");
      onDone();
    } catch (error) {
      showToast(apiErrorCode(error) === "rate_limited" ? tCommon("rateLimited") : error instanceof Error ? error.message : t("failed"), "error");
    } finally {
      setBusy(false);
    }
  }

  const changing = preview ? preview.items.filter((item) => item.found && !item.unchanged) : [];
  const warnings = changing.filter((item) => item.exceeds_user_limit || item.exceeds_storage || item.read_only_features.length || item.removed_features.length).length;

  return (
    <Modal open={open} onClose={close} title={t("title")} description={t("description", { count: tenantIds.length })} size="wide">
      {result ? (
        <div className="grid">
          <StatusBanner tone={result.failed ? "warning" : "success"} message={t("resultSummary", { ok: result.succeeded, failed: result.failed })} />
          <BulkResultList items={result.items} />
          <div className="modal-actions">
            <button type="button" className="button-primary" onClick={close}>{tCommon("close")}</button>
          </div>
        </div>
      ) : (
        <form className="grid" onSubmit={loadPreview}>
          <label className="field-stack">
            <span className="field-label">{t("planLabel")}</span>
            <Select
              value={planCode}
              onChange={(event) => {
                setPlanCode(event.target.value);
                setPreview(null);
              }}
              disabled={busy}
            >
              <option value="">{t("planPlaceholder")}</option>
              {plans.map((plan) => (
                <option key={plan.code} value={plan.code}>{plan.name}</option>
              ))}
            </Select>
            <span className="field-help">{t("planHelp")}</span>
          </label>

          {preview ? (
            <>
              {warnings > 0 ? <StatusBanner tone="warning" message={t("warnings", { count: warnings })} /> : null}
              <DataTable density="compact" columns={[t("colTenant"), t("colChange"), { key: "price", label: t("colPrice"), numeric: true }, t("colEffects")]} emptyMessage={t("emptyPreview")}>
                {preview.items.map((item) => (
                  <tr key={item.id}>
                    <td>{item.name ?? tCommon("unknownEntry")}</td>
                    <td>
                      {!item.found ? (
                        <Badge variant="neutral">{tCommon("outcome.not_found")}</Badge>
                      ) : item.unchanged ? (
                        <Badge variant="neutral">{t("unchanged")}</Badge>
                      ) : (
                        <span>{t("change", { from: item.current_plan_name ?? t("noPlan"), to: preview.plan_name })}</span>
                      )}
                    </td>
                    <td className="admin-cell-number num num-end">
                      {item.found && item.new_price_rp !== null ? (
                        <>
                          {formatRappen(item.new_price_rp, locale)}
                          <div className="muted admin-cell-sub">{item.billing_cycle === "yearly" ? t("perYear") : t("perMonth")}</div>
                          {item.discount_percent > 0 ? <div className="muted admin-cell-sub">{t("discount", { percent: item.discount_percent })}</div> : null}
                        </>
                      ) : "—"}
                    </td>
                    <td>
                      {item.exceeds_user_limit ? (
                        <div><Badge variant="warning">{t("usersOver", { count: item.user_count, limit: item.new_user_limit ?? 0 })}</Badge></div>
                      ) : null}
                      {item.exceeds_storage ? (
                        <div>
                          <Badge variant="warning">
                            {t("storageOver", { used: formatFileSize(item.storage_used_bytes), quota: formatFileSize(item.new_storage_quota_bytes ?? 0) })}
                          </Badge>
                        </div>
                      ) : null}
                      {item.read_only_features.length ? (
                        <div className="muted">{t("readOnly", { features: item.read_only_features.map((code) => featureName(tFeatures, { code, name: code })).join(", ") })}</div>
                      ) : null}
                      {item.removed_features.length ? (
                        <div className="muted">{t("removed", { features: item.removed_features.map((code) => featureName(tFeatures, { code, name: code })).join(", ") })}</div>
                      ) : null}
                    </td>
                  </tr>
                ))}
              </DataTable>
            </>
          ) : null}

          <div className="modal-actions">
            <button type="button" className="button-ghost" onClick={close} disabled={busy}>{tCommon("cancel")}</button>
            {preview ? (
              <button type="button" className="button-primary" disabled={busy || changing.length === 0} onClick={() => void apply()}>
                {t("apply", { count: changing.length })}
              </button>
            ) : (
              <button type="submit" className="button-primary" disabled={busy || !planCode}>{tCommon("preview")}</button>
            )}
          </div>
        </form>
      )}
    </Modal>
  );
}

export function BulkAnnouncementModal({ open, tenantIds, onClose, onDone }: ModalProps) {
  const t = useTranslations("admin.bulk.announcement");
  const tCommon = useTranslations("admin.bulk");
  const showToast = useToast();
  const [subject, setSubject] = useState("");
  const [message, setMessage] = useState("");
  const [preview, setPreview] = useState<BulkAnnouncementPreview | null>(null);
  const [result, setResult] = useState<BulkAnnouncementResult | null>(null);
  const [busy, setBusy] = useState(false);

  function close() {
    if (busy) return;
    setSubject("");
    setMessage("");
    setPreview(null);
    setResult(null);
    onClose();
  }

  const body = () => JSON.stringify({ tenant_ids: tenantIds, subject: subject.trim(), message: message.trim() });

  async function loadPreview(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    try {
      setPreview(await browserApiFetch<BulkAnnouncementPreview>("/api/admin/tenants/bulk/announcement/preview", { method: "POST", body: body() }));
    } catch (error) {
      showToast(error instanceof Error ? error.message : t("previewFailed"), "error");
    } finally {
      setBusy(false);
    }
  }

  async function send() {
    setBusy(true);
    try {
      const outcome = await stepUpFetch<BulkAnnouncementResult>("tenant-bulk", "/api/admin/tenants/bulk/announcement", { method: "POST", body: body() });
      setResult(outcome);
      showToast(t("done", { count: outcome.recipients }), outcome.failed ? "info" : "success");
      onDone();
    } catch (error) {
      const code = apiErrorCode(error);
      showToast(
        code === "too_many_recipients" ? t("tooMany") : code === "rate_limited" ? t("rateLimited") : error instanceof Error ? error.message : t("failed"),
        "error",
      );
    } finally {
      setBusy(false);
    }
  }

  const tooMany = preview ? preview.total_recipients > preview.max_recipients : false;
  const valid = subject.trim().length > 0 && message.trim().length > 0;

  return (
    <Modal open={open} onClose={close} title={t("title")} description={t("description", { count: tenantIds.length })} size="wide">
      {result ? (
        <div className="grid">
          <StatusBanner tone={result.failed ? "warning" : "success"} message={t("resultSummary", { recipients: result.recipients, failed: result.failed })} />
          <BulkResultList items={result.items.filter((item) => item.outcome !== "unchanged")} />
          <div className="modal-actions">
            <button type="button" className="button-primary" onClick={close}>{tCommon("close")}</button>
          </div>
        </div>
      ) : (
        <form className="grid" onSubmit={loadPreview}>
          <label className="field-stack">
            <span className="field-label">{t("subject")}</span>
            <input
              value={subject}
              maxLength={150}
              disabled={busy}
              onChange={(event) => {
                setSubject(event.target.value);
                setPreview(null);
              }}
              required
            />
          </label>
          <label className="field-stack">
            <span className="field-label">{t("message")}</span>
            <textarea
              value={message}
              maxLength={4000}
              rows={7}
              disabled={busy}
              onChange={(event) => {
                setMessage(event.target.value);
                setPreview(null);
              }}
              required
            />
            <span className="field-help">{t("messageHelp")}</span>
          </label>

          {preview ? (
            <div className="grid">
              <StatusBanner
                tone={tooMany ? "error" : "info"}
                message={tooMany ? t("tooManyPreview", { count: preview.total_recipients, max: preview.max_recipients }) : t("recipients", { count: preview.total_recipients, tenants: preview.items.filter((item) => item.recipients > 0).length })}
              />
              {preview.items.some((item) => item.found && item.recipients === 0) ? (
                <p className="muted">{t("withoutRecipients", { names: preview.items.filter((item) => item.found && item.recipients === 0).map((item) => item.name).join(", ") })}</p>
              ) : null}
              <div className="admin-bulk-mail-preview" aria-label={t("sampleLabel")}>
                <div className="field-label">{t("sampleLabel")}</div>
                <strong>{preview.sample_subject}</strong>
                <pre>{preview.sample_text}</pre>
              </div>
            </div>
          ) : null}

          <div className="modal-actions">
            <button type="button" className="button-ghost" onClick={close} disabled={busy}>{tCommon("cancel")}</button>
            {preview ? (
              <button type="button" className="button-primary" disabled={busy || tooMany || preview.total_recipients === 0} onClick={() => void send()}>
                {t("send", { count: preview.total_recipients })}
              </button>
            ) : (
              <button type="submit" className="button-primary" disabled={busy || !valid}>{tCommon("preview")}</button>
            )}
          </div>
        </form>
      )}
    </Modal>
  );
}
