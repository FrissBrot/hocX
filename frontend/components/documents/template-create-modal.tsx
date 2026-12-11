"use client";

// Neue Vorlage als Galerie (1.15, Designer D3): oben der Dokumenttyp als Reiter, darunter die
// Vorschaukarten der Designs bzw. Katalogvorlagen im eigenen Erscheinungsbild plus «Leere Vorlage».
// Ein Klick wählt, der Name wird vorgeschlagen. Kopie einer eigenen Vorlage, ein anderes
// Erscheinungsbild und der Name stehen unter «Weitere Möglichkeiten». Übernommen wird nur genau
// diese eine Vorlage; sie nutzt das gewählte Erscheinungsbild, es entsteht kein neues Brand-Profil.

import { useId, useMemo, useState } from "react";
import { useTranslations } from "next-intl";

import { adoptCatalogItem, CatalogItem, typesByCategory } from "@/components/documents/catalog";
import { StudioIcon } from "@/components/documents/designer/studio-icons";
import { templateDisplayName } from "@/components/documents/studio-labels";
import { FilterTabs } from "@/components/ui/filter-tabs";
import { Modal } from "@/components/ui/modal";
import { Select } from "@/components/ui/select";
import { useToast } from "@/contexts/toast-context";
import { rovingKeyDown } from "@/lib/a11y/roving";
import { apiErrorMessage, Brand, DocumentTemplateDetail, DocumentTemplateInfo, DocumentTypeInfo, studioApi } from "@/lib/documents/api";

// Was gewählt ist: eine Karte der Galerie, «Leere Vorlage» oder eine eigene Vorlage als Kopie
type Choice = { kind: "catalog"; key: string } | { kind: "blank" } | { kind: "copy"; id: string };
// Auswahlwert «Erscheinungsbild des Designs (neu)»: das CD des Designs wird mitgenommen
const DESIGN_BRAND = "design";
const BLANK = "blank";

type Props = {
  open: boolean;
  onClose: () => void;
  types: DocumentTypeInfo[];
  categories: string[];
  // Eigene Vorlagen (Ausgangspunkt «Kopie»)
  templates: DocumentTemplateInfo[];
  catalog: CatalogItem[];
  brands: Brand[];
  // Darf Erscheinungsbilder anlegen (Voraussetzung, um das CD eines Designs mitzunehmen)
  canBrand: boolean;
  initialType?: string | null;
  onCreated: (template: DocumentTemplateDetail) => void;
};

