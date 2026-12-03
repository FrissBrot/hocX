"use client";

import { useEffect, useRef, useState } from "react";
import { useTranslations } from "next-intl";

import { confirmAddToSharedAlbum } from "./album-share-release";
import { PhotoActionIcon } from "./photo-action-icon";
import { fetchAllPages } from "@/components/mobile/mobile-data";
import { Popover } from "@/components/ui/popover";
import { SearchableSelect } from "@/components/ui/searchable-select";
import { useConfirm } from "@/contexts/confirm-context";
import { useToast } from "@/contexts/toast-context";
import { browserApiFetch } from "@/lib/api/client";
import { formatDate } from "@/lib/utils/format";
import type { CycleConfigSummary, EventSummary, PhotoAlbum, SubmissionAssignment, SubmissionElementStatusEntry } from "@/types/api";

type BulkResult = { updated_ids: string[]; not_found_ids: string[] };
type Chunked = <R>(label: string, run: (ids: string[]) => Promise<R>) => Promise<{ results: R[]; failedChunks: number }>;

export type AssignTargetOption =
  | { key: string; group: "album"; label: string; album: PhotoAlbum }
  | { key: string; group: "cycle"; label: string; cycleConfigId: string }
  | { key: string; group: "element"; label: string; assignmentId: string; elementRef: string }
  | { key: string; group: "event"; label: string; eventId: string };

const GROUP_ORDER: AssignTargetOption["group"][] = ["album", "cycle", "element", "event"];

/** Sammelaktion «Zuordnen» im Upload-Verlauf (1.12): ersetzt die frühere Bezugswahl im Upload-
 * Dialog. Eine gruppierte Auswahl (Alben, Zyklen nach Periode, Abgabe-Elemente, Termine); Zyklen
 * und Abgabe-Elemente gehen an POST /files/bulk-assign-target (legt das Auto-Album bei Bedarf an),
 * Alben und Termine an die bestehenden Sammelrouten. */
