"use client";

import Link from "next/link";
import type { Route } from "next";
import { useCallback, useEffect, useMemo, useState } from "react";
import { useTranslations } from "next-intl";

import { ActionMenu } from "@/components/ui/action-menu";
import { Badge, type BadgeVariant } from "@/components/ui/badge";
import { ClassificationBadge } from "@/components/ui/classification-badge";
import { DataTable } from "@/components/ui/data-table";
import { EmptyState } from "@/components/ui/empty-state";
import { LoadState } from "@/components/ui/load-state";
import { Modal } from "@/components/ui/modal";
import { SearchInput } from "@/components/ui/search-input";
import { useConfirm } from "@/contexts/confirm-context";
import { useToast } from "@/contexts/toast-context";
import { browserApiFetch } from "@/lib/api/client";
import { apiErrorMessage } from "@/lib/api/error-message";
import { swissTodayIso } from "@/lib/submissions/outstanding";
import { formatDate } from "@/lib/utils/format";

import type { ProjectLinkCandidate, ProjectLinkedItem, ProjectLinkedItems, ProjectLinkKind } from "./types";

/** Adresse des Objekts in seinem Bereich (gleiche Wege wie Benachrichtigungen und Suche). */
export function itemHref(item: Pick<ProjectLinkedItem, "kind" | "id">): string {
  const id = encodeURIComponent(item.id);
  switch (item.kind) {
    case "event":
      return `/events?event=${id}`;
    case "protocol":
      return `/protocols/${id}`;
    case "template":
      return `/templates/${id}`;
    case "todo":
      return `/todos?todo=${id}`;
    case "submission":
      return `/submission-assignments?assignment=${id}`;
    case "file":
      return `/files?open=${id}`;
    case "album":
    default:
      return "/photos";
  }
}

const TODO_VARIANT: Record<string, BadgeVariant> = { open: "info", in_progress: "warning", done: "success", cancelled: "neutral" };
const PROTOCOL_VARIANT: Record<string, BadgeVariant> = { geplant: "info", vorbereitet: "info", "durchgeführt": "warning", abgeschlossen: "success" };

function isOpenTodo(item: ProjectLinkedItem): boolean {
  return item.status !== "done" && item.status !== "cancelled";
}

/**
 * Ein Reiter der Projektakte mit verknüpften Objekten (Brief 66, gemeinsames Muster): Anzahl, Suche, «Bestehende
 * zuordnen» (Auswahl mit Suche und Mehrfachwahl) und je Zeile «Vom Projekt lösen». Es erscheint nur, was die Person
 * im Bereich ohnehin sieht (Backend); lösen darf nur, wer das Objekt bearbeiten darf.
 */
