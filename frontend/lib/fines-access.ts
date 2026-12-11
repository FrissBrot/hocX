// Bussen ein-/ausschaltbar (1.15): die reinen Abfragen ohne React, damit Server Components und
// Hilfsmodule, die auch serverseitig laufen (app-shell-nav.ts, Seiten unter app/), sie aufrufen
// dürfen. Eine Funktion aus einem "use client"-Modul ist auf dem Server nur eine Client-Referenz
// und wirft beim Aufruf. Hooks für Client-Komponenten: lib/fines.tsx.

import { featureAccess } from "@/lib/permissions";
import type { SessionInfo } from "@/types/api";

export type FeatureSession = Pick<SessionInfo, "current_tenant"> | null | undefined;

/** Bussen-System wirksam (gebucht, auch nur lesend, und von der Organisation eingeschaltet). */
export function finesEnabled(session: FeatureSession): boolean {
  return featureAccess(session, "fines") !== "none";
}

/** Pendenzen-Bussen wirksam (Zusatzmodul todo_fines; braucht das Bussen-System). */
export function todoFinesEnabled(session: FeatureSession): boolean {
  return finesEnabled(session) && featureAccess(session, "todo_fines") !== "none";
}

/** Feature gehört zum Bussen-System (Rechte wie fines.manage sind daran gebunden). Ohne Bussen-System
 * blendet die Oberfläche solche Rechte aus; gesetzt bleiben sie trotzdem (Rollen speichern sie mit). */
export function isFinesFeature(feature: string | null | undefined): boolean {
  return feature === "fines" || feature === "todo_fines";
}

type TextLookup = { (key: string): string; has?: (key: string) => boolean };

/** Textvariante ohne Bussen (1.15): ist das Bussen-System aus und gibt es `<key>NoFines` (z. B.
 * `permissions.finances.manage.descriptionNoFines`, `roleDescriptions.kassierNoFines`), wird diese
 * gezeigt, sonst der normale Text. So erwähnen Rollen- und Rechtetexte keine Bussen, wenn es keine gibt. */
export function finesAwareText(t: TextLookup, key: string, finesVisible: boolean): string {
  const variant = `${key}NoFines`;
  if (!finesVisible && t.has?.(variant)) return t(variant);
  return t(key);
}
