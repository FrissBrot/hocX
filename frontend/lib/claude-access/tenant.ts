// Reine Hilfen der Vereinsansicht «Claude-Zugriff» (ohne React), von Seite und Tabellen geteilt.

import type { ClaudeTenantConnection, ClaudeTenantUser, ClaudeUserMode } from "@/lib/claude-access/types";

export type Effective = "can_connect" | "blocked" | "not_allowed";

/**
 * Zustand für Anzeige und Filter: Sperre schlägt immer (Plan Abschnitt 3). Mit `mode` wird der
 * Zustand für einen (noch ungespeicherten) Modus berechnet wie im Backend
 * (settings_service.user_effectively_allowed), sonst gilt `effective` vom Backend.
 */
export function effectiveUserState(user: Pick<ClaudeTenantUser, "state" | "effective">, mode?: ClaudeUserMode): Effective {
  if (user.state === "blocked") return "blocked";
  if (mode === undefined) return user.effective ? "can_connect" : "not_allowed";
  return user.state === "allowed" || mode === "all_allowed" ? "can_connect" : "not_allowed";
}

/** Offene Verbindung (Claude kann darüber lesen oder sie wartet auf die Anmeldung). */
export function isOpenConnection(connection: Pick<ClaudeTenantConnection, "status">): boolean {
  return connection.status === "active" || connection.status === "pending";
}
