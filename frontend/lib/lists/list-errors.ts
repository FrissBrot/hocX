// Fehlercodes der Listen-Feldtypen (1.17, backend services/field_values + list_service) in die
// Sprache der Person übersetzen. Unbekannte Codes: null (Aufrufer zeigt die Backend-Meldung).
import { ApiError } from "@/lib/api/client";
import type { ListColumn } from "@/types/api";

type TFunc = (key: string, values?: Record<string, string | number | Date>) => string;

const FIELD_ERROR_CODES = new Set([
  "list_required_missing",
  "list_option_in_use",
  "list_option_move_required",
  "list_option_move_invalid",
  "field_value_invalid",
  "field_value_too_long",
  "field_option_unknown",
  "field_option_duplicate",
  "field_config_invalid",
  // Profil aus Listen und Funktions-Liste (1.17, P3)
  "list_profile_label_missing",
  "list_profile_person_missing",
  "list_profile_column_invalid",
  "list_profile_since_invalid",
  "list_system_profile_required",
  "list_system_active_required",
  "list_system_column_protected",
  "list_system_protected",
]);

/** `t` aus useTranslations("lists"); Texte unter `errors.<code>`. */
export function listFieldErrorMessage(error: unknown, columns: ListColumn[], t: TFunc): string | null {
  if (!(error instanceof ApiError) || !error.detail || typeof error.detail !== "object") return null;
  const detail = error.detail as { code?: unknown; columns?: unknown; options?: unknown };
  const code = typeof detail.code === "string" ? detail.code : "";
  if (!FIELD_ERROR_CODES.has(code)) return null;
  const keys = Array.isArray(detail.columns) ? detail.columns.map(String) : [];
  const titles = keys.map((key) => columns.find((column) => column.id === key)?.title ?? "").filter(Boolean).join(", ");
  const options = Array.isArray(detail.options)
    ? detail.options.map((option) => `«${String((option as { label?: unknown }).label ?? "")}» (${Number((option as { count?: unknown }).count ?? 0)})`).join(", ")
    : "";
  return t(`errors.${code}`, { titles, options });
}
