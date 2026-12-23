"use client";

import { FormEvent, useCallback, useEffect, useId, useRef, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { ActionIcon } from "@/components/ui/action-icons";
import { Badge } from "@/components/ui/badge";
import { DataTable } from "@/components/ui/data-table";
import { Modal } from "@/components/ui/modal";
import { Switch } from "@/components/ui/switch";
import { useToast } from "@/contexts/toast-context";
import { browserApiBaseUrl, browserApiFetch } from "@/lib/api/client";
import { useVisibleInterval } from "@/lib/hooks/use-visible-interval";
import { markInboxSubjectSeen } from "@/lib/inbox/inbox-store";
import { formatDateTime, formatFileSize } from "@/lib/utils/format";

import { PrivacyCard, PrivacyFacts } from "./privacy-shared";

const MIN_PASSWORD_LENGTH = 12;
const API = "/api/tenant-data-exports";

export type ExportStatus = "queued" | "running" | "done" | "failed" | "expired";

export type TenantDataExport = {
  id: string;
  status: ExportStatus;
  include_files: boolean;
  created_at: string;
  finished_at: string | null;
  expires_at: string | null;
  size_bytes: number | null;
  missing_files: number;
};

const STATUS_VARIANT: Record<ExportStatus, "info" | "success" | "danger" | "neutral"> = {
  queued: "info",
  running: "info",
  done: "success",
  failed: "danger",
  expired: "neutral",
};

export function isExportActive(item: TenantDataExport): boolean {
  return item.status === "queued" || item.status === "running";
}

// Vereinsexport (Datenschutz-Audit Paket 6, Design 2026-11-30 «Gesamtexport»): alle Vereinsdaten als
// AES-ZIP für die Weiterarbeit. Wird im Hintergrund gebaut und ist danach 7 Tage abrufbar. Bestellen
// verlangt eine frische Anmeldung mit zweitem Faktor: das Backend meldet 403 step_up_required, den
// Faktor fragt der gemeinsame Step-up-Dialog ab (browserApiFetch, contexts/step-up-context.tsx).
export function TenantDataExportPanel({ initialExports, onExportsChange }: { initialExports?: TenantDataExport[] | null; onExportsChange?: (exports: TenantDataExport[]) => void }) {
  const t = useTranslations("tenantSettings.privacy.export");
  const locale = useLocale();
  const toast = useToast();
  const [exports, setExportsState] = useState<TenantDataExport[]>(initialExports ?? []);
  const [password, setPassword] = useState("");
  const [repeat, setRepeat] = useState("");
  const [includeFiles, setIncludeFiles] = useState(true);
  const [confirming, setConfirming] = useState(false);
  const [busy, setBusy] = useState(false);
  const submitRef = useRef<HTMLButtonElement>(null);
  const passwordHelpId = useId();
  const mismatchId = useId();
  const mismatch = Boolean(repeat) && password !== repeat;
  const describedBy = mismatch ? `${passwordHelpId} ${mismatchId}` : passwordHelpId;
  const valid = password.length >= MIN_PASSWORD_LENGTH && password === repeat;
  const active = exports.some(isExportActive);

  const setExports = useCallback((next: TenantDataExport[]) => {
    setExportsState(next);
    onExportsChange?.(next);
  }, [onExportsChange]);

  const load = useCallback(async () => {
    try {
      setExports((await browserApiFetch<TenantDataExport[]>(API)) ?? []);
    } catch {
      // Liste ist optional; ein Fehler zeigt sich beim Bestellen
    }
  }, [setExports]);

  const hasInitial = initialExports !== undefined && initialExports !== null;
  useEffect(() => {
    if (!hasInitial) void load();
  }, [hasInitial, load]);

  // Nur solange ein Export laeuft; pausiert in Hintergrund-Tabs.
  useVisibleInterval(() => void load(), active ? 10_000 : null);

  function review(event: FormEvent) {
    event.preventDefault();
    if (!valid || active) return;
    setConfirming(true);
  }

  async function submit() {
    // Rückfrage zuerst schliessen: der Step-up-Dialog öffnet sich sonst als Modal im Modal
    setConfirming(false);
    setBusy(true);
    try {
      await browserApiFetch<TenantDataExport>(API, { method: "POST", body: JSON.stringify({ password, include_files: includeFiles }) });
      setPassword("");
      setRepeat("");
      toast(t("queued"), "success");
      await load();
    } catch (error) {
      toast(error instanceof Error ? error.message : t("failed"), "error");
    } finally {
      setBusy(false);
      submitRef.current?.focus();
    }
  }

  function contentText(item: TenantDataExport): string {
    if (item.status === "done") return t("contentDone", { size: formatFileSize(item.size_bytes), date: formatDateTime(item.expires_at, locale) });
    if (item.status === "expired") return item.size_bytes ? t("contentExpiredSize", { size: formatFileSize(item.size_bytes) }) : t("contentExpired");
    if (item.status === "failed") return t("contentFailed");
    return t("contentRunning");
  }

  return (
    <div className="privacy-stack settings-anchor" id="privacy-export" data-search-anchor="privacy-export">
      <div className="privacy-split privacy-split-export">
        <PrivacyCard title={t("contentsTitle")} className="privacy-split-side">
          <PrivacyFacts
            stacked
            items={[
              { label: t("facts.tables"), value: t("facts.tablesValue") },
              { label: t("facts.pdf"), value: t("facts.pdfValue") },
              { label: t("facts.files"), value: includeFiles ? t("facts.filesValue") : t("facts.filesNone"), muted: !includeFiles },
              { label: t("facts.protection"), value: t("hint") },
            ]}
          />
        </PrivacyCard>
        <PrivacyCard title={t("newTitle")} className="privacy-split-main">
          <form className="grid" onSubmit={review}>
            <Switch checked={includeFiles} onChange={setIncludeFiles} label={t("includeFiles")} help={t("includeFilesHint")} />
            {/* Hinweise ausserhalb der Feldspalten, damit beide Felder auf einer Linie liegen (.password-pair) */}
            <div className="password-pair">
              <label className="field-stack">
                <span className="field-label">{t("password")}</span>
                <input type="password" autoComplete="new-password" value={password} aria-describedby={describedBy} onChange={(event) => setPassword(event.target.value)} />
              </label>
              <label className="field-stack">
                <span className="field-label">{t("repeat")}</span>
                <input type="password" autoComplete="new-password" value={repeat} aria-describedby={describedBy} aria-invalid={mismatch || undefined} onChange={(event) => setRepeat(event.target.value)} />
              </label>
              <span id={passwordHelpId} className="field-help password-pair-help">{t("passwordHelp", { min: MIN_PASSWORD_LENGTH })}</span>
              {mismatch ? <span id={mismatchId} className="field-help password-pair-help">{t("mismatch")}</span> : null}
            </div>
            <p className="field-help">{t("stepUpHint")}</p>
            <div className="table-actions table-actions-start">
              <button ref={submitRef} type="submit" className={active ? "button-secondary" : "button-primary"} disabled={!valid || busy || active}>
                {active ? t("running") : t("start")}
              </button>
            </div>
          </form>
        </PrivacyCard>
      </div>

      <PrivacyCard title={t("historyTitle")} count={exports.length}>
        <DataTable columns={[{ key: "created", label: t("columns.created") }, t("columns.status"), t("columns.content"), t("columns.action")]} emptyMessage={t("empty")}>
          {exports.map((item) => (
            <tr key={item.id}>
              <td className="num">{formatDateTime(item.created_at, locale)}</td>
              <td><Badge variant={STATUS_VARIANT[item.status]} dot>{t(`status.${item.status}`)}</Badge></td>
              <td>
                <span className={item.status === "done" ? undefined : "muted"}>{contentText(item)}</span>
                <span className="privacy-cell-sub">
                  {item.status === "done" && item.missing_files ? t("missingFiles", { count: item.missing_files }) : item.include_files ? t("withFiles") : t("withoutFiles")}
                </span>
              </td>
              <td>
                {item.status === "done" ? (
                  <a
                    className="button-secondary"
                    href={`${browserApiBaseUrl}${API}/${item.id}/download`}
                    // Download gestartet: Benachrichtigung «Export bereit» gelesen (POST, der GET bleibt ohne Seiteneffekt)
                    onClick={() => markInboxSubjectSeen("export", item.id)}
                  >
                    <ActionIcon name="download" />
                    {t("download")}
                  </a>
                ) : null}
              </td>
            </tr>
          ))}
        </DataTable>
      </PrivacyCard>

      <Modal open={confirming} onClose={() => setConfirming(false)} title={t("confirmTitle")} description={t("confirmText")}>
        <div className="grid">
          <PrivacyFacts
            stacked
            items={[
              { label: t("confirmContent"), value: includeFiles ? t("confirmContentFiles") : t("confirmContentTables") },
              { label: t("confirmAvailable"), value: t("confirmAvailableValue") },
              { label: t("confirmSecurity"), value: t("stepUpHint") },
            ]}
          />
          <div className="modal-actions">
            <button type="button" className="button-ghost" onClick={() => setConfirming(false)}>{t("cancel")}</button>
            <button type="button" className="button-primary" onClick={() => void submit()}>{t("confirmButton")}</button>
          </div>
        </div>
      </Modal>
    </div>
  );
}
