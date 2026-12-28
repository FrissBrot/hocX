"use client";

import { useTranslations } from "next-intl";

import { Badge, type BadgeVariant } from "@/components/ui/badge";

import type { ProjectStatus, ProjectTrafficLight, ProjectTypeRead, ProjectTypeRef } from "./types";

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
