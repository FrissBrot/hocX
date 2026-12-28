"use client";

import Link from "next/link";
import type { Route } from "next";
import { useTranslations } from "next-intl";

import { EmptyState } from "@/components/ui/empty-state";

/**
 * Projektakte, Reiter «Zeit» (Platzhalter): Die Zeit eines Projekts baut der Zeit-Strang (P7) als eigene Komponente
 * unter components/time. Bis sie im Integrationszweig ist, führt der Reiter auf die Zeit-Seite mit Projektfilter.
 */
export function ProjectTimeTab({ projectId }: { projectId: string }) {
  const t = useTranslations("projects");
  return (
    <EmptyState
      title={t("time.title")}
      description={t("time.text")}
      actions={<Link className="button-secondary" href={`/time?project=${encodeURIComponent(projectId)}` as Route}>{t("time.open")}</Link>}
    />
  );
}
