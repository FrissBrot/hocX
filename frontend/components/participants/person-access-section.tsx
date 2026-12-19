"use client";

import type { ReactNode, Ref } from "react";
import Link from "next/link";
import { useLocale, useTranslations } from "next-intl";

import { Badge } from "@/components/ui/badge";
import { DateInput } from "@/components/ui/date-input";
import { NavIcon, type NavIconKey } from "@/components/ui/nav-icons";
import { EffectivePermissions, RoleChecklist, permissionSources } from "@/components/users/role-fields";
import type { MfaState } from "@/components/users/access-helpers";
import { roleName } from "@/lib/permissions";
import { formatDate, formatDateTime } from "@/lib/utils/format";
import type { ParticipantSummary, RoleRead, UserMfaOverview } from "@/types/api";

type Tone = "neutral" | "info" | "ok" | "warn";

type Props = {
  person: ParticipantSummary;
  loginStatus: "active" | "invited" | "none";
  hasLeft: boolean;
  isSelf: boolean;
  // Nur mit Recht zur Zugangsverwaltung: Rollen, Aktionen, MFA, Vorschau
  canManage: boolean;
  busy: boolean;
  invite: { sent_at?: string | null; expires_at?: string | null } | null;
  canInvite: boolean;
  canSetPassword: boolean;
  inviteAvailable: boolean;
  mailDisturbed: boolean;
  emailChanged: boolean;
  mfa: UserMfaOverview | null;
  mfaStatus: MfaState;
  roles: RoleRead[];
  draftRoleIds: string[];
  savedRoleIds: string[];
  onRoleIdsChange: (ids: string[]) => void;
  // Befristetes Revisor-Recht (1.18, Paket 7): Ablaufdatum je Rolle (public_id -> «YYYY-MM-DD», leer = unbefristet)
  draftExpirations: Record<string, string>;
  onExpirationChange: (roleId: string, date: string) => void;
  actorPermissions: string[];
  enabledFeatures: string[];
  previewAllowed: boolean;
  previewOpen: () => void;
  onEditRole: (role: RoleRead) => void;
  onInvite: () => void;
  onRevokeInvite: () => void;
  onSetPassword: () => void;
  onOpenMfa: () => void;
  onRevokeLogin: () => void;
  sectionRef: Ref<HTMLElement>;
  titleRef: Ref<HTMLHeadingElement>;
};

function StatusCard({ tone, icon, title, text, actions, hint, rows }: { tone: Tone; icon: NavIconKey; title: string; text: string; actions?: ReactNode; hint?: ReactNode; rows?: ReactNode }) {
  return (
    <div className={`person-status person-status-${tone}`}>
      <div className="person-status-head">
        <span className="person-status-icon"><NavIcon name={icon} width={20} height={20} /></span>
        <div className="person-status-text">
          <strong>{title}</strong>
          <span>{text}</span>
        </div>
        {actions ? <div className="person-status-actions">{actions}</div> : null}
      </div>
      {hint ? <p className="person-status-hint">{hint}</p> : null}
      {rows ? <div className="person-status-rows">{rows}</div> : null}
    </div>
  );
}

/** Abschnitt «Login & Rollen» der Personenseite (Design «hocX Login und Rollen»): drei Blöcke
 * Anmeldung (Statuskarte je Zustand), Rollen (Kacheln bzw. Liste) und «Was das Konto darf». */
