import { ApiError, browserApiFetch } from "@/lib/api/client";
import type { LedgerAccountChart, LedgerAccountNode, LedgerCategory } from "@/types/api";

/**
 * Buchbare Konten eines Buchs für Auswahlfelder (Ertragskonto einer Beitragsart, Aufwandkonto einer Lieferantenrechnung,
 * Budgetkonto eines Finanzbeschlusses). Mit Buchhaltung der Kontenplan (`/api/finance/ledger-accounts`, Funktion
 * «Buchhaltung»); ohne Buchhaltung (403, nur Kassenbuch) die Kategorien des Buchs (`/api/finance/categories`, Funktion
 * «Finanzen») - beides sind dieselben Hauptbuchkonten, nur ohne Bilanzkonten und Gruppen. Andere Fehler werfen, damit
 * die Oberfläche sie zeigt statt einer leeren Liste («Keine Ergebnisse»).
 *
 * `path` hängt das aktive Buch an (`useActiveBook().withBook`), ohne Buch das Standard-Buch.
 */
export async function loadPostingAccounts(path: (url: string) => string = (url) => url): Promise<LedgerAccountNode[]> {
  try {
    const chart = await browserApiFetch<LedgerAccountChart>(path("/api/finance/ledger-accounts"));
    return chart?.accounts ?? [];
  } catch (error) {
    if (!(error instanceof ApiError) || error.status !== 403) throw error;
  }
  const categories = await browserApiFetch<LedgerCategory[]>(path("/api/finance/categories"));
  return (categories ?? []).map(categoryAsAccount);
}

export function categoryAsAccount(category: LedgerCategory): LedgerAccountNode {
  return {
    id: category.id,
    parent_id: null,
    kind: category.kind,
    number: category.number,
    name: category.name,
    template_key: category.template_key,
    is_group: false,
    is_system: category.is_system,
    is_archived: category.is_archived,
    is_money_account: false,
    finance_account_name: null,
    usage_count: category.usage_count,
  };
}
