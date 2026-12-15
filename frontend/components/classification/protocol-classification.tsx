"use client";

import { useEffect, useState } from "react";
import { useTranslations } from "next-intl";

import { ClassificationBadge } from "@/components/ui/classification-badge";

type DialogComponent = typeof import("@/components/classification/protocol-classification-dialog").ProtocolClassificationDialog;

type Props = {
  protocolId: string;
  /** Wirksame Stufe aus dem Protokoll (Maximum aus gewählter Stufe und Mindeststufe) */
  initialLevel: number;
  /** Bearbeitende (meetings.edit) im offenen Protokoll; sonst nur Anzeige */
  editable: boolean;
};

/**
 * Klassifizierung eines Protokolls im Kopf des Editors (1.15, K3): Badge mit der wirksamen Stufe.
 * Ein Klick öffnet die Details (Mindeststufe aus dem Inhalt, Gründe, Ausnahme) und - für
 * Bearbeitende - die Wahl der Stufe. Der Dialog (1.17: Optionskarten, «Stufe senken» als eigener
 * Schritt) lädt erst beim ersten Öffnen (protocol-classification-dialog.tsx, Budget der Protokollseite).
 */
export function ProtocolClassification({ protocolId, initialLevel, editable }: Props) {
  const t = useTranslations("protocols.classification");
  const tLevel = useTranslations("common.classification");
  const [level, setLevel] = useState(initialLevel);
  const [open, setOpen] = useState(false);
  const [Dialog, setDialog] = useState<DialogComponent | null>(null);

  useEffect(() => {
    if (open && !Dialog) void import("@/components/classification/protocol-classification-dialog").then((loaded) => setDialog(() => loaded.ProtocolClassificationDialog));
  }, [open, Dialog]);

  // Neuer Stand vom Server (z. B. nach dem Abschliessen: Mindeststufe aus dem Inhalt)
  useEffect(() => {
    setLevel(initialLevel);
  }, [initialLevel]);

  return (
    <>
      <button
        type="button"
        className="classification-trigger"
        onClick={() => setOpen(true)}
        aria-label={t("open", { level: tLevel(levelKey(level)) })}
      >
        <ClassificationBadge level={level} />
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
