"use client";

// «Jahresrechnung erstellen» (Berichte-PDF, 1.18): erzeugt das Dokument vom Typ ``annual_accounts``
// (Titelblatt, Bilanz, Erfolgsrechnung, Unterschriftsfeld Revision) für das gewählte Buch und
// Geschäftsjahr über die bestehende Document-Engine. Die Werte sind beim Abschluss eingefroren
// (Snapshot); offene Jahre zeigen den Stand zum Stichtag. Kein eigener PDF-Renderer.

import { useEffect, useMemo, useRef, useState } from "react";
import { useTranslations } from "next-intl";

import { Modal } from "@/components/ui/modal";
import { StatusBanner } from "@/components/ui/status-banner";
import { useToast } from "@/contexts/toast-context";
import { browserApiBaseUrl } from "@/lib/api/client";
import { apiErrorMessage, DocumentRequest, DocumentTemplateInfo, previewDocument, renderDocument, studioApi } from "@/lib/documents/api";
import type { FinanceBook } from "@/types/api";

type Props = {
  open: boolean;
  onClose: () => void;
  book: FinanceBook | null;
  yearId: string | null;
  yearLabel: string | null;
  asOf: string;
};

export function AnnualAccountsDialog({ open, onClose, book, yearId, yearLabel, asOf }: Props) {
  const t = useTranslations("finances");
  const toast = useToast();
  const [templateId, setTemplateId] = useState<string | null>(null);
  const [noTemplate, setNoTemplate] = useState(false);
  const [pages, setPages] = useState<string[]>([]);
  const [pageCount, setPageCount] = useState(0);
  const [previewState, setPreviewState] = useState<"idle" | "loading" | "error">("loading");
  const [busy, setBusy] = useState(false);
  const loadedTemplate = useRef(false);

  const request = useMemo<DocumentRequest>(
    () => ({
      document_type: "annual_accounts",
      template_id: templateId,
      params: {
        ...(book ? { book_id: book.id } : {}),
        ...(yearId ? { fiscal_year_id: yearId } : {}),
        as_of: asOf,
      },
    }),
    [templateId, book, yearId, asOf]
  );

  // Standardvorlage für die Jahresrechnung einmal laden (geltende Zuweisung > Mandant > Plattform).
  useEffect(() => {
    if (!open || loadedTemplate.current) return;
    loadedTemplate.current = true;
    void studioApi
      .listTemplates({ documentType: "annual_accounts" })
      .then((loaded) => {
        const usable = (loaded ?? []).filter((item: DocumentTemplateInfo) => item.published_revision && item.status === "active");
        const chosen = usable.find((item) => item.is_default)?.id ?? usable[0]?.id ?? null;
        setTemplateId(chosen);
        setNoTemplate(chosen === null);
      })
      .catch((error) => {
        setNoTemplate(true);
        toast(apiErrorMessage(error, t("reports.annualFailed")), "error");
      });
    // t/toast sind während der Lebensdauer der Komponente unveränderlich
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open]);

  // Vorschau der Seiten (Titelblatt, Bilanz, Erfolgsrechnung, Revision)
  useEffect(() => {
    if (!open || !templateId) return;
    const controller = new AbortController();
    setPreviewState("loading");
    previewDocument(request, 4, controller.signal)
      .then((result) => {
        setPages(result.pages);
        setPageCount(result.page_count || result.pages.length);
        setPreviewState("idle");
      })
      .catch(() => {
        if (!controller.signal.aborted) setPreviewState("error");
      });
    return () => controller.abort();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, templateId, JSON.stringify(request)]);

  async function create() {
    setBusy(true);
    // Noch im Klick öffnen, damit der Browser das neue Fenster nicht blockiert
    const pdfWindow = window.open("/pdf-loading", "_blank");
    if (pdfWindow) pdfWindow.opener = null;
    try {
      const result = await renderDocument(request);
      const url = result.content_url ? `${browserApiBaseUrl}${result.content_url}` : null;
      if (url && pdfWindow && !pdfWindow.closed) pdfWindow.location.replace(url);
      else if (url) window.open(url, "_blank", "noopener,noreferrer");
      else pdfWindow?.close();
      toast(t("reports.annualCreated"), "success", url ? { onMessageClick: () => window.open(url, "_blank", "noopener,noreferrer") } : undefined);
      onClose();
    } catch (error) {
      pdfWindow?.close();
      toast(apiErrorMessage(error, t("reports.annualFailed")), "error");
    } finally {
      setBusy(false);
    }
  }

  const title = yearLabel ? t("reports.annualTitle", { year: yearLabel }) : t("reports.createAnnual");
  const footer = (
    <div className="export-footer-row">
      <p className="field-help">{t("reports.annualFiledNote")}</p>
      <div className="export-footer-actions">
        <button type="button" className="button-ghost" onClick={onClose}>
          {t("reports.cancel")}
        </button>
        <button type="button" className="button-primary" disabled={busy || !templateId} onClick={() => void create()}>
          {busy ? t("reports.annualWorking") : t("reports.annualCreate")}
        </button>
      </div>
    </div>
  );

  return (
    <Modal open={open} onClose={onClose} title={title} description={t("reports.annualDescription")} size="l" footer={footer}>
      <div className="finance-annual-dialog">
        {noTemplate ? (
          <StatusBanner tone="warning" message={t("reports.annualNoTemplate")} />
        ) : previewState === "error" ? (
          <StatusBanner tone="error" message={t("reports.annualPreviewFailed")} />
        ) : previewState === "loading" ? (
          <p className="muted">{t("reports.annualPreviewLoading")}</p>
        ) : (
          <>
            <p className="field-help">{t("reports.annualPages", { count: pageCount })}</p>
            <div className="studio-preview-pages finance-annual-preview">
              {pages.map((page, index) => (
                // eslint-disable-next-line @next/next/no-img-element
                <img key={index} className="studio-preview-page" src={page} alt={t("reports.annualPageAlt", { page: index + 1 })} />
              ))}
            </div>
          </>
        )}
      </div>
    </Modal>
  );
}
