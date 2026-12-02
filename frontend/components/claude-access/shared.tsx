"use client";

import { useId } from "react";
import { useTranslations } from "next-intl";

import { Badge, type BadgeVariant } from "@/components/ui/badge";
import { StatusBanner } from "@/components/ui/status-banner";
import type { ClaudeArea, ClaudeConfigSummary, ClaudeEffectiveStatus, ClaudeRestrictionReason } from "@/lib/claude-access/types";
import { formatDate } from "@/lib/utils/format";

// Gemeinsame Kleinteile des Claude-Zugriffs (Verein, Person, Zustimmung, Admin).

/**
 * Schalter (Checkbox mit role="switch"), Optik wie die Freigabe-Optionen (globals.css). `note`: ein
 * zweiter Hilfesatz, der unabhängig vom Zustand stehen bleibt (z. B. Grenzen der Namensmaskierung).
 */
export function ClaudeSwitch({
  checked,
  onChange,
  label,
  help,
  note,
  disabled,
}: {
  checked: boolean;
  onChange: (value: boolean) => void;
  label: string;
  help?: string;
  note?: string;
  disabled?: boolean;
}) {
  const helpId = useId();
  const noteId = useId();
  const describedBy = [help ? helpId : null, note ? noteId : null].filter(Boolean).join(" ");
  return (
    <label className="share-metadata-option claude-switch">
      <input
        type="checkbox"
        role="switch"
        checked={checked}
        disabled={disabled}
        aria-describedby={describedBy || undefined}
        onChange={(event) => onChange(event.target.checked)}
      />
      <span className="album-picker-switch-track" aria-hidden="true" />
      <span className="share-metadata-text">
        <span>{label}</span>
        {help ? <span id={helpId} className="field-help">{help}</span> : null}
        {note ? <span id={noteId} className="field-help">{note}</span> : null}
      </span>
    </label>
  );
}

const STATUS_VARIANT: Record<ClaudeEffectiveStatus, BadgeVariant> = {
  pending: "info",
  pending_expired: "warning",
  active: "success",
  limited: "warning",
  revoked: "neutral",
  expired: "neutral",
};

/** Status-Badge nach dem berechneten Zustand (`effective_status`). */
export function ConnectionStatusBadge({ status }: { status: ClaudeEffectiveStatus }) {
  const t = useTranslations("claudeAccess");
  return <Badge variant={STATUS_VARIANT[status]} dot>{t(`status.${status}`)}</Badge>;
}

/** Warum eine aktive Verbindung gerade eingeschränkt ist (`restriction_reasons`), in Worten. */
export function RestrictionHint({ reasons, audience }: { reasons: ClaudeRestrictionReason[]; audience: "user" | "tenant" }) {
  const t = useTranslations("claudeAccess.restrictions");
  if (reasons.length === 0) return null;
  const text = reasons.map((reason) => (t.has(`${audience}.${reason}`) ? t(`${audience}.${reason}`) : t(`${audience}.other`))).join(" ");
  return <StatusBanner tone="warning" message={text} />;
}

export function AreaList({ areas }: { areas: ClaudeArea[] }) {
  const t = useTranslations("claudeAccess");
  if (areas.length === 0) return <span className="muted">{t("summary.noAreas")}</span>;
  return (
    <span className="claude-area-list">
      {areas.map((area) => (
        <Badge key={area} variant="neutral">{t(`areas.${area}`)}</Badge>
      ))}
    </span>
  );
}

function rangeText(t: ReturnType<typeof useTranslations>, from: string | null, to: string | null): string | null {
  if (from && to) return t("summary.range", { from: formatDate(from), to: formatDate(to) });
  if (from) return t("summary.from", { from: formatDate(from) });
  if (to) return t("summary.to", { to: formatDate(to) });
  return null;
}

/** Labels der Foto-Quellen (Codes aus dem Backend, unbekannte bleiben als Code stehen). */
export function useSourceLabel() {
  const t = useTranslations("claudeAccess");
  return (code: string) => (t.has(`sources.${code}`) ? t(`sources.${code}`) : code);
}

