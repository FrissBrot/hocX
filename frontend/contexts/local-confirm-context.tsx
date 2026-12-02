"use client";

import { createContext, useContext } from "react";

import { useConfirm, type ConfirmOptions } from "@/contexts/confirm-context";

/**
 * Rückfrage mit örtlich anderer Darstellung (1.11: «Mein Profil» auf dem Smartphone zeigt sie als
 * Blatt von unten, components/profile/profile-sheet-confirm.tsx). Ausserhalb eines solchen Bereichs
 * gilt die gemeinsame Rückfrage `useConfirm` unverändert - Bausteine, die in beiden Ansichten
 * vorkommen (Geräte, Sitzungen, Faktoren), rufen deshalb `useLocalConfirm` auf.
 */
export type LocalConfirmFn = (options: ConfirmOptions) => Promise<boolean>;

export const LocalConfirmContext = createContext<LocalConfirmFn | null>(null);

export function useLocalConfirm(): LocalConfirmFn {
  const local = useContext(LocalConfirmContext);
  const shared = useConfirm();
  return local ?? shared;
}
