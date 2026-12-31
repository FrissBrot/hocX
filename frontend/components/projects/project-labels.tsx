"use client";

import { useTranslations } from "next-intl";

import { Badge, type BadgeVariant } from "@/components/ui/badge";

import type { ProjectListStats, ProjectStatus, ProjectTrafficLight, ProjectTrafficReason, ProjectTypeRead, ProjectTypeRef } from "./types";

type T = (key: string, values?: Record<string, string | number>) => string;

const STATUS_VARIANT: Record<ProjectStatus, BadgeVariant> = {
  planned: "info",
  active: "success",
  paused: "warning",
  closed: "neutral",
  cancelled: "neutral",
};

/** Nummer wie «PR-14» (lückenlos je Organisation). */
export function projectNumber(number: number): string {
  return `PR-${number}`;
}

/** Name einer Projektart: eigener Name oder die übersetzte Bezeichnung der mitgelieferten Art. */
type TypeNameSource = Pick<ProjectTypeRef | ProjectTypeRead, "name" | "system_key">;

export function projectTypeName(type: TypeNameSource | null, t: T): string {
  if (!type) return "";
  if (type.name) return type.name;
  return type.system_key ? t(`types.${type.system_key}`) : "";
}

export function ProjectStatusBadge({ status }: { status: ProjectStatus }) {
  const t = useTranslations("projects");
  return <Badge variant={STATUS_VARIANT[status]}>{t(`status.${status}`)}</Badge>;
}

const LIGHT_VARIANT: Record<ProjectTrafficLight["level"], BadgeVariant> = {
  green: "success",
  yellow: "warning",
  red: "danger",
  grey: "neutral",
};

/** Ampel als Badge mit Punkt und Wort (Farbe nie allein). */
export function TrafficLightBadge({ level }: { level: ProjectTrafficLight["level"] }) {
  const t = useTranslations("projects");
  return <Badge variant={LIGHT_VARIANT[level]} dot>{t(`light.${level}`)}</Badge>;
}

export function trafficVariant(level: ProjectTrafficLight["level"]): BadgeVariant {
  return LIGHT_VARIANT[level];
}

/** Text eines Ampel-Grunds («3 Pendenzen überfällig», «Stundenbudget zu 92 % verbraucht»). */
export function trafficReasonText(reason: ProjectTrafficReason, t: T): string {
  return t(`light.reason.${reason.code}`, { count: reason.count ?? 0, percent: reason.percent ?? 0, days: reason.days ?? 0 });
}

/**
 * Ampel mit Form, Wort und Farbe (Mockup 1.19): Kreis «Im Plan», Raute «Achtung», Quadrat «Kritisch», grauer Kreis
 * «Noch keine Angaben». Mit `stats` steht statt des Worts der wichtigste Grund; `label` ersetzt das Wort ganz
 * (Prüfliste «Abschliessen»), `hideLabel` zeigt nur das Zeichen neben eigenem Text.
 */
export function ProjectAmpel({
  level,
  stats,
  label,
  hideLabel = false,
}: {
  level?: ProjectTrafficLight["level"];
  stats?: ProjectListStats;
  label?: string;
  hideLabel?: boolean;
}) {
  const t = useTranslations("projects");
  const value = stats?.light ?? level ?? "grey";
  const text = label ?? (stats?.reason && (value === "yellow" || value === "red") ? trafficReasonText(stats.reason, t) : t(`light.${value}`));
  return (
    <span className={`project-ampel project-ampel-${value}`}>
      {hideLabel ? <span className="visually-hidden">{text}</span> : text}
    </span>
  );
}
