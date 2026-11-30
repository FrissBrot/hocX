"use client";

import { useCallback, useEffect, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { ProfileCard } from "@/components/profile/profile-blocks";
import { Badge } from "@/components/ui/badge";
import { DataTable } from "@/components/ui/data-table";
import { useConfirm } from "@/contexts/confirm-context";
import { useToast } from "@/contexts/toast-context";
import { browserApiFetch } from "@/lib/api/client";
import { apiErrorMessage } from "@/lib/api/error-message";
import { COUNTRY_SOURCE_URL, countryName } from "@/lib/utils/country";
import { formatDateTime } from "@/lib/utils/format";
import type { KnownDevice, SessionDeviceList } from "@/types/api";

/**
 * «Angemeldete Geräte» im Profil › Sicherheit (Auth-Audit 2026-11-20, SEC-AUTH-011): aktive
 * Sitzungen mit grobem Gerät und letzter Aktivität, einzelne Sitzung abmelden, alle anderen
 * abmelden. Keine IP-Adressen - das Backend speichert sie nicht; nur das Land (Ländercode aus der
 * lokalen GeoIP-Datenbank, mit Quellenangabe DB-IP, CC BY 4.0).
 */
export function SessionsPanel({ open, onCount }: { open: boolean; /** Anzahl aktiver Sitzungen nach jedem Laden */ onCount?: (count: number) => void }) {
  const t = useTranslations("security.sessions");
  const tSecurity = useTranslations("security");
  const locale = useLocale();
  const confirm = useConfirm();
  const showToast = useToast();
  const [data, setData] = useState<SessionDeviceList | null>(null);
  const [devices, setDevices] = useState<KnownDevice[] | null>(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    try {
      const [sessions, known] = await Promise.all([
        browserApiFetch<SessionDeviceList>("/api/users/me/sessions"),
        browserApiFetch<KnownDevice[]>("/api/users/me/devices"),
      ]);
      setData(sessions);
      setDevices(known);
      onCount?.(sessions.sessions.length);
    } catch (error) {
      showToast(apiErrorMessage(error, tSecurity, "apiErrors", t("loadFailed")), "error");
    }
  }, [showToast, t, tSecurity, onCount]);

  useEffect(() => {
    if (open) void load();
    // Nur beim Öffnen laden (load hängt an nicht referenzstabilen Übersetzungsfunktionen)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open]);

  async function revoke(id: string) {
    if (!(await confirm({ message: t("revokeConfirm"), tone: "danger", confirmLabel: t("revoke") }))) return;
    setBusy(true);
    try {
      await browserApiFetch(`/api/users/me/sessions/${encodeURIComponent(id)}`, { method: "DELETE" });
      showToast(t("revoked"), "success");
      await load();
    } catch (error) {
      showToast(apiErrorMessage(error, tSecurity, "apiErrors", t("revokeFailed")), "error");
    } finally {
      setBusy(false);
    }
  }

  async function forgetDevice(id: string) {
    if (!(await confirm({ message: t("forgetConfirm"), tone: "danger", confirmLabel: t("forget") }))) return;
    setBusy(true);
    try {
      await browserApiFetch(`/api/users/me/devices/${encodeURIComponent(id)}`, { method: "DELETE" });
      showToast(t("forgotten"), "success");
      await load();
    } catch (error) {
      showToast(apiErrorMessage(error, tSecurity, "apiErrors", t("revokeFailed")), "error");
    } finally {
      setBusy(false);
    }
  }

  async function revokeOthers() {
    if (!(await confirm({ message: t("revokeOthersConfirm"), tone: "danger", confirmLabel: t("revokeOthers") }))) return;
    setBusy(true);
    try {
      const result = await browserApiFetch<{ revoked: number }>("/api/users/me/sessions/revoke-others", { method: "POST" });
      showToast(t("revokedOthers", { count: result.revoked }), "success");
      await load();
    } catch (error) {
      showToast(apiErrorMessage(error, tSecurity, "apiErrors", t("revokeFailed")), "error");
    } finally {
      setBusy(false);
    }
  }

  const others = data?.sessions.filter((session) => !session.current).length ?? 0;
  const hasCountry = Boolean(data?.sessions.some((session) => session.country) || devices?.some((device) => device.country));
  return (
    <>
      <ProfileCard
        title={t("title")}
        description={t("description")}
        actions={
          <button type="button" className="button-secondary button-danger" onClick={() => void revokeOthers()} disabled={busy || (others === 0 && !data?.legacy_session)}>
            {t("revokeOthers")}
          </button>
        }
      >
        <DataTable
          emptyMessage={data ? t("empty") : t("loading")}
          columns={[t("columns.device"), t("columns.lastSeen"), t("columns.since"), t("columns.actions")]}
        >
          {(data?.sessions ?? []).map((session) => (
            <tr key={session.id} className={session.current ? "sessions-row-current" : undefined}>
              <td>
                <strong>{session.user_agent_family ?? t("unknownDevice")}</strong>{" "}
                {session.current ? <Badge variant="info">{t("current")}</Badge> : null}
                {session.via_bridge ? <span className="field-help"> {t("viaBridge", { host: session.host ?? "" })}</span> : null}
                {session.country ? <span className="field-help sessions-country">{t("country", { country: countryName(session.country, locale) ?? session.country })}</span> : null}
              </td>
              <td>{formatDateTime(session.last_seen_at, locale)}</td>
              <td>{formatDateTime(session.created_at, locale)}</td>
              <td>
                {session.current ? null : (
                  <button type="button" className="button-secondary" onClick={() => void revoke(session.id)} disabled={busy}>
                    {t("revoke")}
                  </button>
                )}
              </td>
            </tr>
          ))}
        </DataTable>
        {data?.legacy_session ? <p className="field-help">{t("legacyHint")}</p> : null}
      </ProfileCard>
      <ProfileCard title={t("knownTitle")} description={t("knownDescription")}>
        <DataTable
          emptyMessage={devices ? t("knownEmpty") : t("loading")}
          columns={[t("columns.device"), t("columns.lastSeen"), t("columns.knownSince"), t("columns.actions")]}
        >
          {(devices ?? []).map((device) => (
            <tr key={device.id}>
              <td>
                <strong>{device.user_agent_family ?? t("unknownDevice")}</strong>{" "}
                {device.current ? <Badge variant="info">{t("current")}</Badge> : null}
                {device.country ? <span className="field-help sessions-country">{t("country", { country: countryName(device.country, locale) ?? device.country })}</span> : null}
              </td>
              <td>{formatDateTime(device.last_seen_at, locale)}</td>
              <td>{formatDateTime(device.created_at, locale)}</td>
              <td>
                <button type="button" className="button-secondary" onClick={() => void forgetDevice(device.id)} disabled={busy}>
                  {t("forget")}
                </button>
              </td>
            </tr>
          ))}
        </DataTable>
        {hasCountry ? (
          <p className="field-help">
            {t.rich("countrySource", {
              link: (chunks) => <a href={COUNTRY_SOURCE_URL} target="_blank" rel="noopener noreferrer">{chunks}</a>,
            })}
          </p>
        ) : null}
      </ProfileCard>
    </>
  );
}
