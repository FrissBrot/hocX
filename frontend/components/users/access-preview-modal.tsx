"use client";

import type { Route } from "next";
import Link from "next/link";
import { useEffect, useId, useMemo, useState } from "react";
import { useTranslations } from "next-intl";

import { ActionIcon } from "@/components/ui/action-icons";
import { buildNav, buildSettingsNav, SETTINGS_GROUP, type NavSession } from "@/components/ui/app-shell-nav";
import { Badge } from "@/components/ui/badge";
import { Modal } from "@/components/ui/modal";
import { NavIcon, type NavIconKey } from "@/components/ui/nav-icons";
import { buildPermissionGroups, PermissionAreaCards } from "@/components/users/permission-areas";
import { StatusBanner } from "@/components/ui/status-banner";
import { Switch } from "@/components/ui/switch";
import { ApiError, browserApiFetch } from "@/lib/api/client";
import { apiErrorCode, apiErrorMessage } from "@/lib/api/error-message";
import { useFinesEnabled } from "@/lib/fines";
import { roleName } from "@/lib/permissions";
import type { PermissionKey } from "@/lib/permissions.generated";
import type { AccessPreview } from "@/types/api";

type Props = {
  open: boolean;
  onClose: () => void;
  // public_id des Kontos (= Personen-ID)
  userId: string;
  name: string;
  // Verlauf nur verlinken, wenn der Betrachter ihn lesen darf (activity.read)
  canViewHistory?: boolean;
};

type FactTone = "ok" | "warn" | "neutral";

/** Die Vorschau wurde abgelehnt, weil das Konto Rechte hat, die der Betrachter selbst nicht hat. */
function isNotHeld(error: unknown): boolean {
  return error instanceof ApiError && error.status === 403 && apiErrorCode(error) === "permission_not_held";
}

function initials(name: string): string {
  return name.split(/\s+/).filter(Boolean).slice(0, 2).map((part) => part[0]!.toUpperCase()).join("");
}

function Fact({ tone, icon, label, value, children }: { tone: FactTone; icon: NavIconKey; label: string; value: string; children?: React.ReactNode }) {
  return (
    <div className={`access-preview-fact access-preview-fact-${tone}`}>
      <span className="access-preview-fact-icon"><NavIcon name={icon} /></span>
      <span className="access-preview-fact-text">
        <small>{label}</small>
        <strong>{value}</strong>
        {children}
      </span>
    </div>
  );
}

/** «Ansehen als …» (Plan «Berechtigungen», Phase 7, Neugestaltung 1.14): zeigt, welche Menüpunkte,
 * Rechte und Abgaben ein Konto sieht und aus welcher Rolle jedes Recht kommt. Nur lesend - das
 * Backend berechnet die Rechte ohne Sitzung des Kontos (GET /api/users/{id}/access-preview,
 * access.manage, im Verlauf vermerkt); die Navigation kommt aus derselben Funktion wie die echte
 * Seitenleiste (buildNav), die Rechte aus dem Katalog (PERMISSIONS/PERMISSION_AREAS). */
