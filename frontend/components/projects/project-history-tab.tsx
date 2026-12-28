"use client";

import Link from "next/link";
import type { Route } from "next";
import { useEffect, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { EmptyState } from "@/components/ui/empty-state";
import { LoadState } from "@/components/ui/load-state";
import { browserApiFetch } from "@/lib/api/client";
import { formatDateTime } from "@/lib/utils/format";

import { itemHref } from "./project-links";
import type { ProjectHistoryEntry } from "./types";

/**
 * Projektakte, Reiter «Verlauf» (Brief 66): Änderungen am Projekt (wer, was, wann) aus dem Protokoll der
 * Organisation, neueste zuerst. Verknüpfungen erscheinen nur mit Objekten, die die Person sieht.
 */
export function ProjectHistoryTab({ projectId, revision }: { projectId: string; revision: number }) {
  const t = useTranslations("projects");
  const locale = useLocale();
  const [entries, setEntries] = useState<ProjectHistoryEntry[] | null>(null);
  const [failed, setFailed] = useState(false);
  const [round, setRound] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    setFailed(false);
    browserApiFetch<ProjectHistoryEntry[]>(`/api/projects/${projectId}/history`, { signal: controller.signal })
      .then((result) => setEntries(result ?? []))
      .catch((error: unknown) => {
        if ((error as { name?: string })?.name !== "AbortError") setFailed(true);
      });
    return () => controller.abort();
  }, [projectId, round, revision]);

  if (!entries) return <LoadState failed={failed} onRetry={() => setRound((value) => value + 1)} />;
  if (entries.length === 0) return <EmptyState title={t("history.emptyTitle")} description={t("history.emptyText")} />;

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

  return (
    <section aria-labelledby="project-history-title">
      <h2 className="project-section-title" id="project-history-title">{t("history.title")}</h2>
      <ol className="project-history">
        {entries.map((entry, index) => (
          <li key={`${entry.at}-${index}`} className="project-history-row">
            <span className="muted num project-history-when">{formatDateTime(entry.at, locale)}</span>
            <span className="project-history-what">
              {describe(entry)}
              {entry.item_id && entry.kind && entry.item_title ? (
                <>
                  {" "}
                  <Link href={itemHref({ kind: entry.kind, id: entry.item_id }) as Route}>{entry.item_title}</Link>
                </>
              ) : null}
            </span>
            <span className="muted project-history-who">{entry.actor_name ?? t("history.system")}</span>
          </li>
        ))}
      </ol>
    </section>
  );
}
