"use client";

import { useTranslations } from "next-intl";

import { Badge } from "@/components/ui/badge";
import { StatusBanner } from "@/components/ui/status-banner";
import { apiErrorCode } from "@/lib/api/error-message";
import type { ListCircleBinding } from "@/types/api";

/**
 * Kennzeichen an einer Liste, die Lesekreise steuert (1.16, L3; Backend L1
 * GET /api/list-circle-bindings): «Steuert Lesekreise: TK, Leitung» mit Link in die Verwaltung (nur
 * mit «Lesekreise verwalten»). Änderungen an einer solchen Liste ändern, wer Protokolle lesen darf,
 * und verlangen einen zweiten Faktor.
 */

const MAX_NAMES = 3;

const BOUND_ERROR_CODES = new Set([
  "list_bound_mfa_required",
  "list_bound_to_circle",
  "list_column_bound_to_circle",
  "circle_self_enrollment",
  "circle_mass_change",
  "circle_name_collision",
]);

/** Übersetzte Meldung für die Sperren gebundener Listen (sonst null: bisherige Meldung). */
export function useBoundListErrorMessage(): (error: unknown) => string | null {
  const t = useTranslations("listsCircles");
  return (error) => {
    const code = apiErrorCode(error);
    return code && BOUND_ERROR_CODES.has(code) ? t(`apiErrors.${code}`) : null;
  };
}

export function ListCircleBadge({ binding, canManageCircles = false }: { binding: ListCircleBinding | null | undefined; canManageCircles?: boolean }) {
  const t = useTranslations("listsCircles");
  if (!binding || binding.circles.length === 0) return null;
  const names = binding.circles.map((circle) => circle.name);
  const shown = names.slice(0, MAX_NAMES).join(", ");
  const text = names.length > MAX_NAMES ? t("badgeMore", { names: shown, count: names.length - MAX_NAMES }) : t("badge", { names: shown });
  return (
    <span className="u-flex u-wrap u-gap-2 u-center" data-testid="list-circle-badge">
      <Badge variant="info">{text}</Badge>
      {canManageCircles ? (
        <a className="help-popover-link" href="/users/reading-circles">{t("manageLink")}</a>
      ) : null}
    </span>
  );
}

/** Hinweis im Bearbeiten-Dialog bzw. vor dem Speichern: was eine Änderung bewirkt. */
export function ListCircleNotice({ binding }: { binding: ListCircleBinding | null | undefined }) {
  const t = useTranslations("listsCircles");
  if (!binding || binding.circles.length === 0) return null;
  return <StatusBanner tone="info" message={t("notice")} />;
}
