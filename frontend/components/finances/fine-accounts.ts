/** Bussen laufen nur über Konten in der Organisationswährung (1.13): Fremdwährungskonten stehen bei
 * Tarif, Pendenzen-Regel und neuer Busse nicht zur Wahl (das Backend lehnt sie ab,
 * Code `foreign_currency_account`). */
export function fineAccounts<T extends { is_foreign_currency?: boolean }>(accounts: T[]): T[] {
  return accounts.filter((account) => !account.is_foreign_currency);
}
