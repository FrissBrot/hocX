"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { Badge } from "@/components/ui/badge";
import { DateInput } from "@/components/ui/date-input";
import { StatusBanner } from "@/components/ui/status-banner";
import { useToast } from "@/contexts/toast-context";
import { browserApiFetch, LONG_RUNNING_TIMEOUT_MS } from "@/lib/api/client";
import { apiErrorCode } from "@/lib/api/error-message";
import { localToday } from "@/lib/time/duration";
import { parseAmountToRappen } from "@/lib/utils/amount";
import { formatDate, formatRappen } from "@/lib/utils/format";

const STORAGE_KEY = "hocx-expense-link";

type View = {
  tenant_name: string;
  first_name: string | null;
  claims: { title: string; status: string; total_rappen: number; currency: string; submitted_on: string | null; paid: boolean }[];
};
type Line = { key: string; spentOn: string; description: string; amount: string; files: File[] };
type State = { kind: "loading" } | { kind: "invalid" } | { kind: "error" } | { kind: "ready"; view: View };

let counter = 0;
const newLine = (): Line => ({ key: `l-${++counter}`, spentOn: localToday(), description: "", amount: "", files: [] });

/** Token aus dem Fragment (#token=…) lesen und sofort aus Adresszeile und Verlauf entfernen; danach hält nur der
 * Speicher dieses Tabs den Link (wie «An- oder abmelden»). */
function takeToken(): string {
  const hash = window.location.hash.slice(1);
  let token = "";
  if (hash) {
    token = new URLSearchParams(hash).get("token") ?? "";
    window.history.replaceState(null, "", window.location.pathname);
    try {
      if (token) window.sessionStorage.setItem(STORAGE_KEY, token);
    } catch {
      // ohne sessionStorage gilt der Link nur bis zum Neuladen
    }
  }
  if (!token) {
    try {
      token = window.sessionStorage.getItem(STORAGE_KEY) ?? "";
    } catch {
      token = "";
    }
  }
  return token;
}

/**
 * «Auslage einreichen» ohne Login (1.20 K13 FU5, Brief F5): persönlicher Link der Kasse. Die Person erfasst Positionen
 * mit Beleg (Kamera am Handy) und die IBAN; hocX reicht als sie selbst ein, freigeben kann nur eine andere Person.
 * Die Seite zeigt nur Organisation, Vorname und den Stand der eigenen Auslagen.
 */
