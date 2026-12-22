"use client";

import { useTranslations } from "next-intl";

import { ClassificationDialog } from "@/components/classification/classification-dialog";
import { browserApiFetch } from "@/lib/api/client";
import type { StructuredListDefinition } from "@/types/api";

/**
 * Stufe einer Liste ändern (1.18, P5): «intern» oder «vertraulich». Vertrauliche Listen sehen nur Rollen
 * bis «vertraulich» mit zweitem Faktor; KI-Assistent, Connector und Abgabebox erreichen sie nie. Senken
 * verlangt settings.manage, Begründung und Bestätigung mit dem zweiten Faktor (Step-up im API-Client).
 * Fehler mit Code (z. B. «list_classification_bound») zeigt der Baustein über `files.classification.apiErrors`
 * bzw. die Meldung des Servers.
 */
export function ListClassificationDialog({
  definition,
  onClose,
  onDone,
}: {
  definition: StructuredListDefinition;
  onClose: () => void;
  onDone: (saved: StructuredListDefinition) => void;
}) {
  const t = useTranslations("lists.classification");

  async function submit(level: number, reason: string | null) {
    const saved = await browserApiFetch<StructuredListDefinition>(`/api/lists/${encodeURIComponent(definition.id)}/classification`, {
      method: "PUT",
      body: JSON.stringify({ classification: level, reason }),
      stepUpDescription: t("stepUpDescription"),
    });
    if (saved) onDone(saved);
  }

  return (
    <ClassificationDialog
      open
      onClose={onClose}
      objectName={definition.name}
      canLower={definition.can_lower !== false}
      lowerLockedReason={t("lowerLocked")}
      description={t("dialogDescription")}
      current={definition.classification ?? 1}
      levelHelp={(levelKey) => (levelKey === "confidential" ? t("levelHelpConfidential") : t("levelHelpInternal"))}
      rulesHelp={t("rulesHelp")}
      onSubmit={submit}
    />
  );
}