export function PersonAccessSection(props: Props) {
  const {
    person, loginStatus, hasLeft, isSelf, canManage, busy, invite, canInvite, canSetPassword, inviteAvailable, mailDisturbed, emailChanged,
    mfa, mfaStatus, roles, draftRoleIds, savedRoleIds, previewAllowed,
  } = props;
  const t = useTranslations("participants");
  const tRoles = useTranslations("roles");
  const tNav = useTranslations("nav");
  const tUsers = useTranslations("users");
  const locale = useLocale();

  const blocked = loginStatus === "active" && hasLeft;
  const rightsCount = permissionSources(roles, draftRoleIds, () => "").size;
  const roleNames = roles.filter((role) => draftRoleIds.includes(role.id)).map((role) => roleName(role, tNav)).sort((a, b) => a.localeCompare(b)).join(", ");
  const summaryBadge = blocked
    ? { variant: "warning" as const, label: t("person.access.statusBlocked") }
    : { variant: loginStatus === "active" ? "success" as const : loginStatus === "invited" ? "info" as const : "neutral" as const, label: t(`person.loginStatus.${loginStatus}`) };
  const rolesSavedOnly = draftRoleIds.length !== savedRoleIds.length || draftRoleIds.some((id) => !savedRoleIds.includes(id));
  // Befristbar sind nur zugewiesene, benutzerdefinierte Rollen (z. B. Revisor) - nie die Systemrollen
  // (keine Admin-Aussperrung; der Server lehnt sie ohnehin ab). 1.18, Paket 7.
  const expirableRoles = roles.filter((role) => draftRoleIds.includes(role.id) && role.system_key === null);

  const personActions = canManage ? (
    loginStatus === "none" ? (
      <>
        <button type="button" className="button-primary" disabled={busy || !canInvite} onClick={props.onInvite}>{t("invite.send")}</button>
        <button type="button" className="button-secondary button-ghost" disabled={busy || !canSetPassword} onClick={props.onSetPassword}>{t("person.setPassword")}</button>
      </>
    ) : loginStatus === "invited" ? (
      <>
        <button type="button" className="button-secondary" disabled={busy || !canInvite} onClick={props.onInvite}>{t("invite.resend")}</button>
        <button type="button" className="button-ghost" disabled={busy} onClick={props.onRevokeInvite}>{t("invite.revoke")}</button>
      </>
    ) : null
  ) : null;

  const noneHints = canManage && loginStatus === "none" ? (
    <>
      {t("person.access.inviteHint")}
      {!inviteAvailable ? <> {t("invite.mailOff")}</> : null}
      {inviteAvailable && mailDisturbed ? <> {t("invite.mailDisturbed")}</> : null}
      {emailChanged ? <> {t("invite.saveEmailFirst")}</> : null}
      {!person.email && !emailChanged ? <> {t("invite.needsEmail")}</> : null}
    </>
  ) : null;

  const activeRows = loginStatus === "active" && canManage ? (
    <>
      <div className="person-status-row">
        <span className="person-status-row-label">{t("person.access.rowMfa")}</span>
        {mfa ? (
          <Badge variant={mfaStatus === "active" ? "success" : mfaStatus === "missing" ? "warning" : "neutral"} dot>{tUsers(`access.mfa.${mfaStatus}`)}</Badge>
        ) : <span className="muted">–</span>}
        <span className="muted person-status-row-text">{mfaStatus === "optional" ? t("person.access.mfaOptional") : mfaStatus === "missing" ? t("person.access.mfaMissing") : t("person.access.mfaActive")}</span>
        {mfa ? <button type="button" className="button-secondary" onClick={props.onOpenMfa}>{tUsers("mfaButton")}</button> : <span />}
      </div>
      <div className="person-status-row">
        <span className="person-status-row-label">{t("person.access.rowLastLogin")}</span>
        <span>{person.last_login_at ? formatDateTime(person.last_login_at, locale) : t("person.access.neverLoggedIn")}</span>
        <span />
        <span />
      </div>
      {!isSelf ? (
        <div className="person-status-row person-status-row-danger">
          <span className="person-status-row-label">{tUsers("revokeLogin.action")}</span>
          <span className="muted person-status-row-text">{t("person.revokeHelp")}</span>
          <button type="button" className="button-secondary button-danger" disabled={busy} onClick={props.onRevokeLogin}>{tUsers("revokeLogin.action")}</button>
        </div>
      ) : null}
    </>
  ) : null;

  const invitedText = !canManage
    ? t("invite.pendingNoDetails")
    : invite?.sent_at
      ? t("invite.pendingSent", { sent: formatDateTime(invite.sent_at, locale), expires: formatDateTime(invite.expires_at ?? "", locale) })
      : t("invite.pendingQueued");

  return (
    <section ref={props.sectionRef} className="card section-card person-card person-access" aria-labelledby="person-login">
      <div className="person-card-intro">
        <h2 id="person-login" ref={props.titleRef} tabIndex={-1} className="person-section-title">{t("person.sections.login")}</h2>
        <p className="person-card-description">{t("person.descriptions.login")}</p>
        <div className="person-access-summary">
          <Badge variant={summaryBadge.variant} dot>{summaryBadge.label}</Badge>
          <span className="muted">{roleNames || tRoles("preview.noRoles")} · {tRoles("preview.rightsCount", { count: rightsCount })}</span>
        </div>
        {canManage ? <Link href="/users/roles" className="person-section-link">{t("person.rolesExplained")}</Link> : null}
      </div>
      <div className="person-card-body person-access-body">
        <section className="person-access-block" aria-labelledby="person-access-login">
          <h3 id="person-access-login">{t("person.access.blockLogin")}</h3>
          {loginStatus === "none" ? (
            <StatusCard tone="neutral" icon="lock" title={t("person.loginStatus.none")} text={t("person.access.noneText")} actions={personActions} hint={noneHints} />
          ) : null}
          {loginStatus === "invited" ? (
            <StatusCard tone="info" icon="lock" title={t("person.loginStatus.invited")} text={invitedText} actions={personActions} />
          ) : null}
          {loginStatus === "active" && !blocked ? (
            <StatusCard
              tone="ok"
              icon="lock"
              title={t("person.loginStatus.active")}
              text={person.email ? t("person.access.activeText", { email: person.email }) : t("person.access.activeTextNoEmail")}
              rows={activeRows}
            />
          ) : null}
          {blocked ? <StatusCard tone="warn" icon="lock" title={t("person.access.statusBlocked")} text={t("person.access.blockedText")} /> : null}
        </section>

        {canManage ? (
          <section className="person-access-block" aria-labelledby="person-access-roles">
            <div className="person-access-block-head">
              <h3 id="person-access-roles">{t("person.access.blockRoles")}</h3>
              <span className="muted">{tRoles("userRoles.help")}</span>
            </div>
            <RoleChecklist
              roles={roles}
              value={draftRoleIds}
              onChange={props.onRoleIdsChange}
              actorPermissions={props.actorPermissions}
              savedValue={savedRoleIds}
              onEditRole={props.onEditRole}
              rolesHref="/users/roles"
            />
            {expirableRoles.length ? (
              <div className="access-role-expiry">
                <span className="field-label">{tRoles("userRoles.expiryLabel")}</span>
                <span className="muted">{tRoles("userRoles.expiryHelp")}</span>
                {expirableRoles.map((role) => {
                  const value = props.draftExpirations[role.id] ?? "";
                  const expired = value !== "" && new Date(`${value}T23:59:59`).getTime() < Date.now();
                  return (
                    <div key={role.id} className="access-role-expiry-row">
                      <span className="access-role-expiry-name">{roleName(role, tNav)}</span>
                      <DateInput
                        value={value}
                        onChange={(next) => props.onExpirationChange(role.id, next)}
                        aria-label={tRoles("userRoles.expiryFor", { role: roleName(role, tNav) })}
                      />
                      {value === "" ? (
                        <span className="muted">{tRoles("userRoles.noExpiry")}</span>
                      ) : expired ? (
                        <Badge variant="warning">{tRoles("userRoles.expired")}</Badge>
                      ) : (
                        <span className="muted">{tRoles("userRoles.expiresOn", { date: formatDate(value) })}</span>
                      )}
                      {value !== "" ? (
                        <button type="button" className="button-ghost" onClick={() => props.onExpirationChange(role.id, "")}>
                          {tRoles("userRoles.expiryClear")}
                        </button>
                      ) : null}
                    </div>
                  );
                })}
              </div>
            ) : null}
          </section>
        ) : (
          <section className="person-access-block" aria-labelledby="person-access-roles">
            <h3 id="person-access-roles">{t("person.roles")}</h3>
            <span className="access-role-chips">
              {(person.roles ?? []).map((role) => {
                const expired = role.expires_at ? new Date(role.expires_at).getTime() < Date.now() : false;
                return (
                  <Badge key={role.id} variant={expired ? "warning" : "neutral"}>
                    {roleName(role, tNav)}
                    {role.expires_at ? ` · ${expired ? tRoles("userRoles.expired") : tRoles("userRoles.expiresOn", { date: formatDate(role.expires_at) })}` : ""}
                  </Badge>
                );
              })}
            </span>
          </section>
        )}

        {canManage ? (
          <section className="person-access-block" aria-labelledby="person-access-rights">
            <div className="person-access-block-head">
              <h3 id="person-access-rights">{t("person.access.blockRights")}</h3>
              <span className="muted">{t("person.access.rightsFrom")}</span>
            </div>
            <EffectivePermissions roles={roles} roleIds={draftRoleIds} enabledFeatures={props.enabledFeatures} />
            <div className="person-preview-row">
              <span className="person-preview-icon"><NavIcon name="search" width={18} height={18} /></span>
              <span className="person-preview-text">
                <strong>{t("person.previewAction")}</strong>
                <small>{!previewAllowed ? t("person.previewNotAllowed") : rolesSavedOnly ? t("person.previewSavedOnly") : t("person.previewHelp")}</small>
              </span>
              <button type="button" className="button-secondary" disabled={!previewAllowed || rolesSavedOnly} onClick={props.previewOpen}>{t("person.access.previewOpen")}</button>
            </div>
          </section>
        ) : null}
      </div>
    </section>
  );
}