export function ExpenseLinkPage() {
  const t = useTranslations("expenseLink");
  const locale = useLocale();
  const showToast = useToast();
  const [token, setToken] = useState("");
  const [state, setState] = useState<State>({ kind: "loading" });
  const [title, setTitle] = useState("");
  const [iban, setIban] = useState("");
  const [lines, setLines] = useState<Line[]>([newLine()]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const current = takeToken();
    setToken(current);
    if (!current) {
      setState({ kind: "invalid" });
      return;
    }
    browserApiFetch<View>("/api/public/expense-link/view", { method: "POST", body: JSON.stringify({ token: current }), skipStepUp: true })
      .then((view) => setState({ kind: "ready", view }))
      .catch((err) => setState({ kind: apiErrorCode(err) === "link_invalid" ? "invalid" : "error" }));
  }, []);

  const total = useMemo(() => lines.reduce((sum, line) => sum + (parseAmountToRappen(line.amount) ?? 0), 0), [lines]);
  const valid = title.trim() && lines.every((l) => l.description.trim() && (parseAmountToRappen(l.amount) ?? 0) > 0 && l.spentOn && l.files.length > 0);

  function update(key: string, patch: Partial<Line>) {
    setLines((current) => current.map((line) => (line.key === key ? { ...line, ...patch } : line)));
  }

  async function submit() {
    setBusy(true);
    setError(null);
    const body = new FormData();
    body.append("payload", JSON.stringify({
      title: title.trim(), payee_iban: iban.trim() || null,
      lines: lines.map((l) => ({ spent_on: l.spentOn, description: l.description.trim(), amount_rappen: parseAmountToRappen(l.amount) ?? 0 })),
    }));
    lines.forEach((line, index) => line.files.forEach((file) => {
      body.append("files", file);
      body.append("file_positions", String(index + 1));
    }));
    try {
      const view = await browserApiFetch<View>("/api/public/expense-link/submit", {
        method: "POST", body, timeoutMs: LONG_RUNNING_TIMEOUT_MS, skipStepUp: true,
        // Token im Header: der Multipart-Schutz prüft ihn, bevor der Upload gelesen wird
        headers: { "X-Expense-Link-Token": token }, // i18n-ok: Header-Name
      });
      setState({ kind: "ready", view });
      setTitle("");
      setIban("");
      setLines([newLine()]);
      showToast(t("submitted"), "success");
    } catch (err) {
      const code = apiErrorCode(err);
      if (code === "link_invalid") setState({ kind: "invalid" });
      setError(code && t.has(`errors.${code}`) ? t(`errors.${code}`) : t("errors.generic"));
    } finally {
      setBusy(false);
    }
  }

  if (state.kind !== "ready") {
    return (
      <main className="login-frame">
        <section className="login-panel expense-link-panel">
          <div className="login-heading"><h1>{t("title")}</h1></div>
          {state.kind === "loading" && <p className="muted">{t("loading")}</p>}
          {state.kind === "invalid" && <p className="login-status" role="alert">{t("invalid")}</p>}
          {state.kind === "error" && <p className="login-status" role="alert">{t("failed")}</p>}
        </section>
      </main>
    );
  }
  const { view } = state;
  return (
    <main className="login-frame">
      <section className="login-panel expense-link-panel">
        <div className="login-heading">
          <p className="expense-link-eyebrow">{view.tenant_name}</p>
          <h1>{t("title")}</h1>
          <p className="muted">{view.first_name ? t("helloName", { name: view.first_name }) : t("hello")}</p>
        </div>
        {error && <StatusBanner tone="error" message={error} />}
        <label className="field-stack">
          <span className="field-label">{t("titleLabel")}</span>
          <input value={title} maxLength={200} onChange={(e) => setTitle(e.target.value)} />
        </label>
        {lines.map((line, index) => (
          <fieldset key={line.key} className="expense-link-line">
            <legend>{t("lineLegend", { position: index + 1 })}</legend>
            <label className="field-stack">
              <span className="field-label">{t("dateLabel")}</span>
              <DateInput value={line.spentOn} onChange={(value) => update(line.key, { spentOn: value })} />
            </label>
            <label className="field-stack">
              <span className="field-label">{t("descriptionLabel")}</span>
              <input value={line.description} maxLength={200} onChange={(e) => update(line.key, { description: e.target.value })} />
            </label>
            <label className="field-stack">
              <span className="field-label">{t("amountLabel")}</span>
              <input inputMode="decimal" value={line.amount} onChange={(e) => update(line.key, { amount: e.target.value })} />
            </label>
            <ul className="expense-link-files">{line.files.map((file, i) => <li key={`${file.name}-${i}`}>{file.name}</li>)}</ul>
            <div className="expense-link-actions">
              <PickReceipt label={t("addReceipt")} onFiles={(files) => update(line.key, { files: [...line.files, ...files] })} />
              {lines.length > 1 && (
                <button type="button" className="button-ghost" onClick={() => setLines((c) => c.filter((l) => l.key !== line.key))}>{t("removeLine")}</button>
              )}
            </div>
          </fieldset>
        ))}
        <button type="button" className="button-secondary" disabled={lines.length >= 20} onClick={() => setLines((c) => [...c, newLine()])}>
          {t("addLine")}
        </button>
        <p><strong>{t("total", { amount: formatRappen(total, locale) })}</strong></p>
        <label className="field-stack">
          <span className="field-label">{t("ibanLabel")}</span>
          <input value={iban} autoComplete="off" onChange={(e) => setIban(e.target.value)} />
          <span className="field-help">{t("ibanHelp")}</span>
        </label>
        <p className="field-help">{t("privacy")}</p>
        <button type="button" className="button-primary" disabled={busy || !valid} onClick={submit}>{t("submit")}</button>
        {view.claims.length > 0 && (
          <section aria-labelledby="expense-link-mine" className="grid">
            <h2 id="expense-link-mine" className="section-title">{t("mineTitle")}</h2>
            <ul className="expense-link-claims">
              {view.claims.map((claim, i) => (
                <li key={`${claim.title}-${i}`}>
                  <span>{claim.title}{claim.submitted_on ? ` · ${formatDate(claim.submitted_on)}` : ""}</span>
                  <span>
                    {formatRappen(claim.total_rappen, locale)}{" "}
                    <Badge variant={claim.paid ? "success" : claim.status === "rejected" ? "danger" : claim.status === "changes_requested" ? "warning" : "info"}>
                      {claim.paid ? t("status.paid") : t(`status.${claim.status}`)}
                    </Badge>
                  </span>
                </li>
              ))}
            </ul>
          </section>
        )}
      </section>
    </main>
  );
}

function PickReceipt({ label, onFiles }: { label: string; onFiles: (files: File[]) => void }) {
  const ref = useRef<HTMLInputElement>(null);
  return (
    <>
      <button type="button" className="button-secondary" onClick={() => ref.current?.click()}>{label}</button>
      <input ref={ref} type="file" accept="application/pdf,image/*" capture="environment" className="visually-hidden" multiple tabIndex={-1}
        aria-hidden="true" onChange={(e) => { onFiles(Array.from(e.target.files ?? [])); e.target.value = ""; }} />
    </>
  );
}
