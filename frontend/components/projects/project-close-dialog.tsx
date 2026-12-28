"use client";

import { useEffect, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { Badge, type BadgeVariant } from "@/components/ui/badge";
import { LoadState } from "@/components/ui/load-state";
import { Modal } from "@/components/ui/modal";
import { useToast } from "@/contexts/toast-context";
import { browserApiFetch } from "@/lib/api/client";
import { apiErrorMessage } from "@/lib/api/error-message";
import { formatMoney } from "@/lib/utils/format";

import { hoursLabel } from "./project-overview-tab";
import type { ProjectCloseCheck, ProjectRead, ProjectTab } from "./types";

type Row = { key: string; tone: BadgeVariant; text: string; tab?: ProjectTab; action?: string };

/**
 * «Projekt abschliessen» (Brief 69): Prüfliste mit Ampel je Zeile (offene Pendenzen, Zeit im Entwurf/eingereicht,
 * noch nicht verrechnete Leistungen, offene Rechnungen und Lieferantenrechnungen). Zeit, die noch nicht freigegeben
 * ist, sperrt den Abschluss - danach ist die Zeit eingefroren. Offene Pendenzen dürfen offen bleiben.
 */
export function ProjectCloseDialog({
  project,
  currency,
  onClose,
  onClosed,
  onOpenTab,
}: {
  project: ProjectRead;
  currency: string;
  onClose: () => void;
  onClosed: (project: ProjectRead) => void;
  onOpenTab: (tab: ProjectTab) => void;
}) {
  const t = useTranslations("projects");
  const locale = useLocale();
  const showToast = useToast();
  const [check, setCheck] = useState<ProjectCloseCheck | null>(null);
  const [failed, setFailed] = useState(false);
  const [round, setRound] = useState(0);
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    setFailed(false);
    browserApiFetch<ProjectCloseCheck>(`/api/projects/${project.id}/close-check`)
      .then((result) => setCheck(result ?? null))
      .catch(() => setFailed(true));
  }, [project.id, round]);

  const rows: Row[] = [];
  if (check) {
    rows.push(check.todos_open
      ? { key: "todos", tone: "warning", text: t("close.todosOpen", { count: check.todos_open }), tab: "todos", action: t("close.view") }
      : { key: "todos", tone: "success", text: t("close.todosDone") });
    if (check.time_draft != null && check.time_submitted != null) {
      if (check.time_draft) rows.push({ key: "draft", tone: "danger", text: t("close.timeDraft", { count: check.time_draft }), tab: "time", action: t("close.view") });
      if (check.time_submitted) rows.push({ key: "submitted", tone: "danger", text: t("close.timeSubmitted", { count: check.time_submitted }), tab: "time", action: t("close.view") });
      if (!check.time_draft && !check.time_submitted) rows.push({ key: "time", tone: "success", text: t("close.timeDone") });
    }
    if (check.unbilled_rappen != null) {
      rows.push(check.unbilled_rappen > 0 || (check.unbilled_minutes ?? 0) > 0
        ? {
            key: "unbilled", tone: "warning", tab: "finances", action: t("close.bill"),
            text: t("close.unbilled", { hours: hoursLabel(check.unbilled_minutes ?? 0), amount: formatMoney(check.unbilled_rappen / 100, currency, locale, { currencyFirst: true }) }),
          }
        : { key: "unbilled", tone: "success", text: t("close.billedAll") });
    }
    if (check.invoices_open != null) {
      rows.push(check.invoices_open
        ? { key: "invoices", tone: "info", text: t("close.invoicesOpen", { count: check.invoices_open }), tab: "finances", action: t("close.view") }
        : { key: "invoices", tone: "success", text: t("close.invoicesDone") });
    }
    if (check.supplier_invoices_open) {
      rows.push({ key: "supplier", tone: "info", text: t("close.supplierOpen", { count: check.supplier_invoices_open }) });
    }
  }

  async function submit() {
    setBusy(true);
    try {
      const saved = await browserApiFetch<ProjectRead>(`/api/projects/${project.id}/close`, {
        method: "POST", body: JSON.stringify({ reason: reason.trim() || null, lock_version: project.lock_version }),
      });
      if (saved) {
        showToast(t("close.done"), "success");
        onClosed(saved);
      }
    } catch (error) {
      showToast(apiErrorMessage(error, t, "errors", t("errors.saveFailed")), "error");
    } finally {
      setBusy(false);
    }
  }

  return (
    <Modal open size="m" title={t("close.title")} description={project.title} onClose={onClose}>
      <div className="project-close">
        {!check ? (
          <LoadState failed={failed} onRetry={() => setRound((value) => value + 1)} />
        ) : (
          <ul className="project-close-list">
            {rows.map((row) => (
              <li key={row.key} className="project-close-row">
                <Badge variant={row.tone} dot>{t(`close.tone.${row.tone}`)}</Badge>
                <span className="project-close-text">{row.text}</span>
                {row.tab && row.action ? (
                  <button type="button" className="button-secondary button-ghost" onClick={() => { onClose(); onOpenTab(row.tab as ProjectTab); }}>
                    {row.action}
                  </button>
                ) : null}
              </li>
            ))}
          </ul>
        )}
        <label className="field-stack">
          <span className="field-label">{t("close.reason")}</span>
          <textarea value={reason} maxLength={2000} rows={3} onChange={(event) => setReason(event.target.value)} />
          <span className="field-help">{t("close.reasonHelp")}</span>
        </label>
        <p className="muted">{t("close.frozen")}</p>
      </div>
      <div className="modal-actions">
        {check?.blocked ? <span className="field-error project-dialog-note" id="project-close-blocked">{t("close.blocked")}</span> : null}
        <button type="button" className="button-ghost" onClick={onClose}>{t("dialog.cancel")}</button>
        <button
          type="button"
          className="button-primary"
          disabled={!check || check.blocked || busy}
          aria-describedby={check?.blocked ? "project-close-blocked" : undefined}
          onClick={() => void submit()}
        >
          {t("close.submit")}
        </button>
      </div>
    </Modal>
  );
}
