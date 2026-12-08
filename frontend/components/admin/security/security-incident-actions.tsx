"use client";

import { useEffect, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { Badge } from "@/components/ui/badge";
import { DataTable } from "@/components/ui/data-table";
import { ModalSaveForm } from "@/components/ui/modal";
import { StatusBanner } from "@/components/ui/status-banner";
import { useConfirm } from "@/contexts/confirm-context";
import { useToast } from "@/contexts/toast-context";
import { stepUpFetch } from "@/lib/admin-step-up";
import { browserApiFetch } from "@/lib/api/client";
import { countryName } from "@/lib/utils/country";
import { formatDateTime } from "@/lib/utils/format";
import type { IncidentDevices, IncidentPasskey, SecurityIncidentDetail } from "@/types/admin-security";

function errorMessage(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}

/** Unteransichten des Vorfall-Popups (statt eines zweiten Modals im Modal, DESIGN.md Abschnitt 8). */
export type IncidentPane = "notify" | "revoke" | "block";

/**
 * Aktionen im Vorfall-Popup (1.7, ab 1.12 in der Seitenleiste): «Das war ich», Gerät bzw. Passkey
 * widerrufen, Admin-Sessions beenden, Mandanten informieren, Netz sperren. Nur owner (die Seiten sind
 * owner-only), das Backend prüft Zuständigkeit und Bereich noch einmal.
 * Passkey (Zweck security-incident bzw. security-block) nur für Aktionen mit Wirkung auf Konten oder
 * Zugänge; «Das war ich» betrifft nur den Vorfall und läuft seit 1.12 ohne (Nutzer-Entscheid 2026-12-03).
 */
export function IncidentActionsSection({
  detail, canBlock = false, onPane, onChanged,
}: {
  detail: SecurityIncidentDetail;
  canBlock?: boolean;
  onPane: (pane: IncidentPane) => void;
  onChanged: () => void;
}) {
  const t = useTranslations("adminSecurity.incidents.actions");
  const tDetail = useTranslations("adminSecurity.incidents.detail");
  const showToast = useToast();
  const confirm = useConfirm();
  const [busy, setBusy] = useState(false);
  const actions = detail.actions;
  const path = `/api/admin/auth-security/incidents/${detail.id}`;
  const any = canBlock || (!!actions && (actions.notify_tenants.length > 0 || actions.revoke_device !== null || actions.end_admin_sessions || actions.self_confirm));

  async function post(success: string, request: () => unknown) {
    setBusy(true);
    try {
      await request();
      showToast(success, "success");
      onChanged();
      return true;
    } catch (error) {
      showToast(t("failed", { message: errorMessage(error) }), "error");
      return false;
    } finally {
      setBusy(false);
    }
  }

  async function endSessions() {
    // eigener Vorfall: der Owner beendet damit auch die Sitzung, in der er gerade arbeitet
    const self = !!actions?.end_admin_sessions_self;
    const ok = await confirm({
      title: t("endSessionsTitle"), message: t(self ? "endSessionsSelfConfirm" : "endSessionsConfirm"), confirmLabel: t("endSessions"), tone: "danger",
    });
    if (!ok) return;
    const done = await post(t(self ? "endSessionsSelfDone" : "endSessionsDone"), () =>
      stepUpFetch("security-incident", `${path}/end-admin-sessions`, { method: "POST", body: "{}" }));
    if (done && self) window.location.assign("/admin/login");
  }

  async function selfConfirm() {
    // gebündelter Vorfall: nur die eigene Regel (neues Gerät) fällt weg, der Vorfall bleibt offen
    const bundled = (detail.rules?.length ?? 1) > 1;
    const ok = await confirm({ title: t("selfConfirmTitle"), message: t(bundled ? "selfConfirmBundledMessage" : "selfConfirmMessage"), confirmLabel: t("selfConfirm") });
    if (!ok) return;
    // 1.12: ohne Passkey - wirkt nur auf den Vorfall (wie ein Statuswechsel)
    await post(t(bundled ? "selfConfirmBundledDone" : "selfConfirmDone"), () =>
      browserApiFetch(`${path}/self-confirm`, { method: "POST", body: "{}" }));
  }

  if (!any) return null;
  return (
    <section className="admin-incident-side-section" aria-labelledby={`incident-${detail.id}-actions`}>
      <h3 id={`incident-${detail.id}-actions`} className="audit-detail-title">{t("title")}</h3>
      <div className="admin-incident-actions">
        {actions.self_confirm ? (
          <button type="button" className="button-secondary" disabled={busy} onClick={() => void selfConfirm()}>{t("selfConfirm")}</button>
        ) : null}
        {actions.revoke_device ? (
          <button type="button" className="button-secondary" disabled={busy} onClick={() => onPane("revoke")}>
            {actions.revoke_device === "passkey" ? t("revokePasskey") : t("revokeDevice")}
          </button>
        ) : null}
        {actions.end_admin_sessions ? (
          <button type="button" className="button-secondary" disabled={busy} onClick={() => void endSessions()}>{t("endSessions")}</button>
        ) : null}
        {actions.notify_tenants.length > 0 ? (
          <button type="button" className="button-secondary" disabled={busy} onClick={() => onPane("notify")}>{t("notifyTenants")}</button>
        ) : null}
        {canBlock ? (
          <button type="button" className="button-danger" disabled={busy} onClick={() => onPane("block")}>{tDetail("blockAction")}</button>
        ) : null}
      </div>
      <p className="field-help">{t("hint")}</p>
    </section>
  );
}

/** Kopf einer Unteransicht: Zurück zum Vorfall, Titel (bekommt beim Öffnen den Fokus), Beschreibung. */
export function IncidentPaneHead({ id, title, description, onBack }: { id: string; title: string; description?: string; onBack: () => void }) {
  const t = useTranslations("adminSecurity.incidents.detail");
  return (
    <div className="admin-incident-pane-head">
      <button type="button" className="button-ghost admin-incident-pane-back" onClick={onBack}>
        <span aria-hidden="true">←</span> {t("backToIncident")}
      </button>
      <h3 id={id} className="section-title" tabIndex={-1}>{title}</h3>
      {description ? <p className="muted">{description}</p> : null}
    </div>
  );
}

/** Mandanten informieren (Passkey security-incident): Auswahl der beteiligten Mandanten. */
export function NotifyTenantsPane({ detail, onBack, onChanged }: { detail: SecurityIncidentDetail; onBack: () => void; onChanged: () => void }) {
  const t = useTranslations("adminSecurity.incidents.actions");
  const locale = useLocale();
  const showToast = useToast();
  const candidates = detail.actions.notify_tenants;
  const [busy, setBusy] = useState(false);
  const [selected, setSelected] = useState<string[]>(() => candidates.filter((tenant) => !tenant.notified_at).slice(0, 1).map((tenant) => tenant.id));
  const toggle = (id: string) => setSelected((current) => (current.includes(id) ? current.filter((value) => value !== id) : [...current, id]));
  const headingId = `incident-${detail.id}-pane-notify`;
  return (
    <section className="admin-incident-pane" aria-labelledby={headingId}>
      <IncidentPaneHead id={headingId} title={t("notifyTitle")} description={t("notifyDescription")} onBack={onBack} />
      <ModalSaveForm
        className="section-stack"
        onSubmit={async (event) => {
          event.preventDefault();
          if (selected.length === 0) return;
          setBusy(true);
          try {
            await stepUpFetch("security-incident", `/api/admin/auth-security/incidents/${detail.id}/notify-tenants`, {
              method: "POST", body: JSON.stringify({ tenant_ids: selected }),
            });
            showToast(t("notifyDone", { count: selected.length }), "success");
            onChanged();
            onBack();
          } catch (error) {
            showToast(t("failed", { message: errorMessage(error) }), "error");
          } finally {
            setBusy(false);
          }
        }}
      >
        <fieldset className="admin-incident-tenant-list">
          <legend className="field-label">{t("notifyTenantsLabel")}</legend>
          {candidates.map((tenant) => (
            <label key={tenant.id} className="admin-incident-tenant">
              <input type="checkbox" checked={selected.includes(tenant.id)} onChange={() => toggle(tenant.id)} />
              <span className="admin-incident-tenant-text">
                <strong>{tenant.name}</strong>
                <span className="muted">{t("notifyCounts", { failures: tenant.failures, accounts: tenant.accounts })}</span>
                {tenant.notified_at ? <span className="muted">{t("notifiedAt", { time: formatDateTime(tenant.notified_at, locale) })}</span> : null}
              </span>
            </label>
          ))}
        </fieldset>
        <StatusBanner tone="info" message={t("notifyPrivacy")} />
        <div className="modal-actions">
          <button type="button" className="button-ghost" onClick={onBack}>{t("cancel")}</button>
          <button type="submit" className="button-primary" disabled={busy || selected.length === 0}>{t("notifySend", { count: selected.length })}</button>
        </div>
      </ModalSaveForm>
    </section>
  );
}

/** Gerät bzw. Passkey widerrufen (Passkey security-incident): lädt die Geräte des betroffenen Kontos. */
export function RevokeDevicePane({ detail, onBack, onChanged }: { detail: SecurityIncidentDetail; onBack: () => void; onChanged: () => void }) {
  const t = useTranslations("adminSecurity.incidents.actions");
  const tMfa = useTranslations("security.mfaFactorName");
  const locale = useLocale();
  const confirm = useConfirm();
  const showToast = useToast();
  const [devices, setDevices] = useState<IncidentDevices | null>(null);
  const [failed, setFailed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [tick, setTick] = useState(0);

  useEffect(() => {
    let alive = true;
    browserApiFetch<IncidentDevices>(`/api/admin/auth-security/incidents/${detail.id}/devices`)
      .then((result) => { if (alive) { setDevices(result); setFailed(false); } })
      .catch(() => { if (alive) setFailed(true); });
    return () => { alive = false; };
  }, [detail.id, tick]);

  async function revoke(deviceId: string | null, asPasskey = false) {
    const isPasskey = asPasskey || devices?.kind === "passkey";
    const ok = await confirm({
      title: isPasskey ? t("lockOneTitle") : deviceId ? t("revokeOneTitle") : t("revokeAllTitle"),
      message: isPasskey ? t("revokePasskeyConfirm") : deviceId ? t("revokeOneConfirm") : t("revokeAllConfirm"),
      confirmLabel: isPasskey ? t("lock") : deviceId ? t("revoke") : t("revokeAll"),
      tone: "danger",
    });
    if (!ok) return;
    setBusy(true);
    try {
      await stepUpFetch("security-incident", `/api/admin/auth-security/incidents/${detail.id}/revoke-device`, {
        method: "POST", body: JSON.stringify({ device_id: deviceId }),
      });
      showToast(deviceId ? t("revokeDone") : t("revokeAllDone"), "success");
      onChanged();
      setTick((value) => value + 1);
    } catch (error) {
      showToast(t("failed", { message: errorMessage(error) }), "error");
    } finally {
      setBusy(false);
    }
  }

  const passkey = devices?.kind === "passkey";
  // gleiche Login-Adresse auch als Plattform-Admin: dessen Passkeys zusätzlich zu den Geräten des Vereinskontos
  const extraPasskeys = devices?.kind === "device" ? devices.passkeys ?? [] : [];
  const headingId = `incident-${detail.id}-pane-revoke`;
  const passkeyTable = (items: IncidentPasskey[]) => {
    const active = items.filter((item) => !item.locked).length;
    return (
      <>
        {active <= 1 ? <StatusBanner tone="warning" message={t("lastPasskeyWarning")} /> : null}
        <DataTable density="compact" columns={[t("columns.passkey"), { key: "created", label: t("columns.created"), numeric: true }, { key: "lastUsed", label: t("columns.lastUsed"), numeric: true }, t("columns.action")]} emptyMessage={t("noDevices")}>
          {items.map((item) => (
            <tr key={item.id}>
              <td>{item.label?.trim() || (item.number ? t("passkeyNumber", { number: item.number }) : tMfa("webauthn"))}</td>
              <td className="num">{formatDateTime(item.created_at, locale)}</td>
              <td className="num">{item.last_used_at ? formatDateTime(item.last_used_at, locale) : "–"}</td>
              <td>
                {item.locked ? <Badge variant="neutral">{t("locked")}</Badge> : (
                  <button type="button" className="button-danger" disabled={busy || active <= 1} onClick={() => void revoke(item.id, true)}>{t("lock")}</button>
                )}
              </td>
            </tr>
          ))}
        </DataTable>
      </>
    );
  };
  // Geräte-Tabelle ohne Gerät: in der Tabelle steht «Keine aktiven Geräte»
  const revokeAllPossible = devices?.kind === "device" && devices.items.length > 1;
  return (
    <section className="admin-incident-pane" aria-labelledby={headingId}>
      <IncidentPaneHead
        id={headingId}
        title={passkey ? t("revokePasskey") : t("revokeDevice")}
        description={passkey ? t("passkeyDescription") : t("deviceDescription")}
        onBack={onBack}
      />
      {failed ? <StatusBanner tone="error" message={t("devicesFailed")} /> : null}
      {!devices && !failed ? <p className="muted">{t("loading")}</p> : null}
      {devices && devices.kind === null ? <StatusBanner tone="info" message={t("noAccount")} /> : null}
      {devices?.kind === "device" ? (
        <DataTable density="compact" columns={[t("columns.device"), t("columns.country"), { key: "lastSeen", label: t("columns.lastSeen"), numeric: true }, t("columns.incident"), t("columns.action")]} emptyMessage={t("noDevices")}>
          {devices.items.map((item) => (
            <tr key={item.id}>
              <td>{item.browser ?? t("unknownBrowser")}</td>
              <td>{item.country ? countryName(item.country, locale) ?? item.country : "–"}</td>
              <td className="num">{formatDateTime(item.last_seen_at, locale)}</td>
              <td>{item.seen_in_incident ? <Badge variant="warning" dot>{t("seenInIncident")}</Badge> : <span className="muted">{t("notSeen")}</span>}</td>
              <td><button type="button" className="button-danger" disabled={busy} onClick={() => void revoke(item.id)}>{t("revoke")}</button></td>
            </tr>
          ))}
        </DataTable>
      ) : null}
      {devices?.kind === "passkey" ? passkeyTable(devices.items) : null}
      {extraPasskeys.length > 0 ? (
        <section className="admin-incident-twin" aria-labelledby={`incident-${detail.id}-twin`}>
          <h4 id={`incident-${detail.id}-twin`} className="audit-detail-title">{t("adminPasskeysTitle")}</h4>
          <p className="muted">{t("adminPasskeysHint")}</p>
          {passkeyTable(extraPasskeys)}
        </section>
      ) : null}
      <div className="modal-actions">
        <button type="button" className="button-ghost" onClick={onBack}>{t("back")}</button>
        {revokeAllPossible ? (
          <button type="button" className="button-danger" disabled={busy} onClick={() => void revoke(null)}>{t("revokeAll")}</button>
        ) : null}
      </div>
    </section>
  );
}
