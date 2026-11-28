/**
 * «Zuletzt geändert von X um HH:MM» je Block (Collaboration 1.7, Änderungsverlauf ohne Inhalte;
 * GET /api/protocols/{id}/block-changes).
 *
 * Eigener kleiner Store statt React-Zustand des Editors: die Angabe ändert sich bei jeder
 * Speicherung, und nur die Zeile des betroffenen Blocks soll neu rendern (wie die Sperren, K1).
 */
export type BlockChange = { changedBy: string | null; changedAt: string };

export type BlockChangesStore = {
  get: (blockId: string) => BlockChange | undefined;
  subscribe: (listener: () => void) => () => void;
  /** Ganze Liste vom Server (ersetzt den Stand; ältere Angaben überschreiben keine neueren). */
  replace: (rows: Array<{ block_id: string; changed_by?: string | null; changed_at: string }>) => void;
  /** Eben gesehene Änderung (Live-Ereignis), bis die nächste Abfrage sie bestätigt. */
  note: (blockId: string, changedBy: string | null, changedAt: string) => void;
};

export function createBlockChangesStore(): BlockChangesStore {
  let changes: Record<string, BlockChange> = {};
  const listeners = new Set<() => void>();
  const emit = () => listeners.forEach((listener) => listener());
  const newer = (candidate: BlockChange, existing: BlockChange | undefined) =>
    !existing || Date.parse(candidate.changedAt) >= Date.parse(existing.changedAt);

  return {
    get: (blockId) => changes[blockId],
    subscribe(listener) {
      listeners.add(listener);
      return () => {
        listeners.delete(listener);
      };
    },
    replace(rows) {
      const next: Record<string, BlockChange> = {};
      let changed = Object.keys(changes).length !== rows.length;
      for (const row of rows) {
        const candidate: BlockChange = { changedBy: row.changed_by ?? null, changedAt: row.changed_at };
        const existing = changes[row.block_id];
        // Identität behalten, wenn sich nichts geändert hat (useSyncExternalStore vergleicht sie)
        if (existing && existing.changedAt === candidate.changedAt && existing.changedBy === candidate.changedBy) {
          next[row.block_id] = existing;
        } else if (newer(candidate, existing)) {
          next[row.block_id] = candidate;
          changed = true;
        } else {
          next[row.block_id] = existing!;
        }
      }
      if (!changed) return;
      changes = next;
      emit();
    },
    note(blockId, changedBy, changedAt) {
      const candidate: BlockChange = { changedBy, changedAt };
      if (!newer(candidate, changes[blockId])) return;
      changes = { ...changes, [blockId]: candidate };
      emit();
    },
  };
}
