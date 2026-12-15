"use client";

import { useEffect, useState } from "react";
import { useTranslations } from "next-intl";

import { ClassificationBadge } from "@/components/ui/classification-badge";
import { browserApiFetch } from "@/lib/api/client";
import type { ProtocolClassification as ClassificationInfo } from "@/types/api";

type DialogComponent = typeof import("@/components/classification/protocol-classification-dialog").ProtocolClassificationDialog;

type Props = {
  protocolId: string;
  /** Wirksame Stufe aus dem Protokoll (Maximum aus gewählter Stufe und Mindeststufe) */
  initialLevel: number;
  /** Bearbeitende (meetings.edit) im offenen Protokoll; sonst nur Anzeige */
  editable: boolean;
  /** Ein Block «Personen anzeigen» zeigt Kontaktspalten (1.17): sofort mindestens «vertraulich» */
  contacts?: boolean;
};

const CONFIDENTIAL = 2;

/**
 * Klassifizierung eines Protokolls im Kopf des Editors (1.15, K3): Badge mit der wirksamen Stufe.
 * Ein Klick öffnet die Details (Mindeststufe aus dem Inhalt, Gründe, Ausnahme) und - für
 * Bearbeitende - die Wahl der Stufe. Der Dialog (1.17: Optionskarten, «Stufe senken» als eigener
 * Schritt) lädt erst beim ersten Öffnen (protocol-classification-dialog.tsx, Budget der Protokollseite).
 */
export function ProtocolClassification({ protocolId, initialLevel, editable, contacts = false }: Props) {
  const t = useTranslations("protocols.classification");
  const tLevel = useTranslations("common.classification");
  const [level, setLevel] = useState(initialLevel);
  const [open, setOpen] = useState(false);
  const [Dialog, setDialog] = useState<DialogComponent | null>(null);

  useEffect(() => {
    if (open && !Dialog) void import("@/components/classification/protocol-classification-dialog").then((loaded) => setDialog(() => loaded.ProtocolClassificationDialog));
  }, [open, Dialog]);

  // Stufe wurde anderswo erhöht (Abschluss-Check «Protokoll vertraulich machen»)
  useEffect(() => {
    const onLevel = (event: Event) => {
      const detail = (event as CustomEvent<{ protocolId?: string; level?: number }>).detail;
      if (detail?.protocolId === protocolId && typeof detail.level === "number") setLevel(detail.level);
    };
    window.addEventListener("hocx:protocol-classification", onLevel);
    return () => window.removeEventListener("hocx:protocol-classification", onLevel);
  }, [protocolId]);

  // Neuer Stand vom Server (z. B. nach dem Abschliessen: Mindeststufe aus dem Inhalt)
  useEffect(() => {
    setLevel(initialLevel);
  }, [initialLevel]);

  // Kontaktspalten hinzugefügt oder entfernt: der Server führt die Mindeststufe beim Speichern nach,
  // die wirksame Stufe neu laden (fällt ohne Kontaktdaten zurück, sofern nichts anderes sie hält)
  const [contactsSeen, setContactsSeen] = useState(contacts);
  // «eben geändert: Kontaktspalten»: Rückmeldung im Moment des Häkchens (1.18), bis die Seite neu lädt
  const [justChanged, setJustChanged] = useState(false);
  useEffect(() => {
    if (contacts === contactsSeen) return;
    setContactsSeen(contacts);
    setJustChanged(contacts);
    let cancelled = false;
    browserApiFetch<ClassificationInfo>(`/api/protocols/${protocolId}/classification`)
      .then((loaded) => { if (!cancelled) setLevel(loaded.level); })
      .catch(() => undefined);
    return () => { cancelled = true; };
  }, [contacts, contactsSeen, protocolId]);
  const shown = contacts ? Math.max(level, CONFIDENTIAL) : level;

  return (
    <>
      <button
        type="button"
        className="classification-trigger"
        onClick={() => setOpen(true)}
        aria-label={t("open", { level: tLevel(levelKey(shown)) })}
      >
        <ClassificationBadge level={shown} />
        {contacts ? <span className="classification-reason">{justChanged ? t("contactsJustChanged") : t("contactsReason")}</span> : null}
      </button>
      {open && Dialog ? <Dialog protocolId={protocolId} editable={editable} onClose={() => setOpen(false)} onLevel={setLevel} /> : null}
    </>
  );
}

function levelKey(level: number): "public" | "internal" | "confidential" | "strictly_confidential" {
  if (level <= 0) return "public";
  if (level === 1) return "internal";
  if (level === 2) return "confidential";
  return "strictly_confidential";
}
