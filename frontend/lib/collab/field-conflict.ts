/**
 * Feldgenaue Konflikte (Collaboration 1.7, Produktentscheid 1): Pendenzen, Anliegen, Termine,
 * Traktandentitel und Matrixzellen senden zu jedem geänderten Feld den Wert, von dem der Editor
 * ausging (`expected`). Hat jemand dasselbe Feld inzwischen geändert, antwortet der Server mit
 * 409 `version_conflict` und seinem Stand; verschiedene Felder führt er still zusammen.
 *
 * Der Dialog dazu («Fassung von X behalten» / «Meine übernehmen») steht in
 * lib/hooks/use-conflict-choice.ts; hier die Logik ohne React.
 */
import { ApiError } from "@/lib/api/client";

export type VersionConflict = {
  /** Felder, die inzwischen anders lauten */
  fields: string[];
  /** Serverstand (Darstellung wie die Leseantwort) */
  current: Record<string, unknown>;
  changedBy: string | null;
};

export type ConflictChoice = "theirs" | "mine";

export function versionConflictOf(error: unknown): VersionConflict | null {
  if (!(error instanceof ApiError) || error.status !== 409) return null;
  const detail = error.detail as { code?: string; fields?: unknown; current?: unknown; changed_by?: unknown } | undefined;
  if (detail?.code !== "version_conflict" || !detail.current || typeof detail.current !== "object") return null;
  return {
    fields: Array.isArray(detail.fields) ? detail.fields.map(String) : [],
    current: detail.current as Record<string, unknown>,
    changedBy: typeof detail.changed_by === "string" && detail.changed_by ? detail.changed_by : null,
  };
}

/** Basiswerte der geänderten Felder: nur was der Patch ändert und der bekannte Stand enthält. */
export function expectedFor(base: Record<string, unknown> | null | undefined, patch: Record<string, unknown>): Record<string, unknown> {
  const expected: Record<string, unknown> = {};
  if (!base) return expected;
  for (const key of Object.keys(patch)) {
    if (key in base) expected[key] = base[key] ?? null;
  }
  return expected;
}

export type ConflictSaveResult<T> =
  /** Gespeichert (ohne Konflikt oder mit «Meine übernehmen») */
  | { outcome: "saved"; value: T }
  /** «Fassung von X behalten»: `value` ist die Antwort für die übrigen Felder (null: nichts übrig). */
  | { outcome: "kept_theirs"; value: T | null; current: Record<string, unknown> };

/**
 * Speichert `patch` mit `expected`. Bei einem Konflikt entscheidet `ask`:
 * - «mine»: noch einmal, diesmal auf dem Serverstand aufbauend
 * - «theirs»: die strittigen Felder weglassen, die übrigen trotzdem speichern
 * Andere Fehler werden weitergereicht.
 */
export async function saveWithConflictChoice<T>(options: {
  patch: Record<string, unknown>;
  expected: Record<string, unknown>;
  send: (patch: Record<string, unknown>, expected: Record<string, unknown>) => Promise<T>;
  ask: (conflict: VersionConflict, patch: Record<string, unknown>) => Promise<ConflictChoice>;
  maxRounds?: number;
}): Promise<ConflictSaveResult<T>> {
  let patch = options.patch;
  let expected = options.expected;
  let keptTheirs: Record<string, unknown> | null = null;
  const rounds = options.maxRounds ?? 3;
  for (let round = 0; ; round += 1) {
    try {
      const value = await options.send(patch, expected);
      return keptTheirs ? { outcome: "kept_theirs", value, current: keptTheirs } : { outcome: "saved", value };
    } catch (error) {
      const conflict = versionConflictOf(error);
      if (!conflict || round >= rounds) throw error;
      const choice = await options.ask(conflict, patch);
      if (choice === "mine") {
        expected = { ...expected, ...expectedFor(conflict.current, patch) };
        continue;
      }
      keptTheirs = conflict.current;
      const strittig = new Set(conflict.fields);
      patch = Object.fromEntries(Object.entries(patch).filter(([key]) => !strittig.has(key)));
      expected = Object.fromEntries(Object.entries(expected).filter(([key]) => !strittig.has(key)));
      if (Object.keys(patch).length === 0) return { outcome: "kept_theirs", value: null, current: conflict.current };
    }
  }
}

/** Kurzer, lesbarer Wert für den Dialog; null = nicht sinnvoll darstellbar (IDs, Listen, Objekte). */
export function displayConflictValue(value: unknown): string | null {
  if (value === null || value === undefined || value === "") return "";
  if (typeof value === "boolean" || typeof value === "number") return String(value);
  if (typeof value !== "string") return null;
  // UUIDs sagen niemandem etwas
  if (/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(value)) return null;
  const text = value.replace(/\s+/g, " ").trim();
  return text.length > 160 ? `${text.slice(0, 157)}…` : text;
}
