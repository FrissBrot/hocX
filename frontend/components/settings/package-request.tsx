"use client";

import "@/app/styles/package-request.css";

import { useEffect, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { Badge } from "@/components/ui/badge";
import { Modal } from "@/components/ui/modal";
import { useConfirm } from "@/contexts/confirm-context";
import { useToast } from "@/contexts/toast-context";
import { ApiError, browserApiFetch } from "@/lib/api/client";
import { formatDateTime, formatFileSize, formatInteger, formatRappen } from "@/lib/utils/format";

export type PackageRequestKind = "assistant" | "storage";

export type PackageRequestItem = {
  id: string;
  kind: PackageRequestKind;
  package_code: string;
  package_name: string;
  quantity: number;
  status: "open" | "booked" | "rejected" | "withdrawn";
  requested_at: string;
  decided_at: string | null;
};

type AssistantOption = { code: string; name: string; credits: number; price_monthly_rp: number | null; price_yearly_rp: number | null };
type StorageOption = { code: string; name: string; bytes: number; price_monthly_rp: number | null; price_yearly_rp: number | null };

export type PackageRequestState = {
  items: PackageRequestItem[];
  options: { assistant: AssistantOption[]; storage: StorageOption[] };
  max_quantity: number;
};

export const PACKAGE_REQUESTS_API = "/api/package-requests";

const STATUS_VARIANT = { open: "info", booked: "success", rejected: "danger", withdrawn: "neutral" } as const;

/**
 * «Paket anfragen» (1.17 B2): gleicher Weg für Assistent- und Speicherpakete. Die Anfrage bucht
 * nichts; der Betreiber bucht oder lehnt ab, die Organisation bekommt eine Mitteilung. Nur für
 * Konten mit «Einstellungen verwalten» (Backend prüft `settings.manage`).
 */
export function PackageRequestPanel({ kind }: { kind: PackageRequestKind }) {
  const t = useTranslations("tenantSettings.packageRequest");
  const locale = useLocale();
  const showToast = useToast();
  const confirm = useConfirm();
  const [state, setState] = useState<PackageRequestState | null>(null);
  const [failed, setFailed] = useState(false);
  const [open, setOpen] = useState(false);
  const [code, setCode] = useState("");
  const [quantity, setQuantity] = useState<number | "">(1);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let cancelled = false;
    browserApiFetch<PackageRequestState>(PACKAGE_REQUESTS_API)
      .then((data) => { if (!cancelled) setState(data); })
      .catch(() => { if (!cancelled) setFailed(true); });
    return () => {
      cancelled = true;
    };
  }, []);

  if (failed) return <p className="muted">{t("loadFailed")}</p>;
  if (!state) return null;

  const options = kind === "assistant" ? state.options.assistant : state.options.storage;
  const pending = state.items.find((item) => item.kind === kind && item.status === "open") ?? null;
  const last = state.items.find((item) => item.kind === kind && item.status !== "open") ?? null;

  function optionAmount(option: AssistantOption | StorageOption): string {
    return "credits" in option
      ? t("questionsPerMonth", { count: option.credits, value: formatInteger(option.credits, locale) })
      : formatFileSize(option.bytes, locale);
  }

  function optionPrice(option: AssistantOption | StorageOption): string | null {
    return option.price_monthly_rp !== null
      ? t("pricePerMonth", { price: formatRappen(option.price_monthly_rp, locale) })
      : option.price_yearly_rp !== null ? t("pricePerYear", { price: formatRappen(option.price_yearly_rp, locale) }) : null;
  }

  function openDialog() {
    setCode(options[0]?.code ?? "");
    setQuantity(1);
    setOpen(true);
  }

  async function submit() {
    if (!code || quantity === "") return;
    setBusy(true);
    try {
      setState(await browserApiFetch<PackageRequestState>(PACKAGE_REQUESTS_API, {
        method: "POST",
        body: JSON.stringify({ kind, package_code: code, quantity }),
      }));
      setOpen(false);
      showToast(t("sent"), "success");
    } catch (error) {
      showToast(error instanceof ApiError && error.message ? error.message : t("failed"), "error");
    } finally {
      setBusy(false);
    }
  }

  async function withdraw(item: PackageRequestItem) {
    if (!(await confirm({ message: t("withdrawConfirm"), confirmLabel: t("withdraw") }))) return;
    setBusy(true);
    try {
      setState(await browserApiFetch<PackageRequestState>(`${PACKAGE_REQUESTS_API}/${item.id}/withdraw`, { method: "POST" }));
    } catch (error) {
      showToast(error instanceof ApiError && error.message ? error.message : t("failed"), "error");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="section-stack package-request" data-help-id="package_request">
      {pending ? (
        <div className="package-request-row">
          <Badge variant="info" dot>{t("status.open")}</Badge>
          <span>{t("pending", { name: pending.package_name, count: pending.quantity, date: formatDateTime(pending.requested_at, locale) })}</span>
          <button type="button" className="button-secondary button-ghost" disabled={busy} onClick={() => void withdraw(pending)}>
            {t("withdraw")}
          </button>
        </div>
      ) : (
        <div>
          <button type="button" className="button-secondary" disabled={busy || options.length === 0} onClick={openDialog}>
            {t("request")}
          </button>
          {options.length === 0 ? <p className="muted">{t("noOptions")}</p> : null}
        </div>
      )}
      {last ? (
        <p className="muted package-request-row">
          <Badge variant={STATUS_VARIANT[last.status]} dot>{t(`status.${last.status}`)}</Badge>
          <span>{t("last", { name: last.package_name, count: last.quantity, date: formatDateTime(last.decided_at ?? last.requested_at, locale) })}</span>
        </p>
      ) : null}
      <Modal open={open} title={t(`title.${kind}`)} onClose={() => setOpen(false)}>
        <div className="section-stack">
          <p className="muted">{t("intro")}</p>
          <fieldset className="fieldset-plain package-request-options">
            <legend className="field-label">{t("package")}</legend>
            {options.map((option) => (
              <label key={option.code} className={code === option.code ? "package-request-option is-selected" : "package-request-option"}>
                <input type="radio" name={`package-request-${kind}`} value={option.code} checked={code === option.code} onChange={() => setCode(option.code)} />
                <span className="package-request-option-text">
                  <strong>{option.name}</strong>
                  <span className="muted">{optionAmount(option)}</span>
                </span>
                {optionPrice(option) ? <span className="num package-request-option-price">{optionPrice(option)}</span> : null}
              </label>
            ))}
          </fieldset>
          <label className="field-stack">
            <span className="field-label">{t("quantity")}</span>
            <input type="number" min={1} max={state.max_quantity} step={1} value={quantity}
              onChange={(event) => {
                const value = event.target.value === "" ? "" : Math.trunc(Number(event.target.value));
                setQuantity(value === "" || !Number.isFinite(value) ? "" : Math.min(Math.max(value, 1), state.max_quantity));
              }} />
          </label>
          <div className="modal-actions">
            <button type="button" className="button-ghost" onClick={() => setOpen(false)}>{t("cancel")}</button>
            <button type="button" className="button-primary" disabled={busy || !code || quantity === ""} onClick={() => void submit()}>
              {t("send")}
            </button>
          </div>
        </div>
      </Modal>
    </div>
  );
}
