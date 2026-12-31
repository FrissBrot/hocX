// Finanz-Archiv (1.19 B0): kleine Hilfen für Import-Dialog, Archivansicht und Statistik.
import type { ArchiveAccount, ArchiveAccountRef, ArchiveCategory } from "@/types/finance-archive";

type TFunc = (key: string, values?: Record<string, string | number>) => string;

/** Gefaltet wie im Backend (finance_archive_import.fold): klein, ohne Akzente, Satzzeichen als Leerzeichen. */
export function foldText(value: string): string {
  return value
    .normalize("NFKD")
    .replace(/[̀-ͯ]/g, "")
    .toLocaleLowerCase("de-CH")
    .replace(/[^\p{L}\p{N}_ ]+/gu, " ")
    .split(/\s+/)
    .filter(Boolean)
    .join(" ");
}

function words(value: string): Set<string> {
  return new Set(foldText(value).split(" ").filter((word) => word.length >= 3));
}

/** Sichtbarer Name eines Kontos: eigener Name, sonst die übersetzte Vorlage (`finances.categories.templates.<key>`). */
export function archiveAccountName(account: { name?: string | null; template_key?: string | null }, t: TFunc): string {
  if (account.name) return account.name;
  if (account.template_key) return t(`categories.templates.${account.template_key}`);
  return "";
}

export function archiveAccountLabel(account: ArchiveAccount, t: TFunc): string {
  return [account.number, archiveAccountName(account, t)].filter(Boolean).join(" ");
}

export function archiveRefLabel(ref: ArchiveAccountRef, t: TFunc): string {
  const name = archiveAccountName({ name: ref.account_name, template_key: ref.account_template_key }, t);
  return [ref.account_number, name].filter(Boolean).join(" ");
}

/**
 * Kontovorschlag für eine Kategorie mit den sichtbaren (übersetzten) Kontonamen: gleicher Name oder gleiche Nummer,
 * sonst das Konto mit den meisten gemeinsamen Wörtern (ab 3 Zeichen), bei Gleichstand die Art passend zur Richtung.
 * Kein Treffer: der Vorschlag des Backends (oder leer). Nur ein Vorschlag - die Person bestätigt oder leert ihn.
 */
export function suggestArchiveAccount(category: ArchiveCategory, accounts: ArchiveAccount[], t: TFunc): string | null {
  const key = foldText(category.category);
  if (!key) return null;
  const preferred = category.expense_rappen > category.income_rappen ? "expense" : "income";
  const named = accounts.map((account) => ({ account, name: archiveAccountName(account, t) }));
  const exact = named.filter(({ account, name }) => foldText(name) === key || (account.number && foldText(account.number) === key));
  if (exact.length) return (exact.find(({ account }) => account.kind === preferred) ?? exact[0]).account.id;
  const wanted = words(category.category);
  let best: { shared: number; match: boolean; id: string } | null = null;
  for (const { account, name } of named) {
    const shared = [...words(name)].filter((word) => wanted.has(word)).length;
    if (!shared) continue;
    const match = account.kind === preferred;
    if (!best || shared > best.shared || (shared === best.shared && match && !best.match)) best = { shared, match, id: account.id };
  }
  return best?.id ?? category.suggested_account_id ?? null;
}

/** Auffällig = mindestens eine Warnung ausser den rein informativen Arten (Summen-/Übertragszeile), wie im Backend. */
/** Nur Information, keine Auffälligkeit (wie INFO_WARNINGS im Backend). */
export const ARCHIVE_INFO_WARNINGS: ReadonlySet<string> = new Set(["sum_row", "carry_forward", "year_from_weekday"]);

export function isFlagged(warnings: readonly string[]): boolean {
  return warnings.some((code) => !ARCHIVE_INFO_WARNINGS.has(code));
}
