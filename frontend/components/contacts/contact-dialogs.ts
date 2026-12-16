"use client";

import { useCallback, useState } from "react";

// Dialoge der Kontaktdaten erst beim Öffnen nachladen (Bundle-Budget von Personenseite und Profil):
// import() statt next/dynamic (kein Neuaufteilen der Chunks durch Turbopack, AUFTRAG 1.17).
type EditDialog = typeof import("@/components/contacts/contact-edit-dialog").ContactEditDialog;
type HistoryDialog = typeof import("@/components/contacts/contact-history-dialog").ContactHistoryDialog;

export type ContactDialogKind = "edit" | "history";

export function useContactDialogs() {
  const [EditComponent, setEditComponent] = useState<EditDialog | null>(null);
  const [HistoryComponent, setHistoryComponent] = useState<HistoryDialog | null>(null);
  const [open, setOpen] = useState<ContactDialogKind | null>(null);

  // Knopf beim Nachladen nicht sperren: er behält so den Fokus, den der Dialog nach dem Schliessen zurückgibt
  const show = useCallback(async (kind: ContactDialogKind) => {
    if (kind === "edit" && !EditComponent) {
      const loaded = await import("@/components/contacts/contact-edit-dialog");
      setEditComponent(() => loaded.ContactEditDialog);
    }
    if (kind === "history" && !HistoryComponent) {
      const loaded = await import("@/components/contacts/contact-history-dialog");
      setHistoryComponent(() => loaded.ContactHistoryDialog);
    }
    setOpen(kind);
  }, [EditComponent, HistoryComponent]);

  const close = useCallback(() => setOpen(null), []);

  return {
    open,
    show,
    close,
    Edit: open === "edit" ? EditComponent : null,
    History: open === "history" ? HistoryComponent : null,
  };
}
