"use client";

// Zwischenspeicher im Arbeitsspeicher des Tabs, die Daten eines Kontos bzw. seines Mandanten halten
// (Pendenzen, Dokumentquellen, Statistik, Feldnamen der Termine, ähnliche Fotos …).
//
// Abmelden und abgelaufene Sitzungen führen auf der Hauptdomain ohne Neuladen zur Anmeldung
// (router.replace): modulweite Variablen überleben das. Meldet sich danach im selben Tab ein anderes
// Konto an (geteiltes Gerät, zweites Konto in einer anderen Organisation), bekäme es sonst die
// zwischengespeicherten Daten des vorherigen Kontos gezeigt - ohne dass der Server sie ihm je
// ausgeliefert hätte (Nachtlauf 2026-12-03, gleiche Regel wie PRIV-019 für die Offline-Ablage).
//
// Regel: Jeder modulweite Speicher mit Konto- oder Mandantendaten meldet sich hier mit einer
// Funktion an, die ihn leert. Geleert wird beim Abmelden, sobald die Anmeldeseite erscheint und
// wenn die Sitzung zu einem anderen Konto gehört als zuvor.

const resetters = new Set<() => void>();
let owner: string | null = null;

/** Meldet einen modulweiten Speicher an. `reset` leert ihn vollständig und darf nicht werfen. */
export function registerSessionCache(reset: () => void): void {
  resetters.add(reset);
}

/** Leert alle angemeldeten Speicher (Abmelden, Anmeldeseite, Kontowechsel). */
export function clearSessionCaches(): void {
  owner = null;
  for (const reset of resetters) {
    try {
      reset();
    } catch {
      // Ein Speicher, der sich nicht leeren lässt, darf die übrigen nicht aufhalten.
    }
  }
}

/** Gehört die Sitzung einem anderen Konto als die bisherigen Speicherinhalte, werden sie verworfen. */
export function bindSessionCachesToUser(userId: string | null | undefined): void {
  if (!userId) return;
  if (owner !== null && owner !== userId) clearSessionCaches();
  owner = userId;
}
