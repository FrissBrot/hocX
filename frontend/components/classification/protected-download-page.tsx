"use client";

import { FormEvent, useState } from "react";
import { useSearchParams } from "next/navigation";
import { useTranslations } from "next-intl";

import { StatusBanner } from "@/components/ui/status-banner";
import { Select } from "@/components/ui/select";
import { useToast } from "@/contexts/toast-context";
import { postAndDownload } from "@/lib/download";
import { isProtectedTarget, splitTarget } from "@/lib/protected-download";

const MIN_PASSWORD_LENGTH = 12;

type Method = "pdf" | "zip";

/**
 * Klassifizierung K8: vertrauliche Datei nur verschlüsselt herunterladen. Ziel (`target`) ist ein
 * POST-Weg «…/protected-download» aus der Weiterleitung des Backends; das Passwort geht nur im
 * Body an den Server und wird weder gespeichert noch angezeigt.
 */
export function ProtectedDownloadPage() {
  const t = useTranslations("common.protectedDownload");
  const showToast = useToast();
  const params = useSearchParams();
  const target = params.get("target");
  const name = params.get("name") ?? "";
  const isPdf = name.toLowerCase().endsWith(".pdf");
  const zipOnly = /\/submission-assignments\/[^/]+\/protected-download$/.test(target ?? "");
  const [method, setMethod] = useState<Method>(isPdf && !zipOnly ? "pdf" : "zip");
  const [password, setPassword] = useState("");
  const [repeat, setRepeat] = useState("");
  const [busy, setBusy] = useState(false);
  const [done, setDone] = useState(false);
  // Mindestlänge ohne Rand-Leerzeichen wie das Backend; gesendet wird die Eingabe unverändert
  const valid = password.trim().length >= MIN_PASSWORD_LENGTH && password === repeat;

  if (!isProtectedTarget(target)) {
    return (
      <div className="grid">
        <div className="page-header">
          <h1 className="page-title">{t("title")}</h1>
        </div>
        <StatusBanner tone="error" message={t("invalidTarget")} />
      </div>
    );
  }

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!valid || !target) return;
    setBusy(true);
    try {
      const { path, extra } = splitTarget(target);
      const fallback = method === "pdf" ? name || "dokument.pdf" : `${name || "datei"}.zip`;
      await postAndDownload(path, { ...extra, password, method }, fallback);
      setPassword("");
      setRepeat("");
      setDone(true);
      showToast(t("done"), "success");
    } catch (error) {
      showToast(error instanceof Error ? error.message : t("failed"), "error");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="grid protected-download-page">
      <div className="page-header">
        <div>
          <h1 className="page-title">{t("title")}</h1>
          <p className="muted">{t("description")}</p>
        </div>
      </div>
      <section className="panel protected-download-panel">
        {name ? <p className="protected-download-name">{t("file", { name })}</p> : null}
        <form className="grid" onSubmit={(event) => void submit(event)}>
          {isPdf && !zipOnly ? (
            <label className="field-stack">
              <span className="field-label">{t("method")}</span>
              <Select value={method} onChange={(event) => setMethod(event.target.value === "zip" ? "zip" : "pdf")}>
                <option value="pdf">{t("methodPdf")}</option>
                <option value="zip">{t("methodZip")}</option>
              </Select>
              <span className="field-help">{method === "pdf" ? t("methodPdfHelp") : t("methodZipHelp")}</span>
            </label>
          ) : (
            <p className="field-help">{t("zipHint")}</p>
          )}
          <label className="field-stack">
            <span className="field-label">{t("password")}</span>
            <input type="password" autoComplete="new-password" value={password} onChange={(event) => setPassword(event.target.value)} />
            <span className="field-help">{t("passwordHelp", { min: MIN_PASSWORD_LENGTH })}</span>
          </label>
          <label className="field-stack">
            <span className="field-label">{t("repeat")}</span>
            <input type="password" autoComplete="new-password" value={repeat} onChange={(event) => setRepeat(event.target.value)} />
            {repeat && password !== repeat ? <span className="field-help">{t("mismatch")}</span> : null}
          </label>
          {done ? <StatusBanner tone="success" message={t("doneHint")} /> : null}
          <div className="modal-actions">
            <button type="button" className="button-ghost" onClick={() => window.history.back()} disabled={busy}>
              {t("back")}
            </button>
            <button type="submit" className="button-primary" disabled={!valid || busy}>
              {busy ? t("working") : t("download")}
            </button>
          </div>
        </form>
      </section>
    </div>
  );
}
