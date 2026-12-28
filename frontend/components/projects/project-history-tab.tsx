"use client";

import Link from "next/link";
import type { Route } from "next";
import { useEffect, useId, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { ActionMenu } from "@/components/ui/action-menu";
import { Badge } from "@/components/ui/badge";
import { EmptyState } from "@/components/ui/empty-state";
import { FilterTabs } from "@/components/ui/filter-tabs";
import { LoadState } from "@/components/ui/load-state";
import { useConfirm } from "@/contexts/confirm-context";
import { useToast } from "@/contexts/toast-context";
import { browserApiFetch } from "@/lib/api/client";
import { apiErrorMessage } from "@/lib/api/error-message";
import { formatDateTime } from "@/lib/utils/format";

import { itemHref } from "./project-links";
import type { ProjectHistoryEntry, ProjectNote, ProjectNotes } from "./types";

type Filter = "all" | "notes" | "changes";
const NOTE_MAX = 4000;

type Row = { kind: "change"; at: string; entry: ProjectHistoryEntry } | { kind: "note"; at: string; note: ProjectNote };

/** Änderungen und Notizen zu einer Zeitleiste, neueste zuerst (ISO-Zeitpunkte sind direkt vergleichbar). */
export function mergeTimeline(entries: ProjectHistoryEntry[], notes: ProjectNote[], filter: Filter): Row[] {
  const rows: Row[] = [
    ...(filter === "notes" ? [] : entries.map((entry) => ({ kind: "change" as const, at: entry.at, entry }))),
    ...(filter === "changes" ? [] : notes.map((note) => ({ kind: "note" as const, at: note.created_at, note }))),
  ];
  return rows.sort((a, b) => Date.parse(b.at) - Date.parse(a.at));
}

/**
 * Projektakte, Reiter «Verlauf» (Brief 66): Zeitleiste aus Änderungen am Projekt (wer, was, wann; Verknüpfungen nur
 * mit Objekten, die die Person sieht) und Notizen. Oben das Eingabefeld «Notiz hinzufügen» (nur mit
 * Bearbeitungsrecht im offenen Projekt), darüber der Filter «Alles / Notizen / Änderungen».
 */
export function ProjectHistoryTab({ projectId, revision }: { projectId: string; revision: number }) {
  const t = useTranslations("projects");
  const locale = useLocale();
  const showToast = useToast();
  const confirm = useConfirm();
  const fieldId = useId();
  const [entries, setEntries] = useState<ProjectHistoryEntry[] | null>(null);
  const [notes, setNotes] = useState<ProjectNotes | null>(null);
  const [failed, setFailed] = useState(false);
  const [round, setRound] = useState(0);
  const [filter, setFilter] = useState<Filter>("all");
  const [draft, setDraft] = useState("");
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    const controller = new AbortController();
    setFailed(false);
    Promise.all([
      browserApiFetch<ProjectHistoryEntry[]>(`/api/projects/${projectId}/history`, { signal: controller.signal }),
      browserApiFetch<ProjectNotes>(`/api/projects/${projectId}/notes`, { signal: controller.signal }),
    ])
      .then(([history, noteList]) => {
        setEntries(history ?? []);
        setNotes(noteList ?? { items: [], can_add: false });
      })
      .catch((error: unknown) => {
        if ((error as { name?: string })?.name !== "AbortError") setFailed(true);
      });
    return () => controller.abort();
  }, [projectId, round, revision]);

  if (!entries || !notes) return <LoadState failed={failed} onRetry={() => setRound((value) => value + 1)} />;

  async function addNote() {
    const body = draft.trim();
    if (!body || saving) return;
    setSaving(true);
    try {
      const created = await browserApiFetch<ProjectNote>(`/api/projects/${projectId}/notes`, { method: "POST", body: JSON.stringify({ body }) });
      if (created) setNotes((current) => (current ? { ...current, items: [created, ...current.items] } : current));
      setDraft("");
      showToast(t("history.noteAdded"), "success");
    } catch (error) {
      showToast(apiErrorMessage(error, t, "errors", t("errors.saveFailed")), "error");
    } finally {
      setSaving(false);
    }
  }

  async function deleteNote(note: ProjectNote) {
    const ok = await confirm({ title: t("history.noteDeleteTitle"), message: t("history.noteDeleteMessage"), confirmLabel: t("history.noteDelete"), tone: "danger" });
    if (!ok) return;
    try {
      await browserApiFetch(`/api/projects/${projectId}/notes/${note.id}`, { method: "DELETE" });
      setNotes((current) => (current ? { ...current, items: current.items.filter((item) => item.id !== note.id) } : current));
      showToast(t("history.noteDeleted"), "success");
    } catch (error) {
      showToast(apiErrorMessage(error, t, "errors", t("errors.saveFailed")), "error");
    }
  }

  const describe = (entry: ProjectHistoryEntry) => {
    switch (entry.action) {
      case "updated":
        return entry.fields.length
          ? t("history.updatedFields", { fields: entry.fields.map((field) => t(`history.field.${field}`)).join(", ") })
          : t("history.action.updated");
      case "status_changed":
        return t("history.statusChanged", {
          from: entry.status_from ? t(`status.${entry.status_from}`) : "–",
          to: entry.status_to ? t(`status.${entry.status_to}`) : "–",
        });
      case "linked":
      case "unlinked":
        return t(`history.action.${entry.action}`, { kind: entry.kind ? t(`history.kind.${entry.kind}`) : "" });
      default:
        return t(`history.action.${entry.action}`);
    }
  };

  const rows = mergeTimeline(entries, notes.items, filter);
  const nothing = entries.length === 0 && notes.items.length === 0;

  return (
    <section aria-labelledby="project-history-title">
      <h2 className="project-section-title" id="project-history-title">{t("history.title")}</h2>

      {notes.can_add ? (
        <form className="project-note-form" onSubmit={(event) => { event.preventDefault(); void addNote(); }}>
          <label className="field-stack">
            <span className="field-label">{t("history.noteLabel")}</span>
            <textarea
              id={fieldId}
              rows={3}
              maxLength={NOTE_MAX}
              value={draft}
              placeholder={t("history.notePlaceholder")}
              onChange={(event) => setDraft(event.target.value)}
            />
          </label>
          <div className="project-note-form-actions">
            <button type="submit" className="button-primary" disabled={!draft.trim() || saving} data-help-id="projects.note_add">
              {t("history.noteAdd")}
            </button>
          </div>
        </form>
      ) : null}

      {nothing ? (
        <EmptyState title={t("history.emptyTitle")} description={notes.can_add ? t("history.emptyTextNotes") : t("history.emptyText")} />
      ) : (
        <>
          <div className="project-history-filter">
            <FilterTabs<Filter>
              ariaLabel={t("history.filterLabel")}
              value={filter}
              onChange={setFilter}
              options={[
                { value: "all", label: t("history.filterAll") },
                { value: "notes", label: t("history.filterNotes"), count: notes.items.length },
                { value: "changes", label: t("history.filterChanges"), count: entries.length },
              ]}
            />
          </div>
          {rows.length === 0 ? (
            <p className="muted">{filter === "notes" ? t("history.noNotes") : t("history.noChanges")}</p>
          ) : (
            <ol className="project-history">
              {rows.map((row, index) =>
                row.kind === "note" ? (
                  <li key={`note-${row.note.id}`} className="project-history-row project-history-note">
                    <span className="muted num project-history-when">{formatDateTime(row.at, locale)}</span>
                    <span className="project-history-what">{row.note.body}</span>
                    <span className="muted project-history-who">
                      <Badge variant="info">{t("history.noteBadge")}</Badge>
                      {row.note.author_name ?? t("history.system")}
                      {row.note.can_delete ? (
                        <ActionMenu
                          ariaLabel={t("history.noteActions")}
                          items={[{ label: t("history.noteDelete"), onClick: () => void deleteNote(row.note), danger: true }]}
                        />
                      ) : null}
                    </span>
                  </li>
                ) : (
                  <li key={`${row.at}-${index}`} className="project-history-row">
                    <span className="muted num project-history-when">{formatDateTime(row.at, locale)}</span>
                    <span className="project-history-what">
                      {describe(row.entry)}
                      {row.entry.item_id && row.entry.kind && row.entry.item_title ? (
                        <>
                          {" "}
                          <Link href={itemHref({ kind: row.entry.kind, id: row.entry.item_id }) as Route}>{row.entry.item_title}</Link>
                        </>
                      ) : null}
                    </span>
                    <span className="muted project-history-who">{row.entry.actor_name ?? t("history.system")}</span>
                  </li>
                ),
              )}
            </ol>
          )}
        </>
      )}
    </section>
  );
}
