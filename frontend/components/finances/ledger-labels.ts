import type { LedgerCategory } from "@/types/api";

type TFunc = (key: string, values?: Record<string, string | number>) => string;

/** Anzeigename einer Kategorie bzw. eines Hauptbuchkontos: eigener Name, sonst die Übersetzung der
 * Vorlage (`finances.categories.templates.<key>`). `t` ist useTranslations("finances"). */
export function categoryLabel(category: Pick<LedgerCategory, "name" | "template_key">, t: TFunc): string {
  if (category.name) return category.name;
  if (category.template_key) return t(`categories.templates.${category.template_key}`);
  return "";
}

/** Kategorien für eine Buchungsrichtung: Einnahme → Ertrag, Ausgabe → Aufwand, beide → Umbuchung.
 * Archivierte nur, wenn die Buchung sie schon hat. */
export function categoriesFor(
  categories: LedgerCategory[],
  direction: "income" | "expense",
  currentId: string | null
): LedgerCategory[] {
  return categories.filter(
    (category) => (category.kind === direction || category.kind === "clearing") && (!category.is_archived || category.id === currentId)
  );
}
