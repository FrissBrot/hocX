"use client";

import { useRef, useState } from "react";
import { useTranslations } from "next-intl";

import { ProjectLinkFieldView, projectLinkLabel, useItemProject } from "@/components/projects/project-link-field";
import { ActionIcon } from "@/components/ui/action-icons";
import { NavIcon } from "@/components/ui/nav-icons";
import { Popover } from "@/components/ui/popover";

/**
 * Feld «Projekt» im Protokoll-Kopf (1.19, Brief 67): Chip wie der Lesekreis, ein Klick öffnet das gemeinsame Feld
 * «Projekt» im Popover. Ohne Projekt-Recht/Feature (403) erscheint nichts; gehört das Protokoll zu einem Projekt, das
 * die Person nicht sieht, zeigt der Chip nur «anderes Projekt» (nur für Bearbeitende, wie das Feld).
 */
export function ProtocolProjectChip({ protocolId, readOnly }: { protocolId: string; readOnly: boolean }) {
  const t = useTranslations("common.projectField");
  const controller = useItemProject("protocol", protocolId);
  const [open, setOpen] = useState(false);
  const anchorRef = useRef<HTMLButtonElement | null>(null);
  const { state } = controller;
  if (!state) return null;
  // Nur lesend ohne Projekt: kein leerer Chip
  if (readOnly && !state.project && !state.hidden) return null;
  const name = state.hidden ? t("hidden") : state.project ? projectLinkLabel(state.project) : t("none");

  return (
    <>
      <button
        ref={anchorRef}
        type="button"
        className="protocol-header-chip protocol-reading-circle-chip protocol-project-chip"
        aria-haspopup="dialog"
        aria-expanded={open}
        aria-label={t("chip", { name })}
        data-help-id="protocols.project"
        onClick={() => setOpen((value) => !value)}
      >
        <NavIcon name="projects" width={14} height={14} />
        <span className="protocol-project-chip-name">{name}</span>
        <ActionIcon name="chevronDown" width={13} height={13} />
      </button>
      <Popover open={open} onOpenChange={setOpen} anchorRef={anchorRef} role="dialog" label={t("label")} className="protocol-reading-circle-popover">
        <div className="grid">
          <ProjectLinkFieldView controller={controller} readOnly={readOnly} />
          <p className="field-help">{t("protocolHint")}</p>
        </div>
      </Popover>
    </>
  );
}
