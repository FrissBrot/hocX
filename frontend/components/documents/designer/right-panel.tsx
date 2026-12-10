"use client";

// Rechte Leiste (Design 45feb388e3e2, Zustände 02/06/07): Kopf mit Titel («Dokument» bzw. Elementtyp)
// und Pfad, darunter die Gruppen als Akkordeon, bei gewähltem Element unten die Fussaktionen.
// Eingeklappt bleibt eine 60-px-Symbolschiene: Ausklappen und Sprung zu «Dokument», «Abschnitte»,
// «Gestaltung» (klappt die Leiste auf und öffnet die Gruppe).

import { ReactNode } from "react";
import { useTranslations } from "next-intl";

import { StudioIcon, StudioIconName } from "@/components/documents/designer/studio-icons";
import type { Area, TemplateContent, TemplateNode } from "@/lib/documents/layout";
import { locate } from "@/lib/documents/layout";

/** Gruppen der Dokument-Einstellungen, die die eingeklappte Schiene direkt öffnen kann. */
export type DocumentSection = "page" | "sections" | "design";

type Translator = ReturnType<typeof useTranslations>;

export function areaLabel(t: Translator, area: Area): string {
  if (area === "body") return t("canvas.body");
  if (area === "title_page") return t("canvas.titlePage");
  if (area.endsWith(":header")) return t("canvas.header");
  if (area.endsWith(":footer")) return t("canvas.footer");
  return t("canvas.background");
}

/** Pfad eines Knotens: Bereich › übergeordnete Elemente (ohne den Knoten selbst). */
export function elementPath(content: TemplateContent, id: string, area: (area: Area) => string, label: (node: TemplateNode) => string): string {
  const location = locate(content, id);
  if (!location) return "";
  const parts: string[] = [];
  let parentId = location.parentId;
  while (parentId) {
    const parent = locate(content, parentId);
    if (!parent) break;
    parts.unshift(label(parent.node));
    parentId = parent.parentId;
  }
  return [area(location.area), ...parts].join(" › ");
}

type Props = {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  title: string;
  subtitle?: string | null;
  footer?: ReactNode;
  /** Eingeklappt: Sprung zu einer Gruppe der Dokument-Einstellungen */
  onJump: (section: DocumentSection) => void;
  children: ReactNode;
};

export function RightPanel({ open, onOpenChange, title, subtitle, footer, onJump, children }: Props) {
  const t = useTranslations("documentStudio");
  if (!open) {
    const jumps: { section: DocumentSection; label: string; icon: StudioIconName }[] = [
      { section: "page", label: t("document.title"), icon: "document" },
      { section: "sections", label: t("document.sections"), icon: "sections" },
      { section: "design", label: t("document.design"), icon: "design" },
    ];
    return (
      <aside className="studio-right studio-right-collapsed" aria-label={t("props.title")}>
        <div className="studio-rail">
          <button type="button" className="studio-rail-item studio-rail-toggle" aria-expanded={false} aria-label={t("workspace.right.expand")} title={t("workspace.right.expand")} onClick={() => onOpenChange(true)}>
            <StudioIcon name="collapseLeft" />
          </button>
          <div className="studio-rail-gap" />
          {jumps.map((item) => (
            <button key={item.section} type="button" className="studio-rail-item" title={item.label} onClick={() => onJump(item.section)}>
              <StudioIcon name={item.icon} />
              <span>{item.label}</span>
            </button>
          ))}
        </div>
      </aside>
    );
  }
  return (
    <aside className="studio-right" aria-label={t("props.title")}>
      <div className="studio-right-head">
        <div className="studio-right-title">
          <strong>{title}</strong>
          {subtitle ? <span className="muted">{subtitle}</span> : null}
        </div>
        <button type="button" className="button-ghost button-icon" aria-expanded={true} aria-label={t("workspace.right.collapse")} title={t("workspace.right.collapse")} onClick={() => onOpenChange(false)}>
          <StudioIcon name="collapseRight" />
        </button>
      </div>
      <div className="studio-right-body">{children}</div>
      {footer}
    </aside>
  );
}