/** Filter einer Verbindung in Worten, je Bereich eine Liste. Keine Objekt-IDs (Entscheid 4). */
export function ConfigSummaryList({ summary, compact = false }: { summary: ClaudeConfigSummary; compact?: boolean }) {
  const t = useTranslations("claudeAccess");
  const sourceLabel = useSourceLabel();
  const blocks: Array<{ area: ClaudeArea; lines: string[] }> = [];
  // Quelle «Abgabebox» liefert nur Dateien der unter «Abgaben» gewählten Abgaben (1.10.2)
  const submissionNames = summary.submissions?.assignments ?? [];
  const submissionSourceLine = (sources: string[]) => {
    if (!sources.includes("submission_upload")) return null;
    return submissionNames.length > 0
      ? t("filters.submissionSource", { names: submissionNames.join(", ") })
      : t("filters.submissionSourceNone");
  };
  if (summary.protocols) {
    const p = summary.protocols;
    const lines = [t("summary.onlyFinal")];
    lines.push(p.templates.length > 0 ? t("summary.templates", { names: p.templates.join(", ") }) : t("summary.allTemplates"));
    const range = rangeText(t, p.date_from, p.date_to);
    if (range) lines.push(range);
    lines.push(p.mask_names ? t("summary.masked") : t("summary.unmasked"));
    blocks.push({ area: "protocols", lines });
  }
  if (summary.photos) {
    const f = summary.photos;
    const lines: string[] = [];
    if (f.albums.length > 0) lines.push(t("summary.albums", { names: f.albums.join(", ") }));
    if (f.sources.length > 0) lines.push(t("summary.sources", { names: f.sources.map(sourceLabel).join(", ") }));
    const photoSubmissionLine = submissionSourceLine(f.sources);
    if (photoSubmissionLine) lines.push(photoSubmissionLine);
    if (f.tags_any.length > 0) lines.push(t("summary.tags", { names: f.tags_any.join(", ") }));
    const range = rangeText(t, f.date_from, f.date_to);
    if (range) lines.push(range);
    if (f.selected_photo_count > 0) lines.push(t("summary.photoCount", { count: f.selected_photo_count }));
    if (f.albums.length === 0 && f.selected_photo_count === 0 && f.sources.length === 0 && f.tags_any.length === 0 && !f.date_from && !f.date_to) {
      lines.unshift(t("summary.allPhotos"));
    }
    lines.push(f.allow_originals ? t("summary.originals") : t("summary.previewOnly"));
    lines.push(f.exclude_cloud_imports === false ? t("summary.cloudReleased") : t("summary.cloudBlocked"));
    blocks.push({ area: "photos", lines });
  }
  if (summary.files) {
    const d = summary.files;
    const lines = [t("summary.textOnly")];
    if (d.selected_file_count > 0) lines.push(t("summary.fileCount", { count: d.selected_file_count }));
    lines.push(t("summary.sources", { names: d.sources.map(sourceLabel).join(", ") }));
    const fileSubmissionLine = submissionSourceLine(d.sources);
    if (fileSubmissionLine) lines.push(fileSubmissionLine);
    if (d.tags_any.length > 0) lines.push(t("summary.tags", { names: d.tags_any.join(", ") }));
    const range = rangeText(t, d.date_from, d.date_to);
    if (range) lines.push(range);
    lines.push(d.exclude_cloud_imports === false ? t("summary.cloudReleased") : t("summary.cloudBlocked"));
    lines.push(d.mask_names ? t("summary.masked") : t("summary.unmasked"));
    blocks.push({ area: "files", lines });
  }
  if (summary.submissions) {
    const a = summary.submissions;
    const lines = [a.assignments.length > 0 ? t("summary.assignments", { names: a.assignments.join(", ") }) : t("summary.noAssignments")];
    lines.push(a.mask_names ? t("summary.masked") : t("summary.unmasked"));
    blocks.push({ area: "submissions", lines });
  }
  if (summary.todos) {
    const p = summary.todos;
    const lines = [p.only_open ? t("summary.onlyOpen") : t("summary.allTodos"), t("summary.noFines")];
    if (p.only_mine) lines.push(t("summary.onlyMine"));
    if (p.tags_any.length > 0) lines.push(t("summary.tags", { names: p.tags_any.join(", ") }));
    lines.push(p.mask_names ? t("summary.masked") : t("summary.unmasked"));
    blocks.push({ area: "todos", lines });
  }
  if (summary.events) {
    const e = summary.events;
    const lines = [t("summary.noPeopleLists")];
    const range = rangeText(t, e.date_from, e.date_to);
    if (range) lines.push(range);
    if (e.tags_any.length > 0) lines.push(t("summary.tags", { names: e.tags_any.join(", ") }));
    lines.push(e.mask_names ? t("summary.masked") : t("summary.unmasked"));
    blocks.push({ area: "events", lines });
  }
  if (blocks.length === 0) return <p className="muted">{t("summary.noAreas")}</p>;
  return (
    <dl className={compact ? "claude-summary claude-summary-compact" : "claude-summary"}>
      {blocks.map((block) => (
        <div key={block.area} className="claude-summary-area">
          <dt>{t(`areas.${block.area}`)}</dt>
          <dd>
            <ul className="claude-summary-lines">
              {block.lines.map((line) => (
                <li key={line}>{line}</li>
              ))}
            </ul>
          </dd>
        </div>
      ))}
    </dl>
  );
}
