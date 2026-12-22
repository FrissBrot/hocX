"use client";

import { useTranslations } from "next-intl";

import { ClassificationDialog } from "@/components/classification/classification-dialog";
import { browserApiFetch } from "@/lib/api/client";
import type { EventSummary } from "@/types/api";

/**
 * Stufe eines Termins ändern (1.16, K6): «intern» oder «vertraulich». Vertrauliche Termine sehen nur
 * Rollen bis «vertraulich»; Kalender-Abo und CalDAV zeigen sie als neutralen Block, Mails nur mit
 * Link. Herabstufen verlangt Begründung und Bestätigung mit dem zweiten Faktor (Step-up im API-Client).
 */
export function EventClassificationDialog({
  open,
  event,
  onClose,
  onDone,
}: {
  open: boolean;
  event: EventSummary;
  onClose: () => void;
  onDone: (saved: EventSummary) => void;
}) {
  const t = useTranslations("events.classification");

  async function submit(level: number, reason: string | null) {
    const saved = await browserApiFetch<EventSummary>(`/api/events/${encodeURIComponent(event.id)}/classification`, {
      method: "PUT",
      body: JSON.stringify({ classification: level, reason }),
      stepUpDescription: t("stepUpDescription"),
    });
    if (saved) onDone(saved);
  }

  return (
    <ClassificationDialog
      open={open}
      onClose={onClose}
      objectName={event.title}
      description={t("description")}
      current={event.classification ?? 1}
      levelHelp={(levelKey) => (levelKey === "confidential" ? t("levelHelp.confidential") : t("levelHelp.internal"))}
      rulesHelp={t("rulesHelp")}
      onSubmit={submit}
    />
  );
}
