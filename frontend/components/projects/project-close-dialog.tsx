"use client";

import { useEffect, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { LoadState } from "@/components/ui/load-state";
import { Modal } from "@/components/ui/modal";
import { StatusBanner } from "@/components/ui/status-banner";
import { useToast } from "@/contexts/toast-context";
import { browserApiFetch } from "@/lib/api/client";
import { apiErrorMessage } from "@/lib/api/error-message";
import { formatMoney } from "@/lib/utils/format";

import { ProjectAmpel, projectNumber } from "./project-labels";
import { hoursLabel } from "./project-overview-tab";
import type { ProjectCloseCheck, ProjectRead, ProjectTab } from "./types";

type Level = "green" | "yellow" | "red" | "grey";
type Row = { key: string; level: Level; text: string; sub?: string; tab?: ProjectTab; action?: string };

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
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    setFailed(false);
    browserApiFetch<ProjectCloseCheck>(`/api/projects/${project.id}/close-check`)
      .then((result) => setCheck(result ?? null))
      .catch(() => setFailed(true));
  }, [project.id, round]);

  const money = (rappen: number) => formatMoney(rappen / 100, currency, locale, { currencyFirst: true });
  const rows: Row[] = [];
  if (check) {
    const timeOpen = Boolean(check.time_draft || check.time_submitted);
    if (check.time_draft != null && check.time_submitted != null) {
      // Nur Zeit, die noch nicht freigegeben ist, sperrt (rot); alles andere ist ein Hinweis
      if (check.time_draft) rows.push({ key: "draft", level: "red", text: t("close.timeDraft", { count: check.time_draft }), sub: t("close.timeDraftSub"), tab: "time", action: t("close.view") });
      if (check.time_submitted) rows.push({ key: "submitted", level: "red", text: t("close.timeSubmitted", { count: check.time_submitted }), sub: t("close.timeSubmittedSub"), tab: "time", action: t("close.view") });
      if (!timeOpen) rows.push({ key: "time", level: "green", text: t("close.timeDone") });
    }
    rows.push(check.todos_open
      ? { key: "todos", level: "yellow", text: t("close.todosOpen", { count: check.todos_open }), sub: t("close.todosOpenSub"), tab: "todos", action: t("close.view") }
      : { key: "todos", level: "green", text: t("close.todosDone") });
    if (check.unbilled_rappen != null) {
      rows.push(check.unbilled_rappen > 0 || (check.unbilled_minutes ?? 0) > 0
        ? {
            key: "unbilled", level: "yellow", tab: "finances", action: t("close.bill"), sub: t("close.unbilledSub"),
            text: t("close.unbilled", { hours: hoursLabel(check.unbilled_minutes ?? 0), amount: money(check.unbilled_rappen) }),
          }
        : { key: "unbilled", level: "green", text: t("close.billedAll") });
    }
    if (check.invoices_open != null) {
      rows.push(check.invoices_open
        ? { key: "invoices", level: "grey", text: t("close.invoicesOpen", { count: check.invoices_open }), tab: "finances", action: t("close.open") }
        : { key: "invoices", level: "green", text: t("close.invoicesDone") });
    }
    if (check.supplier_invoices_open != null) {
      rows.push(check.supplier_invoices_open
        ? { key: "supplier", level: "grey", text: t("close.supplierOpen", { count: check.supplier_invoices_open }) }
        : { key: "supplier", level: "green", text: t("close.supplierDone") });
    }
  }

  async function submit() {
    setBusy(true);
    try {
      const saved = await browserApiFetch<ProjectRead>(`/api/projects/${project.id}/close`, {
        method: "POST", body: JSON.stringify({ reason: null, lock_version: project.lock_version }),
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
    <Modal open size="m" title={t("close.title")} description={`${projectNumber(project.number)} · ${project.title}`} onClose={onClose}>
      <div className="project-close">
        {check?.blocked ? (
          <StatusBanner tone="error" message={t("close.blocked")} />
        ) : null}
        {!check ? (
          <LoadState failed={failed} onRetry={() => setRound((value) => value + 1)} />
        ) : (
          <ul className="project-close-list">
            {rows.map((row) => (
              <li key={row.key} className="project-close-row">
                <ProjectAmpel level={row.level} label={t(`close.level.${row.level}`)} hideLabel />
                <span className="projects-cell-main project-close-text">
                  <strong>{row.text}</strong>
                  {row.sub ? <span className="muted projects-cell-sub">{row.sub}</span> : null}
                </span>
                {row.tab && row.action ? (
                  <button type="button" className="button-secondary button-ghost" onClick={() => { onClose(); onOpenTab(row.tab as ProjectTab); }}>
                    {row.action}
                  </button>
                ) : null}
              </li>
            ))}
          </ul>
        )}
        <p className="muted">{t("close.frozen")}</p>
      </div>
      <div className="modal-actions">
        <button type="button" className="button-ghost" onClick={onClose}>{t("dialog.cancel")}</button>
        <button
          type="button"
          className="button-primary"
          disabled={!check || check.blocked || busy}
          onClick={() => void submit()}
        >
          {t("close.submit")}
        </button>
      </div>
    </Modal>
  );
}
