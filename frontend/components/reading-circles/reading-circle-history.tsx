"use client";

import { useEffect, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { DataTable } from "@/components/ui/data-table";
import { LoadState } from "@/components/ui/load-state";
import { Modal } from "@/components/ui/modal";
import { browserApiFetch } from "@/lib/api/client";
import { formatDateTime } from "@/lib/utils/format";
import type { CircleHistoryEntry, CircleRead } from "@/types/api";

/**
 * «Verlauf» eines Lesekreises (1.16, L3): Bindungen, Abgleiche aus der Liste (wer, + / −, Anlass),
 * Änderungen von Hand - aus dem Audit-Log (GET /api/reading-circles/{id}/history, nur mit
 * «Lesekreise verwalten»). Personen kommen als public_id; Namen über die Mitgliederauswahl.
 */

const KNOWN_ACTIONS = new Set([
  "circle.created", "circle.updated", "circle.members_replaced", "circle.deleted",
  "circle.source_bound", "circle.source_released", "circle.members_synced",
  // Matrix-Quelle (1.17, L4): zurückgehalten, Block fehlt im Protokoll
  "circle.sync_held", "circle.source_missing",
]);
const KNOWN_REASONS = new Set([
  "entry_created", "entry_updated", "entry_deleted", "list_imported", "bound", "manual", "nightly", "members_replaced", "import",
  "protocol_closed", "pending_applied", "self_enrollment", "mass_change", "name_collision", "no_actor", "unchecked_change",
]);

type T = ReturnType<typeof useTranslations>;

export function historyActionLabel(entry: CircleHistoryEntry, t: T): string {
  const action = KNOWN_ACTIONS.has(entry.action) ? entry.action.slice("circle.".length) : "other";
  const base = t(`history.actions.${action}`);
  const flags: string[] = [];
  if (entry.details.created === true) flags.push(t("history.flags.created"));
  if (entry.details.renamed === true) flags.push(t("history.flags.renamed"));
  if (entry.details.archived === true) flags.push(t("history.flags.archived"));
  if (entry.details.restored === true) flags.push(t("history.flags.restored"));
  if (entry.action === "circle.source_bound" && entry.details.changed === true) flags.push(t("history.flags.changed"));
  return flags.length ? `${base} (${flags.join(", ")})` : base;
}

export function historyChangeText(entry: CircleHistoryEntry, names: Map<string, string>, t: T): string {
  const name = (id: string) => names.get(id) ?? t("history.unknownPerson");
  const parts: string[] = [];
  if (entry.added.length) parts.push(t("history.added", { names: entry.added.map(name).join(", ") }));
  if (entry.removed.length) parts.push(t("history.removed", { names: entry.removed.map(name).join(", ") }));
  if (!parts.length && typeof entry.details.added_count === "number" && typeof entry.details.removed_count === "number"
      && (entry.details.added_count || entry.details.removed_count)) {
    parts.push(t("history.counts", { added: entry.details.added_count, removed: entry.details.removed_count }));
  }
  return parts.join(" · ") || "–";
}

export function ReadingCircleHistory({ circle, people, onClose }: {
  circle: CircleRead | null;
  /** Namen für public_ids (Mitgliederauswahl plus gespeicherte Mitglieder) */
  people: { id: string; display_name: string }[];
  onClose: () => void;
}) {
  const t = useTranslations("readingCircles");
  const locale = useLocale();
  const [entries, setEntries] = useState<CircleHistoryEntry[] | null>(null);
  const [failed, setFailed] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const circleId = circle?.id ?? null;

  useEffect(() => {
    if (!circleId) return;
    let active = true;
    setEntries(null);
    setFailed(false);
    browserApiFetch<CircleHistoryEntry[]>(`/api/reading-circles/${circleId}/history`)
      .then((loaded) => { if (active) setEntries(loaded ?? []); })
      .catch(() => { if (active) setFailed(true); });
    return () => { active = false; };
  }, [circleId, attempt]);

  const names = new Map(people.map((person) => [person.id, person.display_name]));
  for (const member of circle?.members ?? []) {
    if (member.kind === "user" && member.label) names.set(member.id, member.label);
  }

  return (
    <Modal open={!!circle} onClose={onClose} title={t("history.title", { name: circle?.name ?? "" })} description={t("history.description")} size="wide">
      {entries === null ? (
        <LoadState failed={failed} onRetry={() => setAttempt((value) => value + 1)} />
      ) : (
        <DataTable
          columns={[t("history.columns.when"), t("history.columns.what"), t("history.columns.who"), t("history.columns.change")]}
          emptyMessage={t("history.empty")}
        >
          {entries.map((entry, index) => (
            <tr key={`${entry.at}-${index}`} data-testid="circle-history-row">
              <td className="num">{formatDateTime(entry.at, locale)}</td>
              <td>
                {historyActionLabel(entry, t)}
                {entry.reason ? (
                  <span className="field-help">{KNOWN_REASONS.has(entry.reason) ? t(`history.reasons.${entry.reason}`) : entry.reason}</span>
                ) : null}
              </td>
              <td>{entry.actor_name ?? t("history.system")}</td>
              <td>{historyChangeText(entry, names, t)}</td>
            </tr>
          ))}
        </DataTable>
      )}
    </Modal>
  );
}
