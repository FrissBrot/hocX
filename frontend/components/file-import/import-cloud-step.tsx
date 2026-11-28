"use client";

import { useEffect, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { StatusBanner } from "@/components/ui/status-banner";
import { useConfirm } from "@/contexts/confirm-context";
import { useToast } from "@/contexts/toast-context";
import { browserApiFetch } from "@/lib/api/client";
import {
  apiErrorCode,
  cloudSelectionMode,
  connectionScopeMissing,
  type CloudSelection,
  startCloudLogin,
  type CloudNode,
  type CloudProvider,
  type CloudProviderKey,
  type ImportJob,
  usesCredentials,
} from "@/lib/files/file-import";
import { formatFileSize, formatInteger, formatTime } from "@/lib/utils/format";

import { ImportCloudTree } from "./import-cloud-tree";
import { GoogleDriveSelect, GooglePhotosSelect } from "./import-google-select";
import { ImportHocxMark, ImportIcon, ImportSourceMark } from "./import-source-mark";
import { ImportWebdavForm } from "./import-webdav-form";

const POLL_MS = 3000;
// Microsoft Entra: Tenant-ID (GUID) oder verifizierte Domain des Vereins-Tenants
const TENANT_HINT = /^([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}|[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)+)$/i;

type Props = {
  job: ImportJob;
  provider: CloudProvider | null;
  returnError: string | null;
  selected: CloudSelection;
  onSelectedChange: (next: CloudSelection) => void;
  onJob: (job: ImportJob) => void;
  onCancelled: () => void | Promise<void>;
};

const PROMISES = [
  { key: "readOnly", icon: "eye" },
  { key: "selectionOnly", icon: "check" },
  { key: "removed", icon: "trash" },
] as const;

/** Verbinden, Ordner/Dateien wählen und Auflisten für API-Quellen (Unterschritte 2-4 der Quelle). */
export function ImportCloudStep({ job, provider, returnError, selected, onSelectedChange, onJob, onCancelled }: Props) {
  const t = useTranslations("fileImport");
  const locale = useLocale();
  const showToast = useToast();
  const confirm = useConfirm();
  const [busy, setBusy] = useState(false);
  const source = job.source as CloudProviderKey;
  const connection = job.connection ?? null;
  const connected = connection?.status === "active";
  const listing = job.status === "listing";
  // Google Drive/Fotos haben keinen Ordnerbaum, sondern eine Auswahl beim Anbieter
  const selectionMode = cloudSelectionMode(provider);
  // Granulare Zustimmung (Google): der Zugriff auf Dateien/Fotos wurde beim Anbieter abgewählt
  const scopeMissing = connectionScopeMissing(connection);
  const credentials = usesCredentials(provider);
  // WebDAV: «Anderes Konto» zeigt das Formular erneut (statt einer OAuth-Anmeldung)
  const [otherAccount, setOtherAccount] = useState(false);

  useEffect(() => {
    if (!listing) return;
    let stopped = false;
    const timer = window.setInterval(async () => {
      try {
        const next = await browserApiFetch<ImportJob>(`/api/cloud-import/jobs/${job.id}`);
        if (!stopped) onJob(next);
      } catch {
        // nächster Takt
      }
    }, POLL_MS);
    return () => {
      stopped = true;
      window.clearInterval(timer);
    };
  }, [job.id, listing, onJob]);

  function errorText(error: unknown): string {
    const code = apiErrorCode(error);
    if (code && t.has(`cloud.errors.${code}`)) return t(`cloud.errors.${code}`);
    return code && t.has(`errors.${code}`) ? t(`errors.${code}`) : t("errors.generic");
  }

  async function login(options: { tier?: string | null; selectAccount?: boolean } = {}) {
    setBusy(true);
    try {
      await startCloudLogin(browserApiFetch, job.id, source, options);
    } catch (error) {
      showToast(errorText(error), "error");
      setBusy(false);
    }
  }

  async function disconnect() {
    const ok = await confirm({ tone: "danger", message: t("cloud.disconnectConfirm"), confirmLabel: t("cloud.disconnect") });
    if (!ok) return;
    try {
      onJob(await browserApiFetch<ImportJob>(`/api/cloud-import/jobs/${job.id}/disconnect`, { method: "POST" }));
      onSelectedChange(new Map());
    } catch (error) {
      showToast(errorText(error), "error");
    }
  }

  async function analyse() {
    setBusy(true);
    try {
      onJob(
        await browserApiFetch<ImportJob>(`/api/cloud-import/jobs/${job.id}/selection`, {
          method: "POST",
          body: JSON.stringify({ refs: Array.from(selected.keys()) }),
        }),
      );
    } catch (error) {
      showToast(errorText(error), "error");
    } finally {
      setBusy(false);
    }
  }

  /** Entwurf verwerfen; quiet: die Rückfrage ist schon erfolgt bzw. nicht nötig (siehe otherSource). */
  async function cancel(options: { quiet?: boolean } = {}) {
    if (!options.quiet) {
      const ok = await confirm({ tone: "danger", message: t("cancel.draftConfirm"), confirmLabel: t("cancel.label") });
      if (!ok) return;
    }
    try {
      await browserApiFetch(`/api/cloud-import/jobs/${job.id}/cancel`, { method: "POST" });
      onSelectedChange(new Map());
      await onCancelled();
    } catch (error) {
      showToast(errorText(error), "error");
    }
  }

  /** «Andere Quelle»: ohne Auswahl sofort zurück, mit gewählten Ordnern/Dateien erst nach Rückfrage. */
  async function otherSource() {
    const chosen = Math.max(selected.size, job.selection_count ?? 0);
    if (chosen > 0) {
      const ok = await confirm({ tone: "danger", message: t("cloud.otherSourceConfirm", { count: chosen }), confirmLabel: t("cloud.otherSource") });
      if (!ok) return;
    }
    await cancel({ quiet: true });
  }

  function toggle(node: CloudNode, checked: boolean, trail: string[]) {
    const next = new Map(selected);
    if (checked) next.set(node.ref, { node, trail });
    else next.delete(node.ref);
    onSelectedChange(next);
  }

  const providerName = t(`source.provider.${source}`);
  const errorCode = returnError ?? job.error;
  const errorBanner = errorCode ? (
    <StatusBanner tone="warning" message={t.has(`cloud.errors.${errorCode}`) ? t(`cloud.errors.${errorCode}`) : t("errors.generic")} />
  ) : null;

  if (listing) {
    const stats = [
      { key: "files", value: formatInteger(job.total_items, locale) },
      { key: "size", value: formatFileSize(job.total_bytes, locale) },
      { key: "folders", value: formatInteger(job.listing?.folders ?? 0, locale) },
    ] as const;
    const throttledUntil = job.not_before && new Date(job.not_before).getTime() > Date.now() ? job.not_before : null;
    return (
      <section className="section-card file-import-card" aria-live="polite" aria-labelledby="file-import-listing-title">
        <div className="file-import-status-head">
          <span className="file-import-status-icon" aria-hidden="true"><span className="file-import-spinner" /></span>
          <div>
            <h2 className="section-title file-import-card-title" id="file-import-listing-title">{t("cloud.listingTitle")}</h2>
            <p className="muted">{t("cloud.listingHint")}</p>
          </div>
        </div>
        <ul className="file-import-tiles file-import-tiles-3">
          {stats.map((stat) => (
            <li key={stat.key} className="file-import-tile-stat file-import-tile-stat-lg">
              <span className="file-import-tile-stat-label">{t(`cloud.listingStats.${stat.key}`)}</span>
              <strong>{stat.value}</strong>
            </li>
          ))}
        </ul>
        {/* Nicht in der Live-Region vorlesen lassen: der Pfad wechselt alle paar Sekunden */}
        {job.listing?.current_path && !throttledUntil ? (
          <p className="file-import-reading" aria-live="off">
            <span className="file-import-reading-dot" aria-hidden="true" />
            <span className="file-import-reading-label">{t("cloud.listingReading")}</span>
            <span className="file-import-reading-path" title={job.listing.current_path}>{job.listing.current_path}</span>
          </p>
        ) : null}
        {job.not_before ? (
          <div className="file-import-callout file-import-callout-warning">
            <ImportIcon name="clock" />
            <p>{throttledUntil ? t("cloud.throttledUntil", { time: formatTime(throttledUntil, locale) }) : t("cloud.throttled")}</p>
          </div>
        ) : null}
        <div className="file-import-card-foot">
          <button type="button" className="button-ghost" onClick={() => void cancel()}>{t("cancel.label")}</button>
        </div>
      </section>
    );
  }

  // Verbinden: noch kein (gültiges) Konto oder WebDAV «Anderes Konto»
  if (!connected || (credentials && otherAccount)) {
    return (
      <section className="file-import-card file-import-connect" aria-labelledby="file-import-connect-title">
        <div className="file-import-connect-hero">
          <div className="file-import-connect-marks" aria-hidden="true">
            <ImportSourceMark source={source} size="lg" />
            <span className="file-import-connect-dots"><span /><span /><span /></span>
            <ImportHocxMark />
          </div>
          <h2 className="section-title file-import-connect-title" id="file-import-connect-title">{t("cloud.title", { provider: providerName })}</h2>
          <p className="muted">{t(`cloud.connectHint.${source}`)}</p>
        </div>
        <div className="file-import-connect-body">
          {errorBanner}
          {credentials ? (
            <ImportWebdavForm
              jobId={job.id}
              onJob={(next) => {
                setOtherAccount(false);
                onSelectedChange(new Map());
                onJob(next);
              }}
              onCancel={otherAccount ? () => setOtherAccount(false) : () => void otherSource()}
              cancelLabel={otherAccount ? t("cloud.webdav.back") : t("cloud.otherSource")}
            />
          ) : (
            <>
              <ul className="file-import-promises">
                {PROMISES.map((entry) => (
                  <li key={entry.key}>
                    <span className="file-import-promise-icon" aria-hidden="true"><ImportIcon name={entry.icon} /></span>
                    <strong>{t(`cloud.promises.${entry.key}.title`)}</strong>
                    <span className="field-help">{t(`cloud.promises.${entry.key}.text`)}</span>
                  </li>
                ))}
              </ul>
              <div className="file-import-connect-actions">
                <button type="button" className="button-ghost" disabled={busy} onClick={() => void otherSource()}>{t("cloud.otherSource")}</button>
                <button type="button" className="button-primary" disabled={busy || !provider} onClick={() => void login({ tier: provider?.default_tier })}>
                  {t("cloud.connect", { provider: providerName })}
                  <ImportIcon name="external" />
                </button>
              </div>
            </>
          )}
          {errorCode === "admin_consent_required" || provider?.info.admin_consent_url ? (
            <AdminConsentHelp provider={provider} open={errorCode === "admin_consent_required"} />
          ) : null}
        </div>
      </section>
    );
  }

  return (
    <section className="file-import-card file-import-pick" aria-labelledby="file-import-pick-title">
      <div className="file-import-account">
        <ImportSourceMark source={source} size="sm" />
        <span className="file-import-account-text">
          <span className="file-import-account-dot" aria-hidden="true" />
          {t("cloud.connectedAs", { account: connection?.account_label ?? providerName })}
        </span>
        <button type="button" className="button-secondary button-ghost" disabled={busy} onClick={() => (credentials ? setOtherAccount(true) : void login({ tier: connection?.tier, selectAccount: true }))}>
          {t("cloud.otherAccount")}
        </button>
        <button type="button" className="button-secondary button-ghost file-import-account-disconnect" disabled={busy} onClick={() => void disconnect()}>
          {t("cloud.disconnect")}
        </button>
      </div>
      {errorBanner ? <div className="file-import-pick-body">{errorBanner}</div> : null}
      {scopeMissing ? (
        <>
          <div className="file-import-pick-body">
            <h2 className="section-title file-import-card-title" id="file-import-pick-title">{t("cloud.scopeTitle")}</h2>
            <StatusBanner tone="warning" message={t("cloud.errors.missing_scope")} />
          </div>
          <div className="file-import-card-foot file-import-pick-foot">
            <button type="button" className="button-ghost" disabled={busy} onClick={() => void cancel()}>{t("cancel.label")}</button>
            <button type="button" className="button-primary" disabled={busy} onClick={() => void login({ tier: provider?.default_tier })}>
              {t("cloud.reconnect")}
            </button>
          </div>
        </>
      ) : selectionMode === "google_picker" ? (
        <GoogleDriveSelect job={job} busy={busy} onCancel={() => void cancel()} errorText={errorText} />
      ) : selectionMode === "photos_picker" ? (
        <GooglePhotosSelect job={job} onJob={onJob} onCancel={() => void cancel()} errorText={errorText} />
      ) : (
        <>
          <div className="file-import-pick-body">
            <h2 className="section-title file-import-card-title" id="file-import-pick-title">{t("cloud.treeTitle")}</h2>
            <p className="muted">{t("cloud.chooseHint")}</p>
            {/* Neu laden, sobald sich Konto oder freigegebene Stufen ändern (zweite Zustimmung):
                sonst blieben die zuvor geladenen, noch gesperrten Wurzeln stehen */}
            <ImportCloudTree
              key={`${connection?.account_label ?? ""}|${connection?.tier ?? ""}|${(connection?.tiers ?? []).join(",")}`}
              jobId={job.id}
              selected={selected}
              onToggle={toggle}
              onRequestTier={(tier) => void login({ tier })}
            />
          </div>
          <div className="file-import-card-foot file-import-pick-foot">
            <button type="button" className="button-ghost" disabled={busy} onClick={() => void cancel()}>{t("cancel.label")}</button>
            <div className="file-import-card-foot-main">
              <span className="muted">{t("cloud.selected", { count: selected.size })}</span>
              <button type="button" className="button-primary" disabled={busy || selected.size === 0} onClick={() => void analyse()}>
                {t("cloud.analyse")}
              </button>
            </div>
          </div>
        </>
      )}
    </section>
  );
}

/** Hilfe, wenn die Organisation des Kontos Apps erst nach Freigabe durch ihre IT zulässt. */
function AdminConsentHelp({ provider, open }: { provider: CloudProvider | null; open: boolean }) {
  const t = useTranslations("fileImport");
  const showToast = useToast();
  const [tenant, setTenant] = useState("");
  const template = provider?.info.admin_consent_url ?? null;
  const valid = TENANT_HINT.test(tenant.trim());
  const link = template && valid ? template.replace("{tenant}", encodeURIComponent(tenant.trim().toLowerCase())) : null;

  async function copy() {
    if (!link) return;
    try {
      await navigator.clipboard.writeText(link);
      showToast(t("cloud.adminConsent.copied"), "success");
    } catch {
      showToast(t("errors.generic"), "error");
    }
  }

  return (
    <details className="file-import-consent-help" open={open}>
      <summary>{t("cloud.adminConsent.title")}</summary>
      <p>{t("cloud.adminConsent.explain")}</p>
      <ol className="file-import-consent-steps">
        <li>{t("cloud.adminConsent.step1")}</li>
        <li>{t("cloud.adminConsent.step2")}</li>
        <li>{t("cloud.adminConsent.step3")}</li>
      </ol>
      {template ? (
        <>
          <label className="field-stack">
            <span className="field-label">{t("cloud.adminConsent.tenantLabel")}</span>
            <input value={tenant} onChange={(event) => setTenant(event.target.value)} autoComplete="off" spellCheck={false} />
            <span className="field-help">{t("cloud.adminConsent.tenantHelp")}</span>
          </label>
          {link ? (
            <div className="file-import-consent-link">
              <a href={link} target="_blank" rel="noopener noreferrer">{t("cloud.adminConsent.open")}</a>
              <button type="button" className="button-secondary" onClick={() => void copy()}>{t("cloud.adminConsent.copy")}</button>
            </div>
          ) : null}
        </>
      ) : null}
    </details>
  );
}
