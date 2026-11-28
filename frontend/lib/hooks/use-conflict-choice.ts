"use client";

import { useCallback } from "react";
import { useTranslations } from "next-intl";

import { useConfirm } from "@/contexts/confirm-context";
import { displayConflictValue, type ConflictChoice, type VersionConflict } from "@/lib/collab/field-conflict";

export type ConflictSubject = "todo" | "agendaItem" | "event" | "title" | "cell";

const SUBJECT_KEY: Record<ConflictSubject, string> = {
  todo: "conflictWhatTodo",
  agendaItem: "conflictWhatAgendaItem",
  event: "conflictWhatEvent",
  title: "conflictWhatTitle",
  cell: "conflictWhatCell",
};

export type ConflictQuestion = {
  subject: ConflictSubject;
  conflict: VersionConflict;
  /** Eigene Werte der strittigen Felder (wie gesendet) */
  mine: Record<string, unknown>;
  /** Lesbare Fassungen, wenn die Feldwerte selbst nichts sagen (Zellen, Personen) */
  display?: { theirs: string; mine: string };
};

/**
 * Rückfrage bei einem feldgenauen Konflikt (Collaboration 1.7, Produktentscheid 1): beide Fassungen
 * zeigen, «Fassung von X behalten» oder «Meine übernehmen». Standard-Rückfrage (ConfirmProvider):
 * Fokusfalle, Enter/Escape, Fokus zurück. Escape und Abbrechen behalten die fremde Fassung - es
 * wird nie ohne ausdrückliche Wahl überschrieben.
 */
export function useConflictChoice() {
  const confirm = useConfirm();
  const t = useTranslations("protocols.collaboration");
  return useCallback(
    async ({ subject, conflict, mine, display }: ConflictQuestion): Promise<ConflictChoice> => {
      const name = conflict.changedBy;
      const what = t(SUBJECT_KEY[subject]);
      const versions: string[] = [];
      const pair = (theirs: string, own: string) =>
        name
          ? t("conflictVersions", { name, theirs: theirs || t("conflictEmpty"), mine: own || t("conflictEmpty") })
          : t("conflictVersionsUnknown", { theirs: theirs || t("conflictEmpty"), mine: own || t("conflictEmpty") });
      if (display) {
        versions.push(pair(display.theirs, display.mine));
      } else {
        for (const field of conflict.fields) {
          const theirs = displayConflictValue(conflict.current[field]);
          const own = displayConflictValue(mine[field]);
          if (theirs !== null && own !== null) versions.push(pair(theirs, own));
        }
      }
      const question = name ? t("conflictMessage", { name, what }) : t("conflictMessageUnknown", { what });
      const takeMine = await confirm({
        title: t("conflictTitle"),
        message: [question, ...versions].join("\n\n"),
        confirmLabel: t("conflictTakeMine"),
        cancelLabel: name ? t("conflictKeepTheirs", { name }) : t("conflictKeepTheirsUnknown"),
      });
      return takeMine ? "mine" : "theirs";
    },
    [confirm, t],
  );
}
