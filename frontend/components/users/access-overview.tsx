"use client";

import type { Route } from "next";
import Link from "next/link";

import { useMemo, useState } from "react";
import { useRouter } from "next/navigation";
import { useTranslations } from "next-intl";

import { mfaState, rolesNeedMfa, type MfaState } from "@/components/users/access-helpers";
import { Badge } from "@/components/ui/badge";
import { DataTable } from "@/components/ui/data-table";
import { FilterTabs } from "@/components/ui/filter-tabs";
import { SearchInput } from "@/components/ui/search-input";
import { roleName } from "@/lib/permissions";
import { avatarTone, participantInitials } from "@/lib/utils/avatar";
import { swissDateToday } from "@/lib/utils/participant-membership";
import type { ParticipantInvite, RoleRead, UserSummary } from "@/types/api";

type Props = {
  users: UserSummary[];
  invites: ParticipantInvite[];
  roles: RoleRead[];
  tenantRequiresMfa: boolean;
  /** «Wer fehlt?» (1.16): Logins unter der Pflicht ohne zweiten Faktor bzw. ohne Passkey
   * (GET /api/users/mfa-policy, nur hat/hat nicht). Fehlt es, rechnet die Seite die MFA-Pflicht selbst. */
  missing?: { mfa: string[]; passkey: string[] } | null;
  /** Vorgewählter Filter, z. B. über den Link «Wer fehlt?» auf der Sicherheitsseite */
  initialFilter?: AccessFilter;
};

export type AccessFilter = "all" | "mfaMissing" | "passkeyMissing";

type Row = { user: UserSummary; status: "active" | "invited" | "inactive"; mfa: MfaState; passkeyMissing: boolean };

const MFA_BADGE: Record<MfaState, "success" | "warning" | "neutral"> = { active: "success", missing: "warning", optional: "neutral" };

/** Zugriff › Wer hat Zugriff: nur Übersicht. Logins und Rollen ändert man auf der Personenseite
 * (/participants/[id], Konzept «Personen an einem Ort»). */
export function AccessOverview({ users, invites, roles, tenantRequiresMfa, missing = null, initialFilter = "all" }: Props) {
  const t = useTranslations("users");
  const tNav = useTranslations("nav");
  const router = useRouter();
  const [filter, setFilter] = useState<AccessFilter>(initialFilter === "passkeyMissing" && !missing ? "all" : initialFilter);
  const [search, setSearch] = useState("");

  const rows = useMemo<Row[]>(() => {
    const invited = new Set(invites.map((invite) => invite.participant_id));
    const mfaMissing = missing ? new Set(missing.mfa) : null;
    const passkeyMissing = new Set(missing?.passkey ?? []);
    const today = swissDateToday();
    return users
      .filter((user) => user.login_enabled || invited.has(user.id))
      .map((user) => {
        const required = tenantRequiresMfa || rolesNeedMfa(roles, user.roles.map((role) => role.id));
        // Ein Austrittsdatum vor heute sperrt den Login wie Deaktivieren (Backend AppUser.has_left)
        const hasLeft = Boolean(user.left_at && user.left_at < today);
        const status: Row["status"] = !user.login_enabled ? "invited" : user.is_active && !hasLeft ? "active" : "inactive";
        // Pflicht laut Server (dieselbe Entscheidung wie beim Login), sonst aus Rollen und Organisation
        const mfa = status !== "active" ? "optional"
          : mfaMissing ? (mfaMissing.has(user.id) ? "missing" : mfaState(Boolean(user.mfa_enabled), false))
          : mfaState(Boolean(user.mfa_enabled), required);
        return { user, status, mfa, passkeyMissing: status === "active" && passkeyMissing.has(user.id) };
      })
      .sort((a, b) => a.user.display_name.localeCompare(b.user.display_name));
  }, [users, invites, roles, tenantRequiresMfa, missing]);

  const missingCount = rows.filter((row) => row.mfa === "missing").length;
  const passkeyCount = rows.filter((row) => row.passkeyMissing).length;
  const query = search.trim().toLowerCase();
  const visible = rows
    .filter((row) => filter === "all" || (filter === "passkeyMissing" ? row.passkeyMissing : row.mfa === "missing"))
    .filter((row) => !query || `${row.user.display_name} ${row.user.email ?? ""} ${row.user.roles.map((role) => roleName(role, tNav)).join(" ")}`.toLowerCase().includes(query));

  return (
    <div className="grid">
      <div className="page-header">
        <div>
          <h1 className="page-title">{t("access.title")}</h1>
          <p className="muted">{t("access.description")}</p>
        </div>
      </div>
      <div className="list-filter-row" data-help-id="access_who_missing">
        <FilterTabs
          value={filter}
          onChange={setFilter}
          options={[
            { value: "all", label: t("access.filterAll"), count: rows.length },
            { value: "mfaMissing", label: t("access.filterMfaMissing"), count: missingCount },
            ...(missing ? [{ value: "passkeyMissing" as const, label: t("access.filterPasskeyMissing"), count: passkeyCount }] : []),
          ]}
        />
        <div className="list-filter-search">
          <SearchInput value={search} onChange={setSearch} placeholder={t("searchUsers")} />
        </div>
      </div>
      <DataTable
        className="data-table-lg"
        emptyMessage={search.trim() ? t("emptySearch") : t("access.empty")}
        columns={[t("access.columns.person"), t("access.columns.status"), t("access.columns.roles"), t("access.columns.mfa")]}
        footer={<span>{t("access.footerHint")}</span>}
      >
        {visible.map(({ user, status, mfa }) => (
          <tr
            key={user.id}
            className={`table-row-clickable${status === "inactive" ? " participant-row-inactive" : ""}`}
            onClick={() => router.push(`/participants/${user.id}` as Route)} // a11y-ok: Maus-Abkürzung, Tastatur über table-row-link (Name)
          >
            <td>
              <div className="participant-name-cell">
                <span className={`participant-avatar participant-avatar-tone-${avatarTone(user.id)}`} aria-hidden="true">
                  {participantInitials(user)}
                </span>
                <div className="participant-name-text">
                  {/* Tastatur: Name als Link zur Person, die Zeile bleibt für die Maus klickbar */}
                  <Link href={`/participants/${user.id}` as Route} className="table-row-link" onClick={(event) => event.stopPropagation()}>
                    {user.display_name}
                  </Link>
                  <span className="participant-name-sub">{user.email ?? t("access.noEmail")}</span>
                </div>
              </div>
            </td>
            <td>
              <Badge variant={status === "active" ? "success" : status === "invited" ? "info" : "neutral"}>{t(`access.status.${status}`)}</Badge>
            </td>
            <td>
              <span className="access-role-chips">
                {user.roles.length
                  ? user.roles.map((role) => <Badge key={role.id} variant="neutral">{roleName(role, tNav)}</Badge>)
                  : <span className="muted">{t("access.noRole")}</span>}
              </span>
            </td>
            <td>{status !== "active" ? <span className="muted">–</span> : <Badge variant={MFA_BADGE[mfa]} dot>{t(`access.mfa.${mfa}`)}</Badge>}</td>
          </tr>
        ))}
      </DataTable>
    </div>
  );
}
