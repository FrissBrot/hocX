"use client";

import { useCallback, useEffect, useId, useState } from "react";
import { useTranslations } from "next-intl";

import { LockedField } from "@/components/ui/locked-field";
import { SearchableSelect } from "@/components/ui/searchable-select";
import { useToast } from "@/contexts/toast-context";
import { browserApiFetch } from "@/lib/api/client";

import type { ProjectLinkKind, ProjectListResponse } from "./types";

type Option = { id: string; number: number; title: string; status: string };
type ItemProject = { project: Option | null; hidden: boolean; can_change: boolean };

function label(option: Option): string {
  return `PR-${option.number} · ${option.title}`;
}

/**
 * Feld «Projekt» in bestehenden Dialogen (Brief 67): zeigt und ändert das Projekt eines Termins oder einer Pendenz.
 * Lädt den Stand über /api/projects/item-project; ohne «Projekte ansehen» oder ohne Feature antwortet das Backend
 * 403 und das Feld erscheint nicht. Ändern geht über die Verknüpfungs-Routen (Schreibrecht am Objekt, Projekt offen).
 * Texte im Namespace «common», weil das Feld in vielen Bereichen sitzt (kein zusätzlicher Bereichs-Namespace).
 */
export function ProjectLinkField({ kind, itemId, readOnly = false }: { kind: ProjectLinkKind; itemId: string; readOnly?: boolean }) {
  const t = useTranslations("common.projectField");
  const showToast = useToast();
  const labelId = useId();
  const [state, setState] = useState<ItemProject | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let alive = true;
    browserApiFetch<ItemProject>(`/api/projects/item-project?kind=${kind}&item_id=${encodeURIComponent(itemId)}`)
      .then((result) => { if (alive) setState(result ?? null); })
      .catch(() => { if (alive) setState(null); });
    return () => { alive = false; };
  }, [kind, itemId]);

  const loadOptions = useCallback(async (query: string, signal: AbortSignal) => {
    const params = new URLSearchParams({ status: "open", limit: "30" });
    if (query) params.set("q", query);
    const result = await browserApiFetch<ProjectListResponse>(`/api/projects?${params.toString()}`, { signal });
    return (result?.items ?? []).map((item) => ({ id: item.id, number: item.number, title: item.title, status: item.status }));
  }, []);

  if (!state) return null;

  async function change(next: Option | null) {
    if (!state || busy) return;
    const previous = state.project;
    if ((previous?.id ?? null) === (next?.id ?? null)) return;
    setBusy(true);
    try {
      if (next) {
        // Verknüpfen hängt ein Objekt von einem anderen Projekt um (ein Objekt gehört zu höchstens einem Projekt)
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
  }

  const locked = readOnly || !state.can_change;
  return (
    <div className="field-stack project-link-field">
      <span className="field-label" id={labelId}>{t("label")}</span>
      {state.hidden ? (
        <LockedField label={t("label")} value={t("hidden")} reasonId={`${labelId}-hint`} />
      ) : locked ? (
        <LockedField label={t("label")} value={state.project ? label(state.project) : t("none")} reasonId={`${labelId}-hint`} />
      ) : (
        <SearchableSelect<Option, string>
          options={[]}
          loadOptions={loadOptions}
          selectedOption={state.project}
          getId={(option) => option.id}
          getLabel={label}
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
      {locked || state.hidden ? <span className="field-help" id={`${labelId}-hint`}>{state.hidden ? t("hiddenHint") : t("lockedHint")}</span> : null}
    </div>
  );
}