export function PhotoBulkAssign({
  selectedCount,
  busy,
  setBusy,
  chunked,
  onDone,
}: {
  selectedCount: number;
  busy: boolean;
  setBusy: (busy: boolean) => void;
  chunked: Chunked;
  onDone: () => void;
}) {
  const t = useTranslations("photos.bulkBar.assign");
  const tShareRelease = useTranslations("photos.shareRelease");
  const confirm = useConfirm();
  const showToast = useToast();
  const anchorRef = useRef<HTMLDivElement>(null);
  const [open, setOpen] = useState(false);
  const [options, setOptions] = useState<AssignTargetOption[] | null>(null);
  const [selectedKey, setSelectedKey] = useState("");

  useEffect(() => {
    if (!open || options !== null) return;
    let active = true;
    void loadAssignTargets(t).then((loaded) => {
      if (active) setOptions(loaded);
    });
    return () => {
      active = false;
    };
  }, [open, options, t]);

  const selected = options?.find((option) => option.key === selectedKey) ?? null;

  async function assign() {
    if (!selected || busy) return;
    if (selected.group === "album" && !(await confirmAddToSharedAlbum(confirm, tShareRelease, selected.album, selectedCount))) return;
    setBusy(true);
    try {
      const outcome = await chunked<BulkResult | null>(t("progress"), (ids) => {
        if (selected.group === "album") {
          return browserApiFetch(`/api/files/albums/${encodeURIComponent(selected.album.id)}/items`, { method: "POST", body: JSON.stringify({ file_ids: ids }) }).then(
            () => ({ updated_ids: ids, not_found_ids: [] }),
          );
        }
        if (selected.group === "event") {
          return browserApiFetch<BulkResult>("/api/files/bulk-event-link", { method: "POST", body: JSON.stringify({ file_ids: ids, mode: "set", event_id: selected.eventId }) });
        }
        const target =
          selected.group === "cycle"
            ? { cycle_config_id: selected.cycleConfigId }
            : { submission_assignment_id: selected.assignmentId, submission_element_ref: selected.elementRef };
        return browserApiFetch<BulkResult>("/api/files/bulk-assign-target", { method: "POST", body: JSON.stringify({ file_ids: ids, ...target }) });
      });
      const updated = outcome.results.reduce((sum, result) => sum + (result?.updated_ids.length ?? 0), 0);
      if (updated > 0) showToast(t("doneToast", { count: updated, target: selected.label }), "success");
      else if (outcome.failedChunks === 0) showToast(t("noneToast"), "info");
      setOpen(false);
      onDone();
    } catch (error) {
      showToast(error instanceof Error && error.message ? error.message : t("error"), "error");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div ref={anchorRef}>
      <button type="button" className="button-secondary button-ghost" onClick={() => setOpen((value) => !value)} disabled={busy} aria-expanded={open}>
        <PhotoActionIcon name="album" />
        {t("action")}
      </button>
      <Popover open={open} onOpenChange={setOpen} anchorRef={anchorRef} className="photo-bulk-album-popover" role="dialog" label={t("action")}>
        <p className="field-help">{t("help")}</p>
        <SearchableSelect
          className="photo-bulk-bar-album-select"
          options={options ?? []}
          getId={(option) => option.key}
          getLabel={(option) => option.label}
          value={selectedKey || null}
          onChange={(option) => setSelectedKey(option?.key ?? "")}
          nullLabel={options === null ? t("loading") : t("placeholder")}
          searchPlaceholder={t("searchPlaceholder")}
          disabled={busy || options === null}
        />
        <button type="button" className="button-primary" onClick={() => void assign()} disabled={busy || !selected}>
          {t("apply")}
        </button>
      </Popover>
    </div>
  );
}

type TFunc = (key: string, values?: Record<string, string | number>) => string;

/** Ein fehlgeschlagener Abruf (z. B. ohne Recht auf Abgaben) lässt nur die Gruppe weg. */
function safe<T>(promise: Promise<T | null | undefined>, fallback: T): Promise<T> { // i18n-ok: TS-Generics, kein JSX-Text
  return promise.then((value) => value ?? fallback).catch(() => fallback);
}

/** Alle Ziele laden; fehlende Rechte (z. B. keine Abgaben) lassen nur die Gruppe weg. Die Gruppe
 * steht vorne im Label, so bleibt sie in der Suche und in der sortierten Liste sichtbar. */
export async function loadAssignTargets(t: TFunc): Promise<AssignTargetOption[]> {
  const [albums, cycles, assignments, events] = await Promise.all([
    safe(browserApiFetch<PhotoAlbum[]>("/api/files/albums"), [] as PhotoAlbum[]),
    safe(browserApiFetch<CycleConfigSummary[]>("/api/cycle-configs"), [] as CycleConfigSummary[]),
    safe(browserApiFetch<SubmissionAssignment[]>("/api/submission-assignments"), [] as SubmissionAssignment[]),
    safe(fetchAllPages<EventSummary>("/api/events"), [] as EventSummary[]),
  ]);
  const elementLists = await Promise.all(
    assignments.map((assignment) =>
      safe(browserApiFetch<SubmissionElementStatusEntry[]>(`/api/submission-assignments/${encodeURIComponent(assignment.id)}/elements`), [] as SubmissionElementStatusEntry[]).then(
        (elements) => ({ assignment, elements }),
      ),
    ),
  );
  const options: AssignTargetOption[] = [
    ...albums.map((album): AssignTargetOption => ({ key: `album:${album.id}`, group: "album", label: t("groupAlbum", { name: album.name }), album })),
    ...cycles.map((cycle): AssignTargetOption => ({ key: `cycle:${cycle.id}`, group: "cycle", label: t("groupCycle", { name: cycle.name }), cycleConfigId: cycle.id })),
    ...elementLists.flatMap(({ assignment, elements }) =>
      elements.map((element): AssignTargetOption => ({
        key: `element:${assignment.id}:${element.element_ref}`,
        group: "element",
        label: t("groupElement", { assignment: assignment.title, element: element.label }),
        assignmentId: assignment.id,
        elementRef: element.element_ref,
      })),
    ),
    ...events.map((event): AssignTargetOption => ({
      key: `event:${event.id}`,
      group: "event",
      label: t("groupEvent", { name: event.title, date: formatDate(event.event_date) }),
      eventId: event.id,
    })),
  ];
  return options.sort((a, b) => GROUP_ORDER.indexOf(a.group) - GROUP_ORDER.indexOf(b.group) || a.label.localeCompare(b.label));
}
