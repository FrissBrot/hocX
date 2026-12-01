"use client";

import { useCallback, useEffect, useState } from "react";

import { StatusBanner } from "@/components/ui/status-banner";
import { useConfirm } from "@/contexts/confirm-context";
import { useToast } from "@/contexts/toast-context";
import { stepUpFetch } from "@/lib/admin-step-up";
import { browserApiFetch } from "@/lib/api/client";
import { formatDateTime } from "@/lib/utils/format";
import type { RecoveryKitScript, RecoveryKitStatus } from "@/types/api";

import type { TFunc } from "./shared";

// Notfallmappe (1.9.1): nur für Owner. Das Skript enthält keine Schlüssel - es liest sie erst auf dem
// Server. Anzeigen nur nach Passkey-Bestätigung (Step-up «recovery-kit»); die Bestätigung «abgelegt»
// speichert nur Zeitpunkt und Fingerabdruck der Schlüsselnamen (auditiert).
const STEPS = ["step1", "step2", "step3", "step4", "step5"] as const;

export function RecoveryKit({ t, locale }: { t: TFunc; locale: string }) {
  const showToast = useToast();
  const confirm = useConfirm();
  const [status, setStatus] = useState<RecoveryKitStatus | null>(null);
  const [failed, setFailed] = useState(false);
  const [script, setScript] = useState<RecoveryKitScript | null>(null);
  const [busy, setBusy] = useState<"script" | "confirm" | null>(null);

  const load = useCallback(async () => {
    try {
      setStatus(await browserApiFetch<RecoveryKitStatus>("/api/admin/backups/recovery-kit"));
      setFailed(false);
    } catch {
      setFailed(true);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  async function reveal() {
    setBusy("script");
    try {
      setScript(await stepUpFetch<RecoveryKitScript>("recovery-kit", "/api/admin/backups/recovery-kit/script", { method: "POST" }));
    } catch (error) {
      showToast(error instanceof Error ? error.message : t("recoveryKit.failed"), "error");
    } finally {
      setBusy(null);
    }
  }

  async function copy() {
    if (!script) return;
    try {
      await navigator.clipboard.writeText(script.script);
      showToast(t("recoveryKit.copied"), "success");
    } catch {
      showToast(t("recoveryKit.copyFailed"), "error");
    }
  }

  async function confirmStored() {
    if (!status) return;
    const ok = await confirm({
      title: t("recoveryKit.confirmTitle"),
      message: t("recoveryKit.confirmMessage"),
      confirmLabel: t("recoveryKit.confirmLabel"),
    });
    if (!ok) return;
    setBusy("confirm");
    try {
      const next = await browserApiFetch<RecoveryKitStatus>("/api/admin/backups/recovery-kit/confirm", {
        method: "POST",
        body: JSON.stringify({ key_fingerprint: script?.key_fingerprint ?? status.key_fingerprint }),
      });
      setStatus(next);
      showToast(t("recoveryKit.confirmed"), "success");
    } catch (error) {
      showToast(error instanceof Error ? error.message : t("recoveryKit.failed"), "error");
    } finally {
      setBusy(null);
    }
  }

  if (failed) return <StatusBanner tone="error" message={t("recoveryKit.loadFailed")} />;
  if (!status) return null;

  return (
    <div className="backup-kit-view">
      <section className="card backup-card" aria-labelledby="backup-kit-title">
        <div>
          <h2 id="backup-kit-title" className="backup-section-title">{t("recoveryKit.title")}</h2>
          <p className="muted backup-small">{t("recoveryKit.description")}</p>
        </div>
        {status.confirmed_at === null ? (
          <StatusBanner tone="warning" message={t("recoveryKit.neverConfirmed")} />
        ) : (
          <p className="backup-small backup-kit-last">
            {t("recoveryKit.lastConfirmed", {
              date: formatDateTime(status.confirmed_at, locale),
              email: status.confirmed_by_email ?? "—",
              version: status.confirmed_version ?? "—",
            })}
          </p>
        )}
        {status.keys_changed ? (
          <div className="backup-kit-changed">
            <StatusBanner tone="warning" message={t("recoveryKit.keysChanged")} />
            {status.added_keys.length > 0 ? (
              <p className="backup-small backup-kit-keys">{t("recoveryKit.addedKeys", { keys: status.added_keys.join(", ") })}</p>
            ) : null}
            {status.removed_keys.length > 0 ? (
              <p className="backup-small backup-kit-keys">{t("recoveryKit.removedKeys", { keys: status.removed_keys.join(", ") })}</p>
            ) : null}
          </div>
        ) : null}
        <p className="muted backup-small">{t("recoveryKit.rotationHint")}</p>
        <p className="muted backup-small">{t("recoveryKit.expected", { env: status.env_key_count, files: status.secret_file_count })}</p>
      </section>

      <section className="card backup-card" aria-labelledby="backup-kit-steps-title">
        <h3 id="backup-kit-steps-title" className="backup-subtitle">{t("recoveryKit.stepsTitle")}</h3>
        <ol className="backup-kit-steps">
          {STEPS.map((step) => <li key={step} className="backup-small">{t(`recoveryKit.${step}`)}</li>)}
        </ol>
        <p className="muted backup-small">{t("recoveryKit.privateKeyHint")}</p>
        <div className="backup-kit-actions">
          {script ? (
            <>
              <button type="button" className="button-ghost" onClick={() => setScript(null)}>{t("recoveryKit.hide")}</button>
              <button type="button" className="button-secondary" onClick={() => void copy()}>{t("recoveryKit.copy")}</button>
            </>
          ) : (
            <button type="button" className="button-secondary" disabled={busy !== null} onClick={() => void reveal()}>{t("recoveryKit.show")}</button>
          )}
          <button type="button" className="button-primary" disabled={busy !== null} onClick={() => void confirmStored()}>{t("recoveryKit.confirm")}</button>
        </div>
        {script ? (
          <div className="backup-kit-script-wrap">
            <p className="muted backup-small">
              {t("recoveryKit.scriptMeta", { date: formatDateTime(script.generated_at, locale), environment: script.environment })}
            </p>
            {/* Scrollbarer Bereich: per Tab erreichbar, damit er auch ohne Maus scrollt */}
            <pre className="backup-kit-script" tabIndex={0} aria-label={t("recoveryKit.scriptLabel")}>
              <code>{script.script}</code>
            </pre>
          </div>
        ) : null}
      </section>
    </div>
  );
}
