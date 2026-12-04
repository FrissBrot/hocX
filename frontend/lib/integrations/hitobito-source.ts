// Name der verbundenen Mitgliederdatenbank für sichtbare Texte (Nutzer-Entscheid 03.12.2026):
// Texte sagen nie «hitobito», sondern MiData, jubla.db, cevi.db bzw. bei weiteren Instanzen den
// Namen der Verbindung (Backend: instances.display_name). Übersetzungen unter
// common.hitobitoManaged.instances.<key>; «other» ist nur der neutrale Rückfall ohne Namen.

import { useTranslations } from "next-intl";
import { useCallback } from "react";

/** Instanzen mit festem Namen (Backend instances.INSTANCE_NAMES). */
export const HITOBITO_NAMED_INSTANCES = new Set(["midata", "jubla", "cevi"]);

type TFunc = (key: string) => string;

/** Reine Hilfsfunktion: `t` aus useTranslations("common.hitobitoManaged"). */
export function hitobitoSourceName(t: TFunc, instance: string | null | undefined, name?: string | null): string {
  if (instance && HITOBITO_NAMED_INSTANCES.has(instance)) return t(`instances.${instance}`);
  return name?.trim() || t("instances.other");
}

/** Hook: (Instanzschlüssel, Name der Verbindung bzw. Anzeigename vom Backend) → Name für Texte. */
export function useHitobitoSourceName(): (instance: string | null | undefined, name?: string | null) => string {
  const t = useTranslations("common.hitobitoManaged");
  return useCallback((instance, name) => hitobitoSourceName(t, instance, name), [t]);
}

/** Name einer hitobito-Verbindung (Einstellungen › Externe Quellen). */
export function useConnectionSourceName(): (connection: { display_name?: string | null; instance_host?: string | null; people?: { instance?: string | null } | null } | null | undefined) => string {
  const source = useHitobitoSourceName();
  return useCallback(
    (connection) => source(connection?.people?.instance, connection?.display_name || connection?.instance_host),
    [source],
  );
}

/** Name der Datenbank eines Termins aus einem Anlass (EventIntegrationSource.source_name vom Backend;
 * ältere Antworten ohne source_name: Name der Verbindung, sonst neutral). */
export function useEventSourceName(): (source: { source_name?: string | null; connection_name?: string | null } | null | undefined) => string {
  const name = useHitobitoSourceName();
  return useCallback((source) => name(null, source?.source_name || source?.connection_name), [name]);
}

/** Parameter für «… {source} ({name}) …» (events.hitobito.managedNotice/unlinkedNotice): den Namen der
 * Verbindung nur in Klammern nennen, wenn er etwas anderes sagt als {source}. Bei weiteren Instanzen
 * (Typ other) ist {source} schon der Verbindungsname (Backend instances.display_name), ohne Namen
 * ist beides der Rückfall - sonst erschiene «Verwaltet über X (X)». */
export function sourceNoticeParams(source: string, connectionName?: string | null): { source: string; name: string; withName: "yes" | "no" } {
  const name = connectionName?.trim() ?? "";
  const distinct = name !== "" && name.toLocaleLowerCase() !== source.trim().toLocaleLowerCase();
  return { source, name: distinct ? name : "", withName: distinct ? "yes" : "no" };
}
