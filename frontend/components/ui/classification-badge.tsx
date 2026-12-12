"use client";

import { useTranslations } from "next-intl";

import { Badge, type BadgeVariant } from "@/components/ui/badge";
import type { ClassificationLevelKey } from "@/lib/permissions.generated";

/**
 * Klassifizierungsstufe eines Objekts (hocX 1.15) als Badge mit Text - nie nur über Farbe.
 *
 * Grundsatz «kein Badge ohne Durchsetzung»: nur dort einbauen, wo alle Ausgänge der Objektart die
 * Stufe bereits prüfen (Pakete K3-K5). `level` ist die wirksame Stufe (Maximum aus gewählter Stufe
 * und Mindeststufe aus dem Inhalt, wie backend/app/services/content_access.py::effective_level).
 */
// Stufen in Reihenfolge wie CLASSIFICATION_LEVELS (lib/permissions.generated.ts; der Test vergleicht
// beides). Bewusst nicht importiert: sonst trüge der gemeinsame Rechte-Baustein die Liste in jede
// Route (Bundle-Budget).
export const LEVEL_KEYS: readonly ClassificationLevelKey[] = ["public", "internal", "confidential", "strictly_confidential"];

const VARIANTS: Record<ClassificationLevelKey, BadgeVariant> = {
  public: "success",
  internal: "neutral",
  confidential: "warning",
  strictly_confidential: "danger",
};

export function classificationKey(level: number): ClassificationLevelKey | null {
  if (!Number.isInteger(level)) return null;
  return LEVEL_KEYS[level] ?? null;
}

export function ClassificationBadge({ level, className }: { level: number; className?: string }) {
  const t = useTranslations("common.classification");
  const key = classificationKey(level);
  if (key === null) return null;
  const label = t(key);
  return (
    <Badge variant={VARIANTS[key]} dot className={className}>
      <span aria-label={t("label", { level: label })}>{label}</span>
    </Badge>
  );
}