export function ProjectLinksTab({
  projectId,
  kind,
  editable,
  onChanged,
}: {
  projectId: string;
  kind: ProjectLinkKind;
  /** Projekt offen (nicht abgeschlossen/archiviert) - sonst nur lesen */
  editable: boolean;
  onChanged: () => void;
}) {
  const t = useTranslations("projects");
  const showToast = useToast();
  const confirm = useConfirm();
  const [data, setData] = useState<ProjectLinkedItems | null>(null);
  const [failed, setFailed] = useState(false);
  const [round, setRound] = useState(0);
  const [query, setQuery] = useState("");
  const [picking, setPicking] = useState(false);

  useEffect(() => {
    const controller = new AbortController();
    setFailed(false);
    browserApiFetch<ProjectLinkedItems>(`/api/projects/${projectId}/links?kind=${kind}`, { signal: controller.signal })
      .then((result) => setData(result ?? { items: [], truncated: false }))
      .catch((error: unknown) => {
        if ((error as { name?: string })?.name !== "AbortError") setFailed(true);
      });
    return () => controller.abort();
  }, [projectId, kind, round]);

  const reload = useCallback(() => {
    setRound((value) => value + 1);
    onChanged();
  }, [onChanged]);

  const items = useMemo(() => {
    const needle = query.trim().toLowerCase();
    const rows = (data?.items ?? []).filter((item) => !needle || item.title.toLowerCase().includes(needle));
    if (kind === "todo") return [...rows.filter(isOpenTodo), ...rows.filter((item) => !isOpenTodo(item))];
    if (kind === "event" || kind === "protocol") return [...rows].sort((a, b) => (b.date ?? "").localeCompare(a.date ?? ""));
    return rows;
  }, [data, query, kind]);

  async function setMilestone(item: ProjectLinkedItem, value: boolean) {
    try {
      await browserApiFetch(`/api/projects/${projectId}/milestones/${item.id}`, { method: "PUT", body: JSON.stringify({ is_milestone: value }) });
      showToast(value ? t("links.milestoneSet") : t("links.milestoneCleared"), "success");
      reload();
    } catch (error) {
      showToast(apiErrorMessage(error, t, "errors", t("errors.saveFailed")), "error");
    }
  }

  async function unlink(item: ProjectLinkedItem) {
    const ok = await confirm({ title: t("links.unlinkTitle"), message: t("links.unlinkMessage", { title: item.title }), confirmLabel: t("links.unlink") });
    if (!ok) return;
    try {
      await browserApiFetch(`/api/projects/${projectId}/links/${item.kind}/${item.id}`, { method: "DELETE" });
      showToast(t("links.unlinked"), "success");
      reload();
    } catch (error) {
      showToast(apiErrorMessage(error, t, "errors", t("errors.saveFailed")), "error");
    }
  }

  const canAssign = editable;
  const columns = [
    { key: "title", label: t("links.colTitle") },
    ...(kind === "file" || kind === "album" ? [] : [{ key: "date", label: t(`links.colDate.${kind}`) }]),
    ...(kind === "todo" || kind === "protocol" ? [{ key: "status", label: t("links.colStatus") }] : []),
    ...(kind === "protocol" || kind === "file" || kind === "event" ? [{ key: "level", label: t("links.colLevel") }] : []),
    { key: "actions", label: t("links.colActions") },
  ];

  const statusBadge = (item: ProjectLinkedItem) => {
    if (!item.status) return null;
    if (kind === "todo") return <Badge variant={TODO_VARIANT[item.status] ?? "neutral"}>{t(`links.todoStatus.${item.status}`)}</Badge>;
    if (kind === "protocol") return <Badge variant={PROTOCOL_VARIANT[item.status] ?? "neutral"}>{t(`links.protocolStatus.${item.status}`)}</Badge>;
    return null;
  };

  // Pendenzen (Brief 66): Gruppen «Meilensteine» und «Übrige», sobald es Meilensteine gibt
  const milestones = kind === "todo" ? items.filter((item) => item.milestone) : [];
  const others = kind === "todo" ? items.filter((item) => !item.milestone) : items;

  const renderRow = (item: ProjectLinkedItem) => (
            <tr key={item.id}>
              <td>
                <Link className="table-row-link" href={itemHref(item) as Route}>{item.title || t("links.untitled")}</Link>
                {kind === "todo" && item.milestone ? <> <Badge variant="info">{t("links.milestone")}</Badge></> : null}
              </td>
              {kind === "file" || kind === "album" ? null : (
                <td className="num">
                  {item.date ? formatDate(item.date) : "–"}
                  {kind === "event" && item.status === "cancelled" ? <> <Badge variant="neutral">{t("links.cancelled")}</Badge></> : null}
                  {kind === "todo" && item.date && isOpenTodo(item) && item.date < swissTodayIso()
                    ? <> <Badge variant="danger">{t("links.overdue")}</Badge></> : null}
                </td>
              )}
              {kind === "todo" || kind === "protocol" ? <td>{statusBadge(item)}</td> : null}
              {kind === "protocol" || kind === "file" || kind === "event" ? (
                <td>{item.classification != null && item.classification >= 1 ? <ClassificationBadge level={item.classification} /> : null}</td>
              ) : null}
              <td>
                {editable && item.writable ? (
                  kind === "todo" ? (
                    <ActionMenu
                      ariaLabel={t("links.rowActions", { title: item.title })}
                      data-help-id="projects.milestone"
                      items={[
                        { label: item.milestone ? t("links.milestoneOff") : t("links.milestoneOn"), onClick: () => void setMilestone(item, !item.milestone) },
                        { label: t("links.unlink"), onClick: () => void unlink(item) },
                      ]}
                    />
                  ) : (
                    <ActionMenu ariaLabel={t("links.rowActions", { title: item.title })} items={[{ label: t("links.unlink"), onClick: () => void unlink(item) }]} />
                  )
                ) : null}
              </td>
            </tr>
  );

  return (
    <section className="project-links" aria-labelledby={`project-links-${kind}`}>
      <div className="project-links-head">
        <h2 className="project-section-title" id={`project-links-${kind}`}>
          {data ? t(`links.count.${kind}`, { count: data.items.length }) : t(`links.title.${kind}`)}
        </h2>
        <div className="u-flex u-wrap u-gap-2 project-links-actions">
          {data && data.items.length > 0 ? <SearchInput value={query} onChange={setQuery} placeholder={t("links.search")} clearLabel={t("filter.clear")} /> : null}
          {canAssign ? (
            <button type="button" className="button-secondary projects-foot-dup" onClick={() => setPicking(true)} data-help-id="projects.assign">
              {t("links.assign")}
            </button>
          ) : null}
        </div>
      </div>

      {!data ? (
        <LoadState failed={failed} onRetry={() => setRound((value) => value + 1)} />
      ) : data.items.length === 0 ? (
        <EmptyState
          title={t(`links.empty.${kind}`)}
          description={canAssign ? t("links.emptyText") : t("links.emptyReadOnly")}
          actions={canAssign ? <button type="button" className="button-primary" onClick={() => setPicking(true)}>{t("links.assign")}</button> : undefined}
        />
      ) : (
        kind === "todo" && milestones.length ? (
          <>
            <h3 className="project-links-group">{t("links.groupMilestones")}</h3>
            <DataTable columns={columns} emptyMessage={t("links.noMatches")}>{milestones.map(renderRow)}</DataTable>
            <h3 className="project-links-group">{t("links.groupOthers")}</h3>
            <DataTable columns={columns} emptyMessage={t("links.noOthers")}>{others.map(renderRow)}</DataTable>
          </>
        ) : (
          <DataTable columns={columns} emptyMessage={t("links.noMatches")}>{items.map(renderRow)}</DataTable>
        )
      )}
      {data?.truncated ? <p className="field-help">{t("links.truncated")}</p> : null}

      {canAssign && data && data.items.length > 0 ? (
        <div className="projects-mobile-foot">
          <button type="button" className="button-secondary" onClick={() => setPicking(true)}>{t("links.assignShort")}</button>
        </div>
      ) : null}

      {picking ? (
        <AssignDialog
          projectId={projectId}
          kind={kind}
          onClose={() => setPicking(false)}
          onAssigned={(count) => {
            setPicking(false);
            showToast(t("links.assigned", { count }), "success");
            reload();
          }}
        />
      ) : null}
    </section>
  );
}

