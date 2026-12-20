"use client";

// Export-Dialog der Berichtsseite (Berichte-PDF, 1.18): vereinheitlicht die bestehenden Finanz-
// Exporte eines Buchs/Geschäftsjahres – «Excel» (Bilanz + Erfolgsrechnung aus dem Dokumenttyp
// annual_accounts, reine Aggregate ohne Personennamen) und «CSV für Banana» (Kontenplan und
// Buchungen; enthält Buchungstexte → vertraulich, verschlüsselt als AES-ZIP, §4.4). Keine neuen
// Fremdformate, keine eigene Export-Logik: beide Wege nutzen bestehende Endpunkte.

import { useEffect, useRef, useState } from "react";
import { useTranslations } from "next-intl";

import { Modal } from "@/components/ui/modal";
import { Select } from "@/components/ui/select";
import { StatusBanner } from "@/components/ui/status-banner";
import { useToast } from "@/contexts/toast-context";
import { apiErrorMessage, DocumentTemplateInfo, exportDocumentFile, saveBlob, studioApi } from "@/lib/documents/api";
import { withBook } from "@/lib/finances/book";
import type { FinanceBook, FiscalYear } from "@/types/api";

type Props = {
  open: boolean;
  onClose: () => void;
  book: FinanceBook | null;
  bookQ: string | null;
  years: FiscalYear[];
  yearId: string | null;
  asOf: string;
};

type ExportFormat = "excel" | "banana";

const MIN_PASSWORD_LENGTH = 12;

export function FinanceExportDialog({ open, onClose, book, bookQ, years, yearId, asOf }: Props) {
  const t = useTranslations("finances");
  const toast = useToast();
  const [format, setFormat] = useState<ExportFormat>("excel");
  const [bananaYear, setBananaYear] = useState<string | null>(yearId);
  const [password, setPassword] = useState("");
  const [passwordRepeat, setPasswordRepeat] = useState("");
  const [templateId, setTemplateId] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const loadedTemplate = useRef(false);

  // Standardvorlage der Jahresrechnung für den Excel-Export (Tabellen aus Bilanz + Erfolgsrechnung).
  useEffect(() => {
    if (!open || loadedTemplate.current) return;
    loadedTemplate.current = true;
    void studioApi
      .listTemplates({ documentType: "annual_accounts" })
      .then((loaded) => {
        const usable = (loaded ?? []).filter((item: DocumentTemplateInfo) => item.published_revision && item.status === "active");
        setTemplateId(usable.find((item) => item.is_default)?.id ?? usable[0]?.id ?? null);
      })
      .catch(() => setTemplateId(null));
  }, [open]);

  const passwordValid = password.trim().length >= MIN_PASSWORD_LENGTH && password === passwordRepeat;
  const bananaReady = bananaYear !== null && passwordValid;
  const runDisabled = busy || (format === "banana" ? !bananaReady : !templateId);

  async function runExcel() {
    const { blob, filename } = await exportDocumentFile(
      {
        document_type: "annual_accounts",
        template_id: templateId,
        params: { ...(book ? { book_id: book.id } : {}), ...(yearId ? { fiscal_year_id: yearId } : {}), as_of: asOf },
      },
      "xlsx",
    );
    saveBlob(blob, filename);
    toast(t("reports.exportDone"), "success");
  }

  async function runBanana() {
    const body = new FormData();
    body.set("fiscal_year", bananaYear ?? "");
    body.set("password", password);
    const response = await fetch(withBook("/api/finance/export/banana", bookQ), { method: "POST", credentials: "include", body });
    if (!response.ok) {
      throw new Error(); // Meldung kommt aus reports.exportFailed (Status nicht benutzersichtbar)
    }
    const blob = await response.blob();
    const match = /filename="([^"]+)"/.exec(response.headers.get("Content-Disposition") ?? "");
    saveBlob(blob, match?.[1] ?? "banana.zip");
    toast(t("reports.exportEncrypted"), "success");
  }

  async function run() {
    setBusy(true);
    try {
      if (format === "banana") await runBanana();
      else await runExcel();
      onClose();
    } catch (error) {
      toast(apiErrorMessage(error, t("reports.exportFailed")), "error");
    } finally {
      setBusy(false);
    }
  }

  const formats: { key: ExportFormat }[] = [{ key: "excel" }, { key: "banana" }];

  const footer = (
    <div className="export-footer-row">
      <button type="button" className="button-ghost" onClick={onClose}>
        {t("reports.cancel")}
      </button>
      <button type="button" className="button-primary" disabled={runDisabled} onClick={() => void run()}>
        {busy ? t("reports.exportWorking") : t("reports.exportAction")}
      </button>
    </div>
  );

  return (
    <Modal open={open} onClose={onClose} title={t("reports.exportTitle")} description={t("reports.exportDescription")} size="m" footer={footer}>
      <div className="finance-export-dialog">
        <div className="export-formats" role="radiogroup" aria-label={t("reports.exportFormatLabel")}>
          {formats.map(({ key }) => (
            <button
              key={key}
              type="button"
              role="radio"
              aria-checked={format === key}
              className={format === key ? "export-format export-format-active" : "export-format"}
              onClick={() => setFormat(key)}
            >
              <span className="export-format-name">{t(`reports.exportFormat.${key}`)}</span>
              <span className="export-format-sub">{t(`reports.exportFormatSub.${key}`)}</span>
            </button>
          ))}
        </div>

        {format === "banana" ? (
          <>
            {years.length > 0 ? (
              <label className="field-stack">
                <span className="field-label">{t("reports.fiscalYear")}</span>
                <Select value={bananaYear ?? ""} onChange={(event) => setBananaYear(event.target.value || null)}>
                  {years.map((year) => (
                    <option key={year.id} value={year.id}>
                      {year.label}
                    </option>
                  ))}
                </Select>
              </label>
            ) : null}
            <StatusBanner tone="info" message={t("reports.exportBananaConfidential")} />
            <div className="export-password" role="group" aria-label={t("reports.exportPasswordGroup")}>
              <label className="field-stack">
                <span className="field-label">{t("reports.exportPassword")}</span>
                <input type="password" autoComplete="new-password" value={password} onChange={(event) => setPassword(event.target.value)} />
              </label>
              <label className="field-stack">
                <span className="field-label">{t("reports.exportPasswordRepeat")}</span>
                <input type="password" autoComplete="new-password" value={passwordRepeat} onChange={(event) => setPasswordRepeat(event.target.value)} />
              </label>
              <span className="field-help">
                {passwordRepeat && password !== passwordRepeat ? t("reports.exportPasswordMismatch") : t("reports.exportPasswordHelp", { min: MIN_PASSWORD_LENGTH })}
              </span>
            </div>
          </>
        ) : (
          <p className="field-help">{t("reports.exportExcelNote")}</p>
        )}
      </div>
    </Modal>
  );
}
