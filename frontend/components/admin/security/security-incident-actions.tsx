"use client";

import { useEffect, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { Badge } from "@/components/ui/badge";
import { DataTable } from "@/components/ui/data-table";
import { Modal, ModalSaveForm } from "@/components/ui/modal";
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

/**
 * Aktionen im Vorfall (1.7): Mandanten informieren, Gerät bzw. Passkey widerrufen, Admin-Sessions
 * beenden, «Das war ich». Nur owner (die Vorfall-Seite ist owner-only), jede Aktion mit Passkey
 * (Zweck security-incident) - das Backend prüft Zuständigkeit und Bereich noch einmal.
 */
export function IncidentActionsSection({ detail, onChanged }: { detail: SecurityIncidentDetail; onChanged: () => void }) {
  const t = useTranslations("adminSecurity.incidents.actions");
  const showToast = useToast();
  const confirm = useConfirm();
  const [busy, setBusy] = useState(false);
  const [notifyOpen, setNotifyOpen] = useState(false);
  const [devicesOpen, setDevicesOpen] = useState(false);
  const actions = detail.actions;
  const path = `/api/admin/auth-security/incidents/${detail.id}`;
  const any = !!actions && (actions.notify_tenants.length > 0 || actions.revoke_device !== null || actions.end_admin_sessions || actions.self_confirm);

  async function post(action: string, body: unknown, success: string): Promise<boolean> {
    setBusy(true);
    try {
      await stepUpFetch("security-incident", `${path}/${action}`, { method: "POST", body: JSON.stringify(body) });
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
    if (await post("end-admin-sessions", {}, t(self ? "endSessionsSelfDone" : "endSessionsDone")) && self) {
      window.location.assign("/admin/login");
    }
  }

  async function selfConfirm() {
    // gebündelter Vorfall: nur die eigene Regel (neues Gerät) fällt weg, der Vorfall bleibt offen
    const bundled = (detail.rules?.length ?? 1) > 1;
    const ok = await confirm({ title: t("selfConfirmTitle"), message: t(bundled ? "selfConfirmBundledMessage" : "selfConfirmMessage"), confirmLabel: t("selfConfirm") });
    if (ok) await post("self-confirm", {}, t(bundled ? "selfConfirmBundledDone" : "selfConfirmDone"));
  }

  if (!any) return null;
  return (
    <section className="audit-detail-section" aria-labelledby={`incident-${detail.id}-actions`}>
      <h3 id={`incident-${detail.id}-actions`} className="audit-detail-title">{t("title")}</h3>
      <p className="field-help">{t("hint")}</p>
      <div className="admin-security-block-actions admin-incident-actions">
        {actions.self_confirm ? (
          <button type="button" className="button-secondary" disabled={busy} onClick={() => void selfConfirm()}>{t("selfConfirm")}</button>
        ) : null}
        {actions.notify_tenants.length > 0 ? (
          <button type="button" className="button-secondary" disabled={busy} onClick={() => setNotifyOpen(true)}>{t("notifyTenants")}</button>
        ) : null}
        {actions.revoke_device ? (
          <button type="button" className="button-secondary" disabled={busy} onClick={() => setDevicesOpen(true)}>
            {actions.revoke_device === "passkey" ? t("revokePasskey") : t("revokeDevice")}
          </button>
        ) : null}
        {actions.end_admin_sessions ? (
          <button type="button" className="button-danger" disabled={busy} onClick={() => void endSessions()}>{t("endSessions")}</button>
        ) : null}
      </div>
      <NotifyTenantsModal
        open={notifyOpen}
        detail={detail}
        busy={busy}
        onClose={() => setNotifyOpen(false)}
        onSubmit={async (ids) => {
          if (await post("notify-tenants", { tenant_ids: ids }, t("notifyDone", { count: ids.length }))) setNotifyOpen(false);
        }}
      />
      {devicesOpen ? (
        <RevokeDeviceModal
          detail={detail}
          busy={busy}
          onClose={() => setDevicesOpen(false)}
          onRevoke={async (deviceId) => post("revoke-device", { device_id: deviceId }, deviceId ? t("revokeDone") : t("revokeAllDone"))}
        />
      ) : null}
    </section>
  );
}

function NotifyTenantsModal({
  open, detail, busy, onClose, onSubmit,
}: {
  open: boolean;
  detail: SecurityIncidentDetail;
  busy: boolean;
  onClose: () => void;
  onSubmit: (ids: string[]) => Promise<void>;
}) {
  const t = useTranslations("adminSecurity.incidents.actions");
  const locale = useLocale();
  const candidates = detail.actions.notify_tenants;
  const [selected, setSelected] = useState<string[]>(() => candidates.filter((tenant) => !tenant.notified_at).slice(0, 1).map((tenant) => tenant.id));
  const toggle = (id: string) => setSelected((current) => (current.includes(id) ? current.filter((value) => value !== id) : [...current, id]));
  return (
    <Modal open={open} title={t("notifyTitle")} description={t("notifyDescription")} onClose={onClose}>
      <ModalSaveForm
        className="section-stack"
        onSubmit={async (event) => {
          event.preventDefault();
          if (selected.length === 0) return;
          await onSubmit(selected);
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
        <StatusBanner tone="neutral" message={t("notifyPrivacy")} />
        <div className="modal-actions">
          <button type="button" className="button-ghost" onClick={onClose}>{t("cancel")}</button>
          <button type="submit" className="button-primary" disabled={busy || selected.length === 0}>{t("notifySend", { count: selected.length })}</button>
        </div>
      </ModalSaveForm>
    </Modal>
  );
}

function RevokeDeviceModal({
  detail, busy, onClose, onRevoke,
}: {
  detail: SecurityIncidentDetail;
  busy: boolean;
  onClose: () => void;
  onRevoke: (deviceId: string | null) => Promise<boolean>;
}) {
  const t = useTranslations("adminSecurity.incidents.actions");
  const tMfa = useTranslations("security.mfaFactorName");
  const locale = useLocale();
  const confirm = useConfirm();
  const [devices, setDevices] = useState<IncidentDevices | null>(null);
  const [failed, setFailed] = useState(false);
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
    if (await onRevoke(deviceId)) setTick((value) => value + 1);
  }

  const passkey = devices?.kind === "passkey";
  // gleiche Login-Adresse auch als Plattform-Admin: dessen Passkeys zusätzlich zu den Geräten des Vereinskontos
  const extraPasskeys = devices?.kind === "device" ? devices.passkeys ?? [] : [];
  const passkeyTable = (items: IncidentPasskey[]) => {
    const active = items.filter((item) => !item.locked).length;
    return (
      <>
        {active <= 1 ? <StatusBanner tone="warning" message={t("lastPasskeyWarning")} /> : null}
        <DataTable columns={[t("columns.passkey"), t("columns.created"), t("columns.lastUsed"), t("columns.action")]} emptyMessage={t("noDevices")}>
          {items.map((item) => (
            <tr key={item.id}>
              <td>{item.label?.trim() || (item.number ? t("passkeyNumber", { number: item.number }) : tMfa("webauthn"))}</td>
              <td>{formatDateTime(item.created_at, locale)}</td>
              <td>{item.last_used_at ? formatDateTime(item.last_used_at, locale) : "–"}</td>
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
  return (
    <Modal open title={passkey ? t("revokePasskey") : t("revokeDevice")} description={passkey ? t("passkeyDescription") : t("deviceDescription")} onClose={onClose} size="wide">
      {failed ? <StatusBanner tone="error" message={t("devicesFailed")} /> : null}
      {!devices && !failed ? <p className="muted">{t("loading")}</p> : null}
      {devices && devices.kind === null ? <StatusBanner tone="neutral" message={t("noAccount")} /> : null}
      {devices?.kind === "device" ? (
        <DataTable columns={[t("columns.device"), t("columns.country"), t("columns.lastSeen"), t("columns.incident"), t("columns.action")]} emptyMessage={t("noDevices")}>
          {devices.items.map((item) => (
            <tr key={item.id}>
              <td>{item.browser ?? t("unknownBrowser")}</td>
              <td>{item.country ? countryName(item.country, locale) ?? item.country : "–"}</td>
              <td>{formatDateTime(item.last_seen_at, locale)}</td>
              <td>{item.seen_in_incident ? <Badge variant="warning" dot>{t("seenInIncident")}</Badge> : <span className="muted">{t("notSeen")}</span>}</td>
              <td><button type="button" className="button-danger" disabled={busy} onClick={() => void revoke(item.id)}>{t("revoke")}</button></td>
            </tr>
          ))}
        </DataTable>
      ) : null}
      {devices?.kind === "passkey" ? passkeyTable(devices.items) : null}
      {devices?.kind === "device" && devices.items.length > 1 ? (
        <div className="modal-actions">
          <button type="button" className="button-danger" disabled={busy} onClick={() => void revoke(null)}>{t("revokeAll")}</button>
        </div>
      ) : null}
      {extraPasskeys.length > 0 ? (
        <section className="admin-incident-twin" aria-labelledby={`incident-${detail.id}-twin`}>
          <h3 id={`incident-${detail.id}-twin`} className="audit-detail-title">{t("adminPasskeysTitle")}</h3>
          <p className="muted">{t("adminPasskeysHint")}</p>
          {passkeyTable(extraPasskeys)}
        </section>
      ) : null}
    </Modal>
  );
}