/** «Bestehende zuordnen»: Suche über Objekte, die die Person verknüpfen darf, Mehrfachwahl, ein Knopf zum Zuordnen. */
function AssignDialog({ projectId, kind, onClose, onAssigned }: { projectId: string; kind: ProjectLinkKind; onClose: () => void; onAssigned: (count: number) => void }) {
  const t = useTranslations("projects");
  const showToast = useToast();
  const [query, setQuery] = useState("");
  const [rows, setRows] = useState<ProjectLinkCandidate[] | null>(null);
  const [failed, setFailed] = useState(false);
  const [chosen, setChosen] = useState<Map<string, ProjectLinkCandidate>>(new Map());
  const [busy, setBusy] = useState(false);
  const [round, setRound] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    const handle = setTimeout(() => {
      const params = new URLSearchParams({ kind });
      if (query.trim()) params.set("q", query.trim());
      setFailed(false);
      browserApiFetch<ProjectLinkCandidate[]>(`/api/projects/${projectId}/link-candidates?${params.toString()}`, { signal: controller.signal })
        .then((result) => setRows(result ?? []))
        .catch((error: unknown) => {
          if ((error as { name?: string })?.name !== "AbortError") setFailed(true);
        });
    }, 200);
    return () => {
      clearTimeout(handle);
      controller.abort();
    };
  }, [projectId, kind, query, round]);

  function toggle(row: ProjectLinkCandidate) {
    setChosen((current) => {
      const next = new Map(current);
      if (next.has(row.id)) next.delete(row.id);
      else next.set(row.id, row);
      return next;
    });
  }

  async function submit() {
    setBusy(true);
    let done = 0;
    for (const row of chosen.values()) {
      try {
        await browserApiFetch(`/api/projects/${projectId}/links`, { method: "POST", body: JSON.stringify({ kind, item_id: row.id }) });
        done += 1;
      } catch (error) {
        showToast(`${row.title}: ${apiErrorMessage(error, t, "errors", t("errors.saveFailed"))}`, "error");
      }
    }
    setBusy(false);
    if (done > 0) onAssigned(done);
  }

  return (
    <Modal open size="m" title={t(`links.assignTitle.${kind}`)} description={t("links.assignLead")} onClose={onClose}>
      <div className="project-assign">
        <SearchInput value={query} onChange={setQuery} placeholder={t("links.search")} clearLabel={t("filter.clear")} autoFocus />
        {!rows ? (
          <LoadState failed={failed} onRetry={() => setRound((value) => value + 1)} />
        ) : rows.length === 0 ? (
          <p className="muted">{t("links.noCandidates")}</p>
        ) : (
          <ul className="project-assign-list">
            {rows.map((row) => (
              <li key={row.id}>
                <label className="project-assign-row">
                  <input type="checkbox" checked={chosen.has(row.id)} onChange={() => toggle(row)} />
                  <span className="project-assign-title">{row.title || t("links.untitled")}</span>
                  {row.date ? <span className="muted num">{formatDate(row.date)}</span> : null}
                  {row.linked_elsewhere ? <Badge variant="warning">{t("links.linkedElsewhere")}</Badge> : null}
                </label>
              </li>
            ))}
          </ul>
        )}
        {[...chosen.values()].some((row) => row.linked_elsewhere) ? <p className="field-help">{t("links.moveHint")}</p> : null}
      </div>
      <div className="modal-actions">
        <span className="muted num project-dialog-note">{t("links.chosen", { count: chosen.size })}</span>
        <button type="button" className="button-ghost" onClick={onClose}>{t("dialog.cancel")}</button>
        <button type="button" className="button-primary" disabled={chosen.size === 0 || busy} onClick={() => void submit()}>
          {t("links.assignSubmit", { count: chosen.size })}
        </button>
      </div>
    </Modal>
  );
}