export function TemplateCreateModal({ open, onClose, types, categories, templates, catalog, brands, canBrand, initialType, onCreated }: Props) {
  const t = useTranslations("documentStudio");
  const toast = useToast();
  const copyLabelId = useId();
  const activeBrands = useMemo(() => brands.filter((brand) => !brand.archived), [brands]);
  const defaultBrand = activeBrands.find((brand) => brand.is_default) ?? activeBrands[0] ?? null;
  const typeOptions = useMemo(
    () => typesByCategory(types, categories).flatMap((group) => group.types.map((type) => ({ value: type.key, label: t(`docType.${type.key}`) }))),
    [types, categories, t]
  );
  const [documentType, setDocumentType] = useState(initialType ?? typeOptions[0]?.value ?? "protocol");
  const typeCatalog = useMemo(() => catalog.filter((item) => item.documentType === documentType), [catalog, documentType]);
  const typeCopies = useMemo(() => templates.filter((item) => item.document_type === documentType && item.status === "active"), [templates, documentType]);
  // Ohne eigene Wahl gilt die erste Karte: der Katalog kann nach dem Öffnen des Dialogs eintreffen
  // (null = noch nichts gewählt bzw. eingegeben)
  const [chosen, setChosen] = useState<Choice | null>(null);
  const [chosenName, setName] = useState<string | null>(null);
  const [chosenBrand, setBrandId] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const choice: Choice = chosen ?? (typeCatalog[0] ? { kind: "catalog", key: typeCatalog[0].key } : { kind: "blank" });
  const item = choice.kind === "catalog" ? typeCatalog.find((entry) => entry.key === choice.key) ?? null : null;
  const copySource = choice.kind === "copy" ? typeCopies.find((entry) => entry.id === choice.id) ?? null : null;
  // Vorgewählt ist immer das Standard-Erscheinungsbild der Organisation (1.13, wie die Vorschau
  // der Karten); das Beispiel-CD eines Designs gibt es nur auf ausdrücklichen Wunsch
  const designBrandAvailable = canBrand && item?.kind === "design";
  const brandId = chosenBrand && (chosenBrand !== DESIGN_BRAND || designBrandAvailable) ? chosenBrand : defaultBrand?.id ?? null;
  const withDesignBrand = designBrandAvailable && brandId === DESIGN_BRAND;
  const brandName = activeBrands.find((brand) => brand.id === brandId)?.name ?? null;
  const typeLabel = t(`docType.${documentType}`);
  // Vorgeschlagener Name, solange keiner eingegeben wurde
  const suggested = item ? item.name : copySource ? t("library.copyName", { name: templateDisplayName(t, copySource) }) : typeLabel;
  const name = chosenName ?? suggested;
  const selectedCard = choice.kind === "catalog" ? choice.key : choice.kind === "blank" ? BLANK : null;
  // Tab-Halt der Galerie: die gewählte Karte, sonst die erste
  const cardKeys = [BLANK, ...typeCatalog.map((entry) => entry.key)];
  const focusCard = selectedCard && cardKeys.includes(selectedCard) ? selectedCard : cardKeys[0];

  const ready = !!name.trim() && !busy && (choice.kind === "blank" || !!item || !!copySource);
  const choiceLabel = item ? item.shortName : copySource ? t("create.copyOf", { name: templateDisplayName(t, copySource) }) : t("create.blank");
  const summary = withDesignBrand
    ? t("create.summaryDesignBrand", { choice: choiceLabel, type: typeLabel })
    : brandName
      ? t("create.summary", { choice: choiceLabel, type: typeLabel, brand: brandName })
      : t("create.summaryNoBrand", { choice: choiceLabel, type: typeLabel });
  const submitLabel = item ? t("create.submitWith", { name: item.shortName }) : copySource ? t("create.submitCopy") : t("create.submitBlank");

  function chooseType(key: string) {
    setDocumentType(key);
    setChosen(null);
    setName(null);
  }

  function chooseCard(key: string) {
    setChosen(key === BLANK ? { kind: "blank" } : { kind: "catalog", key });
    setName(null);
  }

  async function create() {
    setBusy(true);
    try {
      let created: DocumentTemplateDetail;
      if (item) {
        created = await adoptCatalogItem(item, name.trim(), withDesignBrand, item.kind === "design" && !withDesignBrand ? brandId : null);
        if (item.kind === "design") {
          onCreated(created);
          return;
        }
      } else created = await studioApi.createTemplate({ name: name.trim(), document_type: documentType, from_template_id: copySource?.id ?? null });
      // Ohne Auswahl folgt die Vorlage dem Standard-Erscheinungsbild der Organisation
      if (!withDesignBrand && brandId && defaultBrand && brandId !== defaultBrand.id) await studioApi.updateTemplate(created.id, { brand_id: brandId });
      onCreated(created);
    } catch (error) {
      toast(apiErrorMessage(error, t("common.actionFailed")), "error");
      setBusy(false);
    }
  }

  return (
    <Modal
      className="studio-modal studio-gallery-modal"
      size="wide"
      open={open}
      onClose={onClose}
      title={t("create.title")}
      description={t("create.description")}
      footer={
        <>
          <span className="field-help studio-gallery-summary">{summary}</span>
          <div className="modal-footer-actions">
            <button type="button" className="button-ghost" onClick={onClose}>
              {t("common.cancel")}
            </button>
            <button type="button" className="button-primary" disabled={!ready} onClick={() => void create()}>
              {submitLabel}
            </button>
          </div>
        </>
      }
    >
      <div className="studio-gallery">
        <FilterTabs variant="chips" ariaLabel={t("create.documentType")} options={typeOptions} value={documentType} onChange={chooseType} />
        <p className="muted">{t(`docTypeHelp.${documentType}`)}</p>
        <div
          className="studio-gallery-grid"
          role="radiogroup"
          aria-label={t("create.design")}
          onKeyDown={(event) =>
            rovingKeyDown(event, {
              itemSelector: '[role="radio"]',
              orientation: "both",
              onMove: (element) => {
                if (element.dataset.key) chooseCard(element.dataset.key);
              },
            })
          }
        >
          <button
            type="button"
            role="radio"
            data-key={BLANK}
            aria-checked={selectedCard === BLANK}
            tabIndex={focusCard === BLANK ? 0 : -1}
            className={selectedCard === BLANK ? "studio-gallery-card studio-gallery-card-active" : "studio-gallery-card"}
            onClick={() => chooseCard(BLANK)}
          >
            <span className="studio-gallery-thumb studio-gallery-thumb-blank">
              <StudioIcon name="plus" size={26} />
            </span>
            <span className="studio-gallery-name">{t("create.blank")}</span>
            <span className="studio-gallery-help">{t("create.blankHelp")}</span>
          </button>
          {typeCatalog.map((entry) => (
            <button
              key={entry.key}
              type="button"
              role="radio"
              data-key={entry.key}
              aria-checked={selectedCard === entry.key}
              aria-label={entry.name}
              tabIndex={focusCard === entry.key ? 0 : -1}
              title={entry.description}
              className={selectedCard === entry.key ? "studio-gallery-card studio-gallery-card-active" : "studio-gallery-card"}
              onClick={() => chooseCard(entry.key)}
            >
              <span className="studio-gallery-thumb">
                {/* eslint-disable-next-line @next/next/no-img-element */}
                <img src={entry.thumbnail} alt="" loading="lazy" />
              </span>
              <span className="studio-gallery-name">{entry.shortName}</span>
              <span className="studio-gallery-help">{entry.description}</span>
            </button>
          ))}
        </div>

        <details className="studio-gallery-more">
          <summary>{t("create.more")}</summary>
          <div className="studio-gallery-more-body">
            <div className="field-stack">
              <span className="field-label" id={copyLabelId}>
                {t("create.copyLabel")}
              </span>
              {typeCopies.length === 0 ? (
                <span className="field-help">{t("create.copyNone")}</span>
              ) : (
                <div className="studio-copy-list" role="radiogroup" aria-labelledby={copyLabelId}>
                  {typeCopies.map((entry) => (
                    <button
                      key={entry.id}
                      type="button"
                      role="radio"
                      aria-checked={copySource?.id === entry.id}
                      className={copySource?.id === entry.id ? "studio-copy studio-copy-active" : "studio-copy"}
                      onClick={() => {
                        setChosen({ kind: "copy", id: entry.id });
                        setName(null);
                      }}
                    >
                      <span className="studio-copy-name">{templateDisplayName(t, entry)}</span>
                    </button>
                  ))}
                </div>
              )}
            </div>
            <div className="studio-create-fields">
              <label className="field-stack">
                <span className="field-label">{t("library.name")}</span>
                <input value={name} maxLength={item ? 120 : 160} onChange={(event) => setName(event.target.value)} />
              </label>
              <label className="field-stack">
                <span className="field-label">{t("create.brand")}</span>
                <Select value={brandId ?? ""} onChange={(event) => setBrandId(event.target.value || null)}>
                  {activeBrands.map((brand) => (
                    <option key={brand.id} value={brand.id}>
                      {brand.is_default ? t("create.brandOrganisation", { name: brand.name }) : brand.name}
                    </option>
                  ))}
                  {designBrandAvailable ? <option value={DESIGN_BRAND}>{t("create.brandDesign")}</option> : null}
                </Select>
              </label>
              <span className="field-help studio-create-fields-help">{t(withDesignBrand ? "create.brandDesignHelp" : "create.brandHelp")}</span>
            </div>
          </div>
        </details>
      </div>
    </Modal>
  );
}
