"use client";

import { useCallback, useEffect, useId, useState } from "react";
import { useTranslations } from "next-intl";

import { LockedField } from "@/components/ui/locked-field";
import { SearchableSelect } from "@/components/ui/searchable-select";
import { useToast } from "@/contexts/toast-context";
import { browserApiFetch } from "@/lib/api/client";

import type { ProjectLinkKind, ProjectListResponse } from "./types";

const ENDED = new Set(["closed", "cancelled"]);

export type ProjectLinkOption = { id: string; number: number; title: string; status: string };
type ItemProject = { project: ProjectLinkOption | null; hidden: boolean; can_change: boolean };

export function projectLinkLabel(option: ProjectLinkOption): string {
  return `PR-${option.number} · ${option.title}`;
}

/** Stand und Ändern des Projekts eines Objekts (geteilt zwischen Feld und Kopf-Chip im Protokoll). */
export type ItemProjectController = {
  state: ItemProject | null;
  busy: boolean;
  change: (next: ProjectLinkOption | null) => Promise<void>;
};

/**
 * Lädt das Projekt eines Objekts über /api/projects/item-project. Ohne «Projekte ansehen» oder ohne Feature antwortet
 * das Backend 403 und ``state`` bleibt ``null`` (Feld/Chip erscheinen nicht). Ändern geht über die Verknüpfungs-Routen
 * (Schreibrecht am Objekt, Projekt offen); Verknüpfen hängt ein Objekt von einem anderen Projekt um.
 */
export function useItemProject(kind: ProjectLinkKind, itemId: string, enabled = true): ItemProjectController {
  const t = useTranslations("common.projectField");
  const showToast = useToast();
  const [state, setState] = useState<ItemProject | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (!enabled) return;
    let alive = true;
    browserApiFetch<ItemProject>(`/api/projects/item-project?kind=${kind}&item_id=${encodeURIComponent(itemId)}`)
      .then((result) => { if (alive) setState(result ?? null); })
      .catch(() => { if (alive) setState(null); });
    return () => { alive = false; };
  }, [kind, itemId, enabled]);

  const change = useCallback(async (next: ProjectLinkOption | null) => {
    if (!state || busy) return;
    const previous = state.project;
    if ((previous?.id ?? null) === (next?.id ?? null)) return;
    setBusy(true);
    try {
      if (next) {
        await browserApiFetch(`/api/projects/${next.id}/links`, { method: "POST", body: JSON.stringify({ kind, item_id: itemId }) });
      } else if (previous) {
        await browserApiFetch(`/api/projects/${previous.id}/links/${kind}/${itemId}`, { method: "DELETE" });
      }
      setState({ ...state, project: next });
      showToast(t("saved"), "success");
    } catch {
      showToast(t("failed"), "error");
    } finally {
      setBusy(false);
    }
  }, [state, busy, kind, itemId, showToast, t]);

  return { state, busy, change };
}

/**
 * Feld «Projekt» in bestehenden Dialogen (Brief 67): Termin, Pendenz, Protokoll, Abgabe. Texte im Namespace «common»,
 * weil das Feld in vielen Bereichen sitzt (kein zusätzlicher Bereichs-Namespace).
 */
export function ProjectLinkField({ kind, itemId, readOnly = false }: { kind: ProjectLinkKind; itemId: string; readOnly?: boolean }) {
  const controller = useItemProject(kind, itemId);
  return <ProjectLinkFieldView controller={controller} readOnly={readOnly} />;
}

/** Darstellung des Felds zu einem bestehenden Controller (z. B. im Popover des Protokoll-Kopfs). */
export function ProjectLinkFieldView({ controller, readOnly = false }: { controller: ItemProjectController; readOnly?: boolean }) {
  const t = useTranslations("common.projectField");
  const labelId = useId();
  const { state, busy, change } = controller;

  const loadOptions = useCallback(async (query: string, signal: AbortSignal) => {
    const params = new URLSearchParams({ status: "open", limit: "30" });
    if (query) params.set("q", query);
    const result = await browserApiFetch<ProjectListResponse>(`/api/projects?${params.toString()}`, { signal });
    return (result?.items ?? []).map((item) => ({ id: item.id, number: item.number, title: item.title, status: item.status }));
  }, []);

  if (!state) return null;

  const locked = readOnly || !state.can_change;
  return (
    <div className="field-stack project-link-field">
      <span className="field-label" id={labelId}>{t("label")}</span>
      {state.hidden ? (
        <LockedField label={t("label")} value={t("hidden")} reasonId={`${labelId}-hint`} />
      ) : locked ? (
        <LockedField label={t("label")} value={state.project ? projectLinkLabel(state.project) : t("none")} reasonId={`${labelId}-hint`} />
      ) : (
        <SearchableSelect<ProjectLinkOption, string>
          options={[]}
          loadOptions={loadOptions}
          selectedOption={state.project}
          getId={(option) => option.id}
          getLabel={projectLinkLabel}
          value={state.project?.id ?? null}
          onChange={(option) => void change(option)}
          nullLabel={t("none")}
          placeholder={t("none")}
          searchPlaceholder={t("search")}
          emptyLabel={t("noMatches")}
          disabled={busy}
          triggerProps={{ "aria-labelledby": labelId }}
        />
      )}
      {locked || state.hidden ? (
        <span className="field-help" id={`${labelId}-hint`}>
          {state.hidden ? t("hiddenHint") : state.project && ENDED.has(state.project.status) ? t("endedHint") : t("lockedHint")}
        </span>
      ) : null}
    </div>
  );
}
