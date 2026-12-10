"use client";

// «Als Komponente speichern» (Design 45feb388e3e2, Zustand 16, Studio P2): Name und Beschreibung
// statt Direktspeichern mit dem Knotennamen. Zahl betroffener Vorlagen (Entscheid 4.12., Studio P3):
// eine neue Komponente ist noch in keiner Vorlage verwendet; das Ändern einer bestehenden zeigt die
// Zahl in der Komponentenbibliothek (components-library.tsx, Backend zählt inkl. Entwürfe).
// Wird erst beim Öffnen geladen (properties-panel.tsx).

import { useId, useState } from "react";
import { useTranslations } from "next-intl";

import { Modal, ModalSaveForm } from "@/components/ui/modal";
import { useToast } from "@/contexts/toast-context";
import { apiErrorMessage, ReusableComponent, studioApi } from "@/lib/documents/api";
import type { TemplateNode } from "@/lib/documents/layout";

const NAME_MAX = 120;
const DESCRIPTION_MAX = 500;

export function ComponentSaveDialog({ node, defaultName, onClose, onSaved }: { node: TemplateNode; defaultName: string; onClose: () => void; onSaved: (component: ReusableComponent) => void }) {
  const t = useTranslations("documentStudio");
  const toast = useToast();
  const nameId = useId();
  const descriptionId = useId();
  const [name, setName] = useState(defaultName.slice(0, NAME_MAX));
  const [description, setDescription] = useState("");
  const [busy, setBusy] = useState(false);

  return (
    <Modal className="studio-modal" open onClose={onClose} title={t("dialogs.component.title")} description={t("dialogs.component.help")}>
      <ModalSaveForm
        className="u-grid u-gap-4"
        onSubmit={async (event) => {
          event.preventDefault();
          if (!name.trim()) return;
          setBusy(true);
          try {
            const created = await studioApi.createComponent({ name: name.trim(), description: description.trim() || null, node });
            onSaved(created);
            toast(t("components.saved"), "success");
            onClose();
          } catch (error) {
            toast(apiErrorMessage(error, t("common.actionFailed")), "error");
          } finally {
            setBusy(false);
          }
        }}
      >
        <label className="field-stack" htmlFor={nameId}>
          <span className="field-label">{t("dialogs.component.name")}</span>
          <input id={nameId} value={name} maxLength={NAME_MAX} required onChange={(event) => setName(event.target.value)} />
        </label>
        <label className="field-stack" htmlFor={descriptionId}>
          <span className="field-label">{t("dialogs.component.description")}</span>
          <textarea id={descriptionId} value={description} maxLength={DESCRIPTION_MAX} rows={3} onChange={(event) => setDescription(event.target.value)} />
        </label>
        <p className="field-help u-m0">{t("componentUsage.affects", { count: 0 })}</p>
        <div className="modal-actions">
          <button type="button" className="button-ghost" onClick={onClose}>
            {t("common.cancel")}
          </button>
          <button type="submit" className="button-primary" disabled={busy || !name.trim()}>
            {t("common.save")}
          </button>
        </div>
      </ModalSaveForm>
    </Modal>
  );
}
