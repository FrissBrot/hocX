"use client";

import { useEffect, useState } from "react";
import type { Route } from "next";
import Link from "next/link";
import { useTranslations } from "next-intl";

import { browserApiFetch } from "@/lib/api/client";
import { formatDate } from "@/lib/utils/format";

type SourceFile = { id: string; name: string; version: number | null; imported_at: string };

/**
 * «Übernommen aus …» (1.20, Entscheid O2: Verweis Datei <-> Liste): Dateien aus «Dateien», aus denen Einträge dieser
 * Liste stammen - nur Dateien, die die Person lesen darf (Backend). Nach der Übernahme gilt die Liste, die Datei ist
 * eine Momentaufnahme. Ohne Quelldatei nichts.
 */
export function ListSourceFiles({ listId }: { listId: string }) {
  const t = useTranslations("listsFromFile.sourceFiles");
  const [files, setFiles] = useState<SourceFile[]>([]);
  useEffect(() => {
    let active = true;
    browserApiFetch<SourceFile[]>(`/api/lists/${encodeURIComponent(listId)}/source-files`)
      .then((loaded) => active && setFiles(loaded))
      .catch(() => active && setFiles([]));
    return () => {
      active = false;
    };
  }, [listId]);
  if (!files.length) return null;
  const [latest, ...rest] = files;
  return (
    <span className="muted">
      {" · "}
      {t("label")}{" "}
      <Link href={`/files?open=${encodeURIComponent(latest.id)}` as Route}>{latest.name}</Link>
      {latest.version && latest.version > 1 ? ` (${t("version", { version: latest.version })})` : ""}
      {" "}
      {t("date", { date: formatDate(latest.imported_at) })}
      {rest.length ? ` ${t("more", { count: rest.length })}` : ""}
    </span>
  );
}
