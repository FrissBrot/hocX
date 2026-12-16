import { ApiError } from "@/lib/api/client";

// Gemeinsam für Desktop (list-manager.tsx) und Mobil (mobile-lists.tsx).

type TFunc = (key: string, values?: Record<string, string | number | Date>) => string;

type ListUsage = { kind: "element" | "protocol"; name: string; number?: string };

/** 409 beim Löschen: Fundstellen nennen statt nur «noch verknüpft» (Audit 07, U4). */
export function listDeleteErrorMessage(error: unknown, t: TFunc): string | null {
  if (!(error instanceof ApiError) || error.status !== 409) return null;
  const detail = error.detail as { code?: string; usages?: ListUsage[] } | undefined;
  if (detail?.code !== "list_in_use" || !Array.isArray(detail.usages)) return null;
  const places = detail.usages
    .map((usage) => (usage.kind === "protocol" ? t("usage.protocol", { number: usage.number ?? usage.name }) : t("usage.element", { name: usage.name })))
    .join(", ");
  return t("toasts.listInUse", { places });
}