export function AccessPreviewModal({ open, onClose, userId, name, canViewHistory = false }: Props) {
  const t = useTranslations("roles");
  const tNav = useTranslations("nav");
  const tCommon = useTranslations("common");
  const tSecurity = useTranslations("security");
  const headingId = useId();
  const [preview, setPreview] = useState<AccessPreview | null>(null);
  // Fehler roh speichern und erst beim Rendern übersetzen (Effekt hängt nur an Konto und open)
  const [error, setError] = useState<unknown>(null);
  const [showMissing, setShowMissing] = useState(false);

  useEffect(() => {
    if (!open) return;
    let cancelled = false;
    setPreview(null);
    setError(null);
    browserApiFetch<AccessPreview>(`/api/users/${userId}/access-preview`)
      .then((result) => {
        if (!cancelled) setPreview(result);
      })
      .catch((caught: unknown) => {
        if (!cancelled) setError(caught ?? new Error());
      });
    return () => {
      cancelled = true;
    };
  }, [open, userId]);

  const navSession = useMemo<NavSession | null>(() => {
    if (!preview) return null;
    return {
      permissions: preview.permissions.map((item) => item.key),
      current_tenant: {
        id: "",
        name: "",
        profile_image_path: null,
        profile_image_url: null,
        enabled_features: preview.enabled_features,
        read_only_features: preview.read_only_features,
      },
    };
  }, [preview]);

  const nav = useMemo(() => (navSession ? buildNav(navSession) : []), [navSession]);
  const settingsLinks = useMemo(() => (navSession ? buildSettingsNav(navSession).flatMap((group) => group.links) : []), [navSession]);
  const menuCount = nav.reduce((sum, group) => sum + group.links.length, 0) + settingsLinks.length;

  // Bussen-System aus (1.15): Bussen-Rechte nicht zeigen (die Rollen behalten sie)
  const showsFines = useFinesEnabled();
  const groups = useMemo(() => {
    if (!preview) return [];
    const held = new Map(preview.permissions.map((item) => [item.key as PermissionKey, {
      off: !item.effective,
      assignedOnly: item.scope === "assigned",
      feature: item.feature_access === "full" ? null : item.feature_access,
      via: item.granted_by.map((role) => roleName(role, tNav)),
    }]));
    return buildPermissionGroups(held, (area) => (area === "submissions" && preview.submissions ? (
      <div className="access-preview-submissions">
        <NavIcon name="submissions" />
        <span>
          <strong>{preview.submissions.scope === "all"
            ? t("preview.submissionsAll", { count: preview.submissions.visible_count })
            : t("preview.submissionsAssigned", { count: preview.submissions.visible_count })}</strong>
          {preview.submissions.assigned.length > 0 ? (
            <ul>
              {preview.submissions.assigned.map((item) => <li key={item.id}>{item.title}</li>)}
            </ul>
          ) : null}
        </span>
      </div>
    ) : null), !showsFines);
  }, [preview, t, tNav, showsFines]);

  const effectiveCount = preview ? preview.permissions.filter((item) => item.effective || item.feature_access === "read_only").length : 0;
  const restrictedCount = preview ? preview.permissions.filter((item) => !item.effective || item.feature_access === "read_only").length : 0;

  const personHref = `/participants/${userId}#person-login` as Route;
  const denied = isNotHeld(error);

  const header = (
    <div className="access-preview-who">
      <span className="access-preview-avatar" aria-hidden="true">{initials(name)}</span>
      <div>
        <p className="access-preview-eyebrow">{t("preview.eyebrow")}</p>
        <h2 id={headingId} className="access-preview-name">{name}</h2>
        <p className="muted">{t("preview.description")}</p>
      </div>
    </div>
  );

  const footer = (
    <>
      {preview ? (
        <Link href={personHref} className="button-secondary button-ghost" onClick={onClose}>{t("preview.editRoles")}</Link>
      ) : <span />}
      <button type="button" className="button-primary" onClick={onClose}>{tCommon("close")}</button>
    </>
  );

  const loginFact = !preview ? null : !preview.is_active ? (
    <Fact tone="warn" icon="lock" label={t("preview.loginLabel")} value={t("preview.loginInactive")}>
      <Link href={personHref} className="access-preview-link" onClick={onClose}>{t("preview.toPerson")} ↗</Link>
    </Fact>
  ) : !preview.login_enabled ? (
    <Fact tone="warn" icon="lock" label={t("preview.loginLabel")} value={t("preview.loginNotEnabled")}>
      <Link href={personHref} className="access-preview-link" onClick={onClose}>{t("preview.unlock")} ↗</Link>
    </Fact>
  ) : (
    <Fact tone="ok" icon="lock" label={t("preview.loginLabel")} value={t("preview.loginEnabled")} />
  );

  const mfaMissing = preview ? preview.mfa_required && !preview.mfa_active : false;
  const mfaValue = !preview ? "" : preview.mfa_required
    ? t(preview.mfa_active ? "preview.mfaRequiredActive" : "preview.mfaRequiredMissing")
    : t(preview.mfa_active ? "preview.mfaOptionalActive" : "preview.mfaOptionalMissing");

  return (
    <Modal
      open={open}
      onClose={onClose}
      title={t("preview.title", { name })}
      size="wide"
      className="access-preview-modal"
      header={header}
      labelledBy={headingId}
      footer={denied ? <><span /><button type="button" className="button-primary" onClick={onClose}>{tCommon("close")}</button></> : footer}
    >
      {denied ? (
        <div className="access-preview-denied">
          <span className="access-preview-denied-icon"><NavIcon name="lock" width={22} height={22} /></span>
          <div>
            <strong>{t("preview.deniedTitle")}</strong>
            <p className="muted">{t("preview.deniedText")}</p>
          </div>
        </div>
      ) : null}
      {error && !denied ? <StatusBanner tone="error" message={apiErrorMessage(error, tSecurity, "apiErrors", t("preview.loadFailed"))} /> : null}
      {!preview && !error ? (
        <div className="access-preview-loading" aria-busy="true">
          <div className="access-preview-facts">
            {[0, 1, 2].map((index) => <span key={index} className="access-preview-skeleton access-preview-skeleton-fact" />)}
          </div>
          <div className="access-preview-grid">
            <span className="access-preview-skeleton access-preview-skeleton-block" />
            <span className="access-preview-skeleton access-preview-skeleton-block" />
          </div>
          <p className="muted access-preview-loading-text">{t("preview.loading")}</p>
        </div>
      ) : null}
      {preview ? (
        <div className="access-preview">
          <div className="access-preview-facts">
            {loginFact}
            <Fact
              tone="neutral"
              icon="users"
              label={t("preview.rolesLabel")}
              value={preview.roles.length ? preview.roles.map((role) => roleName(role, tNav)).join(", ") : t("preview.noRoles")}
            >
              <Link href={personHref} className="access-preview-link" onClick={onClose}>{t("preview.editRoles")} ↗</Link>
            </Fact>
            <Fact tone={mfaMissing ? "warn" : "neutral"} icon="shield" label={t("preview.mfaLabel")} value={mfaValue} />
          </div>

          {!preview.is_active || !preview.login_enabled ? (
            <StatusBanner tone="warning" message={t(preview.is_active ? "preview.bannerNotEnabled" : "preview.bannerInactive", { name: preview.display_name })} />
          ) : null}
          {mfaMissing ? <StatusBanner tone="warning" message={t("preview.bannerMfa")} /> : null}

          <div className="access-preview-grid">
            <section className="access-preview-left" aria-labelledby={`${headingId}-sidebar`}>
              <div className="access-preview-col-head">
                <h3 id={`${headingId}-sidebar`}>{t("preview.sidebar")}</h3>
                <span className="muted">{t("preview.menuCount", { count: menuCount })}</span>
              </div>
              <div className="access-preview-sidebar" role="group" aria-label={t("preview.sidebarLabel")}>
                {menuCount === 0 ? <span className="muted">{t("preview.navigationEmpty")}</span> : null}
                {nav.map((group) => (
                  <div key={group.titleKey ?? "start"} className="access-preview-sidebar-group">
                    {group.titleKey ? <span className="access-preview-sidebar-title">{tNav(group.titleKey)}</span> : null}
                    <ul>
                      {group.links.map((link) => (
                        <li key={link.href}>
                          <NavIcon name={link.icon} />
                          <span>{tNav(link.labelKey)}</span>
                        </li>
                      ))}
                    </ul>
                  </div>
                ))}
                {settingsLinks.length > 0 ? (
                  <div className="access-preview-sidebar-foot">
                    <span className="access-preview-sidebar-settings">{tNav(SETTINGS_GROUP)}</span>
                    <ul>
                      {settingsLinks.map((link) => (
                        <li key={link.href}>
                          <NavIcon name={link.icon} />
                          <span>{tNav(link.labelKey)}</span>
                        </li>
                      ))}
                    </ul>
                  </div>
                ) : null}
              </div>
            </section>

            <section className="access-preview-right" aria-labelledby={`${headingId}-rights`}>
              <div className="access-preview-col-head">
                <h3 id={`${headingId}-rights`}>{t("preview.rights")}</h3>
                <span className="muted">
                  {restrictedCount > 0
                    ? t("preview.rightsCountRestricted", { effective: effectiveCount, restricted: restrictedCount })
                    : t("preview.rightsCount", { count: effectiveCount })}
                </span>
                <Switch className="access-preview-toggle" checked={showMissing} onChange={setShowMissing} label={t("preview.showMissing")} />
              </div>
              <p className="access-preview-legend">
                <Badge variant="info">{t("scopes.assigned")}</Badge>
                <Badge variant="neutral">{t("featureMissing")}</Badge>
                <span className="permission-via"><NavIcon name="users" />{t("preview.legendSource")}</span>
              </p>
              {groups.length === 0 ? <span className="muted">{t("effective.none")}</span> : null}
              <PermissionAreaCards groups={groups} showMissing={showMissing} />
            </section>
          </div>

          <p className="access-preview-note">
            <NavIcon name="shield" />
            <span><strong>{t("preview.noteStrong")}</strong> {t("preview.noteRest")}</span>
            {canViewHistory ? (
              <Link href={"/tenant-settings/activity?action=user.access_previewed" as Route} className="access-preview-link" onClick={onClose}>{t("preview.history")} ↗</Link>
            ) : null}
          </p>
        </div>
      ) : null}
    </Modal>
  );
}
