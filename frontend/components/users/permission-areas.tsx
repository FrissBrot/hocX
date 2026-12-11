"use client";

import type { ReactNode } from "react";
import { useTranslations } from "next-intl";

import { ActionIcon } from "@/components/ui/action-icons";
import { Badge } from "@/components/ui/badge";
import { NavIcon } from "@/components/ui/nav-icons";
import { isFinesFeature } from "@/lib/fines-access";
import { PERMISSION_AREAS, PERMISSIONS, type PermissionArea, type PermissionKey } from "@/lib/permissions.generated";

/** Eine Zeile je Recht des Katalogs: gehalten oder (bei «Auch zeigen, was fehlt») fehlend. */
export type PermissionRow = {
  key: PermissionKey;
  held: boolean;
  // Gehalten, wirkt aber nicht (Modul nicht gebucht): ausgegraut
  off?: boolean;
  // Reichweite «nur zugewiesene»
  assignedOnly?: boolean;
  // Modul nicht gebucht («none») bzw. nur lesend («read_only»)
  feature?: "none" | "read_only" | null;
  // Rollen, aus denen das Recht stammt («über …»)
  via?: string[];
};

export type PermissionAreaGroup = {
  area: PermissionArea;
  rows: PermissionRow[];
  // Wirkende Rechte des Bereichs («x von y»)
  granted: number;
  total: number;
  extra?: ReactNode;
};

/** Rechte je Bereich als Karten mit Zähler «x von y», Häkchen und Herkunftschip. Eine Gestaltung für
 * «Ansehen als …» und die Personenseite (Login & Rollen). `held` bestimmt, was ein Konto hat; der Katalog
 * (PERMISSIONS/PERMISSION_AREAS) liefert Bereiche und die fehlenden Rechte. `hideFines` (Bussen-System
 * aus, 1.15, useFinesEnabled): Bussen-Rechte weder zeigen noch zählen. */
export function buildPermissionGroups(
  held: Map<PermissionKey, Omit<PermissionRow, "key" | "held">>,
  extra?: (area: PermissionArea) => ReactNode,
  hideFines = false,
): PermissionAreaGroup[] {
  return PERMISSION_AREAS.map((area) => {
    const inArea = PERMISSIONS.filter((permission) => permission.area === area && !(hideFines && isFinesFeature(permission.feature)));
    const rows = inArea.map((permission): PermissionRow => {
      const entry = held.get(permission.key);
      return entry ? { key: permission.key, held: true, ...entry } : { key: permission.key, held: false };
    });
    return {
      area,
      rows,
      total: inArea.length,
      granted: rows.filter((row) => row.held && !row.off).length,
      extra: extra?.(area),
    };
  }).filter((group) => group.rows.some((row) => row.held));
}

export function PermissionAreaCards({ groups, showMissing }: { groups: PermissionAreaGroup[]; showMissing: boolean }) {
  const t = useTranslations("roles");
  return (
    <div className="permission-areas">
      {groups.map(({ area, rows, granted, total, extra }) => (
        <section key={area} className="permission-area">
          <header>
            <strong>{t(`areas.${area}`)}</strong>
            <span className="permission-area-count num">{t("preview.areaCount", { granted, total })}</span>
          </header>
          <ul>
            {rows.filter((row) => row.held || showMissing).map((row) => (
              <li key={row.key} className={!row.held ? "permission-row permission-row-missing" : row.off ? "permission-row permission-row-off" : "permission-row"}>
                {row.held ? <ActionIcon name="check" width={14} height={14} /> : <span className="permission-dash" aria-hidden="true" />}
                <span className="permission-row-label">{t(`permissions.${row.key}.label`)}</span>
                {!row.held ? <span className="visually-hidden">{t("preview.missingMark")}</span> : null}
                {row.assignedOnly ? <Badge variant="info">{t("scopes.assigned")}</Badge> : null}
                {row.feature === "none" ? <Badge variant="neutral">{t("featureMissing")}</Badge> : null}
                {row.feature === "read_only" ? <Badge variant="neutral">{t("preview.featureReadOnly")}</Badge> : null}
                {row.via && row.via.length > 0 ? (
                  <span className="permission-via" title={t("preview.grantedBy", { role: row.via.join(", ") })}>
                    <NavIcon name="users" />
                    <span className="visually-hidden">{t("preview.grantedBy", { role: "" })}</span>
                    {row.via.join(", ")}
                  </span>
                ) : null}
              </li>
            ))}
          </ul>
          {extra}
        </section>
      ))}
    </div>
  );
}
