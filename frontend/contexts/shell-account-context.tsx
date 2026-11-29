"use client";

import { createContext, useContext } from "react";

export type ThemePreference = "light" | "dark" | "auto";

/** Konto-Aktionen der App-Shell für Seiten im Inhalt (Profilseite): Darstellung des Geräts und
 * Abmelden. Die Shell hält den Zustand, die Seite zeigt nur Bedienelemente dafür. */
export type ShellAccount = {
  themePreference: ThemePreference;
  /** false bis die gespeicherte Wahl aus dem Browser gelesen ist (vorher nichts als gewählt zeigen) */
  themeReady: boolean;
  selectTheme: (theme: ThemePreference) => void;
  logout: () => void | Promise<void>;
};

const ShellAccountContext = createContext<ShellAccount | null>(null);

export const ShellAccountProvider = ShellAccountContext.Provider;

/** Konto-Aktionen der umgebenden App-Shell; ausserhalb der Shell (Tests) null. */
export function useShellAccount(): ShellAccount | null {
  return useContext(ShellAccountContext);
}
