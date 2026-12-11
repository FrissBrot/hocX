// Katalog der Gestaltung auf Abruf: mitgelieferte Designs (Alpin, Kreide …) und Systemvorlagen
// liegen zentral und werden erst beim Übernehmen als eigene Vorlage in den Verein kopiert. Seit
// 1.13 erscheinen alle Einträge - auch die Designs - schon im Erscheinungsbild der Organisation
// (Logo, Farben, Schriften, Fusszeile, Briefpapier) und werden so übernommen; das Beispiel-CD
// eines Designs gibt es nur noch auf Wunsch. Reine Hilfsfunktionen: sie bekommen ``t`` (Namespace
// documentStudio) übergeben.

import { templateDescription, templateDisplayName } from "@/components/documents/studio-labels";
import { DesignExample, DocumentTemplateDetail, DocumentTemplateInfo, DocumentTypeInfo, studioApi } from "@/lib/documents/api";

type TFunc = (key: string, values?: Record<string, string | number>) => string;

// Kategorie der Sitzungsdokumente (Protokoll, Einladung, Traktandenliste)
export const SESSION_CATEGORY = "protocols";

export type CatalogItem = {
  key: string;
  kind: "design" | "system";
  documentType: string;
  name: string;
  // Kurzname ohne Dokumenttyp («Alpin» statt «Protokoll Alpin») für die Galerie «Neue Vorlage»
  shortName: string;
  description: string;
  thumbnail: string;
  // Systemvorlage (nur kind="system")
  template: DocumentTemplateInfo | null;
  // Schon als eigene Vorlage übernommen
  adopted: boolean;
};

/** Design eines Katalog-Beispiels: «signal» für «signal» und «signal-todos». */
export function designOfExample(exampleKey: string): string {
  return exampleKey.split("-")[0];
}

/** Eigene und übernommene Vorlagen des Vereins (ohne den Katalog selbst). */
export function ownTemplates(templates: DocumentTemplateInfo[]): DocumentTemplateInfo[] {
  return templates.filter((item) => item.origin !== "system");
}

/** Alle Katalog-Einträge; ``brandVersion`` (Profil und Revision) aktualisiert die Vorschaubilder,
 * die mit dem Erscheinungsbild der Organisation gerendert werden. */
export function catalogItems(t: TFunc, templates: DocumentTemplateInfo[], designs: DesignExample[], brandVersion: string): CatalogItem[] {
  const active = templates.filter((item) => item.status === "active" && item.origin !== "system");
  const fromDesigns: CatalogItem[] = designs.map((design) => ({
    key: `design:${design.key}`,
    kind: "design",
    documentType: design.document_type,
    name: t("catalog.designName", { type: t(`docType.${design.document_type}`), design: t(`examples.items.${design.design}.name`) }),
    shortName: t(`examples.items.${design.design}.name`),
    // Protokoll-Designs beschreiben ihre Titelseite, die übrigen Dokumenttypen den Stil des Designs
    description: design.key === design.design ? t(`examples.items.${design.key}.description`) : t(`examples.styles.${design.design}`),
    thumbnail: studioApi.exampleThumbnailUrl(design.key, { version: brandVersion }),
    template: null,
    adopted: active.some((item) => item.catalog_key === design.key),
  }));
  const fromSystem: CatalogItem[] = templates
    .filter((item) => item.origin === "system" && item.status === "active" && item.published_revision)
    .map((item) => ({
      key: `system:${item.system_key ?? item.id}`,
      kind: "system",
      documentType: item.document_type,
      name: templateDisplayName(t, item),
      shortName: templateDisplayName(t, item),
      description: templateDescription(t, item),
      thumbnail: studioApi.thumbnailUrl(item.id, `${item.published_revision?.id ?? item.updated_at}:${brandVersion}`),
      template: item,
      adopted: active.some((own) => own.source_system_key === item.system_key),
    }));
  return [...fromDesigns, ...fromSystem];
}

/** Herkunft einer eigenen Vorlage: «Eigene» oder «Aus Katalog · Alpin». */
export function originLabel(t: TFunc, template: DocumentTemplateInfo): { label: string; fromCatalog: boolean } {
  if (template.catalog_key) return { label: t("catalog.fromCatalog", { name: t(`examples.items.${designOfExample(template.catalog_key)}.name`) }), fromCatalog: true };
  if (template.origin === "copy" && template.source_system_key) return { label: t("catalog.fromCatalog", { name: t(`system.${template.source_system_key}.name`) }), fromCatalog: true };
  return { label: t("origin.tenant"), fromCatalog: false };
}

/** Katalog-Eintrag als eigene Vorlage übernehmen: im Erscheinungsbild der Organisation (bzw.
 * ``brandId``), ein Design mit ``withBrand`` stattdessen samt seinem Beispiel-CD. */
export function adoptCatalogItem(item: CatalogItem, name: string, withBrand = false, brandId: string | null = null): Promise<DocumentTemplateDetail> {
  if (item.kind === "design") return studioApi.importExample(item.key.slice("design:".length), name, withBrand, brandId);
  return studioApi.duplicateTemplate(item.template!.id, name);
}

/** Dokumenttypen nach Kategorie gruppiert, in der Reihenfolge des Katalogs. */
export function typesByCategory(types: DocumentTypeInfo[], categories: string[]): { category: string; types: DocumentTypeInfo[] }[] {
  return categories
    .map((category) => ({ category, types: types.filter((type) => type.category === category) }))
    .filter((group) => group.types.length > 0);
}
