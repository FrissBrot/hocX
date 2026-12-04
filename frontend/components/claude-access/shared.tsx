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
  locked,
}: {
  checked: boolean;
  onChange: (value: boolean) => void;
  label: string;
  help?: string;
  note?: string;
  disabled?: boolean;
  /** Vorgabe der Organisation (z. B. «Immer»/«Aus»): statt des Schalters ein Schloss mit diesem Wort */
  locked?: string;
}) {
  const helpId = useId();
  const noteId = useId();
  const describedBy = [help ? helpId : null, note ? noteId : null].filter(Boolean).join(" ");
  if (locked) {
    return (
      <div className="claude-switch claude-switch-locked">
        <span className="share-metadata-text">
          <span>{label}</span>
          {help ? <span className="field-help">{help}</span> : null}
          {note ? <span className="field-help">{note}</span> : null}
        </span>
        <span className="claude-switch-lock">
          <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.75" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
            <path d="M6 11h12v9H6zM8.5 11V8a3.5 3.5 0 017 0v3" />
          </svg>
          {locked}
        </span>
      </div>
    );
  }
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

export type SummaryBlock = { area: ClaudeArea; lines: string[] };

/**
 * Filter einer Verbindung in Worten, je Bereich eine Liste von Zeilen (Zusammenfassung im
 * Assistenten, Zustimmung, Verein). Keine Objekt-IDs (Entscheid 4).
 */
export function useSummaryBlocks(): (summary: ClaudeConfigSummary) => SummaryBlock[] {
  const t = useTranslations("claudeAccess");
  const sourceLabel = useSourceLabel();
  return (summary) => {
    const blocks: Array<{ area: ClaudeArea; lines: string[] }> = [];
    // Quelle «Abgabebox» liefert nur Dateien der unter «Abgaben» gewählten Abgaben (1.10.2)
    const submissionNames = summary.submissions?.assignments ?? [];
    // Admin-Sicht fremder Verbindungen: Namen ohne eigenes Leserecht kommen nur als Anzahl (B-7)
    const hiddenSubmissions = summary.submissions?.hidden_assignments ?? 0;
    const submissionSourceLine = (sources: string[]) => {
      if (!sources.includes("submission_upload")) return null;
      if (submissionNames.length > 0) return t("filters.submissionSource", { names: submissionNames.join(", ") });
      return hiddenSubmissions > 0 ? t("filters.submissionSourceHidden", { count: hiddenSubmissions }) : t("filters.submissionSourceNone");
    };
    if (summary.protocols) {
      const p = summary.protocols;
      const lines = [t("summary.onlyFinal")];
      // 1.11: nur ausdrücklich «alle» heisst alle; ohne Auswahl gibt der Bereich nichts frei
      const hiddenTemplates = p.hidden_templates ?? 0;
      if (p.all_templates) lines.push(t("summary.allTemplates"));
      else {
        if (p.templates.length > 0) lines.push(t("summary.templates", { names: p.templates.join(", ") }));
        if (hiddenTemplates > 0) lines.push(t("summary.hiddenTemplates", { count: hiddenTemplates }));
        if (p.templates.length === 0 && hiddenTemplates === 0) lines.push(t("summary.nothingReleased"));
      }
      const range = rangeText(t, p.date_from, p.date_to);
      if (range) lines.push(range);
      lines.push(p.mask_names ? t("summary.masked") : t("summary.unmasked"));
      blocks.push({ area: "protocols", lines });
    }
    if (summary.photos) {
      const f = summary.photos;
      const lines: string[] = [];
      if (f.all_photos) lines.push(t("summary.allPhotos"));
      const hiddenAlbums = f.hidden_albums ?? 0;
      if (!f.all_photos && f.albums.length > 0) lines.push(t("summary.albums", { names: f.albums.join(", ") }));
      if (!f.all_photos && hiddenAlbums > 0) lines.push(t("summary.hiddenAlbums", { count: hiddenAlbums }));
      if (f.sources.length > 0) lines.push(t("summary.sources", { names: f.sources.map(sourceLabel).join(", ") }));
      const photoSubmissionLine = submissionSourceLine(f.sources);
      if (photoSubmissionLine) lines.push(photoSubmissionLine);
      if (f.tags_any.length > 0) lines.push(t("summary.tags", { names: f.tags_any.join(", ") }));
      const range = rangeText(t, f.date_from, f.date_to);
      if (range) lines.push(range);
      if (!f.all_photos && f.selected_photo_count > 0) lines.push(t("summary.photoCount", { count: f.selected_photo_count }));
      if (!f.all_photos && f.albums.length === 0 && hiddenAlbums === 0 && f.selected_photo_count === 0) lines.unshift(t("summary.nothingReleased"));
      lines.push(f.allow_originals ? t("summary.originals") : t("summary.previewOnly"));
      lines.push(f.exclude_cloud_imports === false ? t("summary.cloudReleased") : t("summary.cloudBlocked"));
      blocks.push({ area: "photos", lines });
    }
    if (summary.files) {
      const d = summary.files;
      const lines = [t("summary.textOnly")];
      if (d.all_files) lines.push(t("summary.allFiles"));
      else if (d.selected_file_count > 0) lines.push(t("summary.fileCount", { count: d.selected_file_count }));
      else lines.push(t("summary.nothingReleased"));
      lines.push(d.sources.length > 0 ? t("summary.sources", { names: d.sources.map(sourceLabel).join(", ") }) : t("summary.defaultFileSources"));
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
      const lines: string[] = [];
      if (a.assignments.length > 0) lines.push(t("summary.assignments", { names: a.assignments.join(", ") }));
      if (hiddenSubmissions > 0) lines.push(t("summary.hiddenAssignments", { count: hiddenSubmissions }));
      if (lines.length === 0) lines.push(t("summary.noAssignments"));
      lines.push(a.mask_names ? t("summary.masked") : t("summary.unmasked"));
      blocks.push({ area: "submissions", lines });
    }
    if (summary.todos) {
      const p = summary.todos;
      const lines = [p.only_open ? t("summary.onlyOpen") : t("summary.allTodos"), t("summary.noFines")];
      if (p.all_todos) lines.unshift(t("summary.allTodosRelease"));
      if (p.only_mine) lines.push(t("summary.onlyMine"));
      if (p.tags_any.length > 0) lines.push(t("summary.tags", { names: p.tags_any.join(", ") }));
      if (!p.all_todos && !p.only_mine && p.tags_any.length === 0) lines.unshift(t("summary.nothingReleased"));
      lines.push(p.mask_names ? t("summary.masked") : t("summary.unmasked"));
      blocks.push({ area: "todos", lines });
    }
    if (summary.events) {
      const e = summary.events;
      const lines = [t("summary.noPeopleLists")];
      if (e.all_events) lines.unshift(t("summary.allEvents"));
      else if (e.tags_any.length > 0) lines.unshift(t("summary.tags", { names: e.tags_any.join(", ") }));
      else lines.unshift(t("summary.nothingReleased"));
      const range = rangeText(t, e.date_from, e.date_to);
      if (range) lines.push(range);
      lines.push(e.mask_names ? t("summary.masked") : t("summary.unmasked"));
      blocks.push({ area: "events", lines });
    }
    return blocks;
  };
}

/** Filter einer Verbindung in Worten, je Bereich eine Liste. Keine Objekt-IDs (Entscheid 4). */
export function ConfigSummaryList({ summary, compact = false }: { summary: ClaudeConfigSummary; compact?: boolean }) {
  const t = useTranslations("claudeAccess");
  const blocks = useSummaryBlocks()(summary);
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
