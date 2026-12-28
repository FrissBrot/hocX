"use client";

import { type ReactNode, useEffect, useRef, useState } from "react";
import type { Route } from "next";
import Link from "next/link";
import { useTranslations } from "next-intl";

import { Badge, type BadgeVariant } from "@/components/ui/badge";
import { Select } from "@/components/ui/select";
import { useConfirm } from "@/contexts/confirm-context";
import { browserApiFetch, LONG_RUNNING_TIMEOUT_MS } from "@/lib/api/client";
import { formatDate } from "@/lib/utils/format";
import type { EventFreeImportAnalysis } from "@/types/api";

/**
 * Mitglieder über den Assistenten (1.20 I8, Entscheid E5). Eine Tabelle (CSV/Excel, nie ein Bild) wird in hocX
 * gelesen und mit den Personen der Organisation abgeglichen: neu, aktualisieren, unverändert, unklar, ähnlich,
 * doppelt in der Datei, Fehler (Dubletten-Vorschau). Die Vorschau zeigt je Zeile, was geschieht, und lässt bei
 * «unklar»/«ähnlich» eine der passenden Personen wählen. «Übernehmen» ist ein normaler Aufruf der Person an
 * `POST /api/member-imports` mit ihrem Recht «Personen verwalten» (Stapel, Audit, Rückgängig 30 Tage). Kontaktfelder
 * nur mit Kontaktdaten-Recht und zweitem Faktor; die KI sieht höchstens das Spaltenprofil (Form A).
 */

export type MemberImportChange = { field: string; old: string | null; new: string | null };
export type MemberImportCandidate = {
  id: string; display_name: string; email: string | null; joined_at: string | null; managed_source: string | null;
  changes: MemberImportChange[]; skipped_managed: string[]; error_code: string | null;
};
export type MemberImportRow = {
  row_number: number; status: "new" | "update" | "unchanged" | "unclear" | "similar" | "file_duplicate" | "error";
  display_name: string; email: string | null; person_id: string | null; person_name: string | null;
  changes: MemberImportChange[]; skipped_managed: string[]; managed_source: string | null; candidates: MemberImportCandidate[];
  can_create: boolean; error_code: string | null; duplicate_of: number | null; default_action: string; actions: string[];
};
export type MemberImportColumn = { index: number; header: string; field: string | null; source: string | null; ignored: boolean };
export type MemberImportAnalysis = {
  format: string; header_row: number; columns: MemberImportColumn[]; column_map: Record<string, string>; fields: string[];
  contact_fields: string[]; may_contact: boolean; rows: MemberImportRow[]; counts: Record<MemberImportRow["status"], number>;
  total: number; ai: EventFreeImportAnalysis["ai"];
};
export type MemberImportResult = {
  batch_id: string | null; created_count: number; created: { id: string; display_name: string }[]; updated_count: number;
  unchanged_count: number; skipped_count: number; errors: number[]; managed_fields_skipped: string[];
};
type MemberImportKept = { id: string | null; display_name: string; field: string | null; reason: string };
export type MemberImportUndoPreview = {
  status: "active" | "undone" | "expired"; created_at: string; delete_count: number; restore_count: number; restore_field_count: number;
  kept_count: number; kept: MemberImportKept[]; kept_hidden_count: number;
};
export type MemberImportUndoResult = { deleted_count: number; restored_count: number; kept_count: number };

export type ColumnMap = Record<string, string>;
export type Decisions = Record<string, string>;

export type MemberImportItem =
  | { kind: "proposal"; file: File; analysis: MemberImportAnalysis; decisions: Record<string, string>; discarded?: boolean; used?: boolean; columnsChanged?: boolean }
  | { kind: "result"; result: MemberImportResult; undone?: MemberImportUndoResult };

/** Tabellen-Endungen für das Ziel «Mitglieder» (nie Bilder/PDF, E5). */
export const MEMBER_FILE_PATTERN = /\.(csv|txt|xlsx|xlsm|ods)$/i;

/** Vorschlag erstellen (Dock, Dateigrenze 10/h); `ai`: die Person hat «Mit KI deuten» für diese Datei bestätigt. */
export async function analyzeMemberImport(file: File, ai = false): Promise<MemberImportAnalysis> {
  const body = new FormData();
  body.append("file", file);
  if (ai) {
    body.append("ai", "true");
    body.append("ai_ack", "true");
  }
  return browserApiFetch<MemberImportAnalysis>("/api/assistant/import/members/analyze", { method: "POST", body, timeoutMs: LONG_RUNNING_TIMEOUT_MS });
}

/** Vorschau mit geänderter Spaltenzuordnung (ohne KI, zählt nicht auf die Dateigrenze). */
export async function previewMemberImport(file: File, columnMap: ColumnMap): Promise<MemberImportAnalysis> {
  const body = new FormData();
  body.append("file", file);
  body.append("column_map", JSON.stringify(columnMap));
  return browserApiFetch<MemberImportAnalysis>("/api/member-imports/preview", { method: "POST", body, timeoutMs: LONG_RUNNING_TIMEOUT_MS });
}

/** «Übernehmen»: normaler Aufruf der Person mit Datei, Zuordnung und Entscheiden je Zeile. */
export async function applyMemberImport(file: File, columnMap: ColumnMap, decisions: Decisions): Promise<MemberImportResult> {
  const body = new FormData();
  body.append("file", file);
  body.append("column_map", JSON.stringify(columnMap));
  body.append("decisions", JSON.stringify(decisions));
  body.append("source", "assistant");
  return browserApiFetch<MemberImportResult>("/api/member-imports", { method: "POST", body, timeoutMs: LONG_RUNNING_TIMEOUT_MS });
}

const STATUS_VARIANT: Record<MemberImportRow["status"], BadgeVariant> = {
  new: "success", update: "info", unchanged: "neutral", unclear: "warning", similar: "warning", file_duplicate: "neutral", error: "danger",
};

/** Wirksamer Entscheid je Zeile (Wahl der Person, sonst Vorgabe von hocX). */
export function effectiveAction(row: MemberImportRow, decisions: Record<string, string>): string {
  const chosen = decisions[String(row.row_number)];
  return chosen && row.actions.includes(chosen) ? chosen : row.default_action;
}

function summary(analysis: MemberImportAnalysis, decisions: Record<string, string>) {
  let create = 0;
  let update = 0;
  let skip = 0;
  for (const row of analysis.rows) {
    if (row.status === "unchanged") continue;
    const action = effectiveAction(row, decisions);
    if (action === "create") create += 1;
    else if (action === "update" || action.startsWith("match:")) update += 1;
    else skip += 1;
  }
  return { create, update, skip, errors: analysis.counts.error ?? 0 };
}

/** Vorschlagskarte (wie Brief 104): Zahlen von hocX, Spalten, Hinweis Kontaktfelder, KI-Angebot. */
export function MemberProposalCard({
  item, name, onOpen, onDiscard, aiNotice,
}: {
  item: Extract<MemberImportItem, { kind: "proposal" }>;
  name: string;
  onOpen: () => void;
  onDiscard: () => void;
  aiNotice?: ReactNode;
}) {
  const t = useTranslations("memberImport");
  const { analysis } = item;
  const tiles = [
    ["recognized", analysis.total],
    ["new", analysis.counts.new ?? 0],
    ["update", analysis.counts.update ?? 0],
    ["check", (analysis.counts.unclear ?? 0) + (analysis.counts.similar ?? 0)],
  ] as const;
  const mapped = analysis.columns.filter((column) => column.field && !column.ignored);
  const ignored = analysis.columns.filter((column) => column.ignored);
  return (
    <section className="assistant-import-card" aria-label={t("proposal.title")}>
      <div className="assistant-card-head">
        <strong>{t("proposal.title")}</strong>
        {analysis.ai?.used ? <Badge variant="info">{t("proposal.withAi")}</Badge> : <Badge variant="neutral">{t("proposal.local")}</Badge>}
      </div>
      <p className="muted assistant-small">{name}</p>
      <dl className="assistant-import-tiles">
        {tiles.map(([key, value]) => (
          <div key={key} className={`assistant-import-tile${key === "check" && value ? " assistant-import-tile-warning" : ""}`}>
            <dt>{t(`proposal.tiles.${key}`)}</dt>
            <dd className="num">{value}</dd>
          </div>
        ))}
      </dl>
      {mapped.length || ignored.length || analysis.counts.error ? (
        <div className="assistant-import-assumptions">
          <span className="assistant-label">{t("proposal.assumptions")}</span>
          <ul>
            {mapped.slice(0, 4).map((column) => (
              <li key={column.index}>
                {t(column.source === "ai" ? "proposal.columnAi" : "proposal.column", { header: column.header, field: t(`fields.${column.field}`) })}
              </li>
            ))}
            {ignored.length ? <li>{t("proposal.contactIgnored", { count: ignored.length })}</li> : null}
            {analysis.counts.error ? <li>{t("proposal.errors", { count: analysis.counts.error })}</li> : null}
          </ul>
        </div>
      ) : null}
      {analysis.total === 0 ? <p className="assistant-message-text">{t("proposal.none")}</p> : null}
      {!item.discarded && !item.used ? aiNotice : null}
      <p className="muted assistant-small">{t("proposal.nothingCreated")}</p>
      {item.discarded || item.used ? (
        <p className="muted assistant-small">{item.used ? t("proposal.used") : t("proposal.discarded")}</p>
      ) : (
        <div className="assistant-import-actions">
          <button type="button" className="button-ghost" onClick={onDiscard}>{t("proposal.discard")}</button>
          <button type="button" className="button-primary" onClick={onOpen} disabled={analysis.total === 0}>{t("proposal.open")}</button>
        </div>
      )}
    </section>
  );
}

function ChangeList({ changes, fieldLabel }: { changes: MemberImportChange[]; fieldLabel: (field: string) => string }) {
  const t = useTranslations("memberImport");
  if (!changes.length) return null;
  return (
    <ul className="assistant-member-changes">
      {changes.map((change) => (
        <li key={change.field}>
          <span className="muted">{fieldLabel(change.field)}:</span>{" "}
          {change.old ? <><span className="assistant-member-old">{change.old}</span> → </> : null}
          <span>{change.new ?? t("preview.empty")}</span>
        </li>
      ))}
    </ul>
  );
}

/** Eine Zeile der Vorschau: Status, was geschieht, Wahl bei «unklar»/«ähnlich». */
function MemberRow({ row, decision, onDecide }: { row: MemberImportRow; decision: string; onDecide: (value: string) => void }) {
  const t = useTranslations("memberImport");
  const fieldLabel = (field: string) => t(`fields.${field}`);
  const chosen = decision.startsWith("match:") ? row.candidates.find((candidate) => `match:${candidate.id}` === decision) : undefined;
  const changes = row.status === "unclear" || row.status === "similar" ? (chosen?.changes ?? []) : row.changes;
  const managed = row.managed_source ?? chosen?.managed_source ?? null;
  const skipped = row.status === "unclear" || row.status === "similar" ? (chosen?.skipped_managed ?? []) : row.skipped_managed;
  return (
    <li className="assistant-member-row">
      <div className="assistant-card-head">
        <strong>{row.display_name || t("preview.noName")}</strong>
        <Badge variant={STATUS_VARIANT[row.status]}>{t(`status.${row.status}`)}</Badge>
      </div>
      <p className="muted assistant-small">
        {t("preview.row", { row: row.row_number })}
        {row.email ? ` · ${row.email}` : ""}
        {row.person_name && row.person_name !== row.display_name ? ` · ${t("preview.matched", { name: row.person_name })}` : ""}
      </p>
      {row.status === "error" && row.error_code ? <p className="assistant-small">{t(`errors.${row.error_code}`)}</p> : null}
      {row.status === "file_duplicate" && row.duplicate_of ? <p className="assistant-small">{t("preview.duplicateOf", { row: row.duplicate_of })}</p> : null}
      {row.status === "unclear" || row.status === "similar" ? (
        <>
          <p className="assistant-small">{t(row.status === "unclear" ? "preview.unclearHint" : "preview.similarHint")}</p>
          <label className="field-stack">
            <span className="field-label">{t("preview.decision")}</span>
            <Select value={decision} onChange={(event) => onDecide(event.target.value)}>
              {row.actions.map((action) => {
                const candidate = action.startsWith("match:") ? row.candidates.find((entry) => `match:${entry.id}` === action) : undefined;
                return (
                  <option key={action} value={action}>
                    {candidate
                      ? t("preview.matchWith", { name: candidate.display_name, detail: candidate.email ?? (candidate.joined_at ? formatDate(candidate.joined_at) : "") })
                      : t(`actions.${action}`)}
                  </option>
                );
              })}
            </Select>
          </label>
        </>
      ) : null}
      {row.status === "new" || row.status === "update" ? (
        <label className="assistant-member-toggle">
          <input type="checkbox" checked={decision !== "skip"} onChange={(event) => onDecide(event.target.checked ? row.default_action : "skip")} />
          <span>{t(row.status === "new" ? "actions.create" : "actions.update")}</span>
        </label>
      ) : null}
      {decision !== "skip" || row.status === "unchanged" ? <ChangeList changes={changes} fieldLabel={fieldLabel} /> : null}
      {managed && skipped.length ? (
        <p className="muted assistant-small">{t("preview.managed", { source: managed, fields: skipped.map(fieldLabel).join(", ") })}</p>
      ) : null}
    </li>
  );
}

/** Vorschau im Dock (wie Brief 105/108): Spaltenzuordnung, Zeilen mit Status und Entscheid, fester Fuss. */
export function MemberPreviewView({
  item, loading, committing, onColumns, onDecide, onBack, onImport,
}: {
  item: Extract<MemberImportItem, { kind: "proposal" }>;
  loading: boolean;
  committing: boolean;
  onColumns: (columnMap: Record<string, string>) => void;
  onDecide: (row: number, value: string) => void;
  onBack: () => void;
  onImport: () => void;
}) {
  const t = useTranslations("memberImport");
  const titleRef = useRef<HTMLHeadingElement | null>(null);
  const [showUnchanged, setShowUnchanged] = useState(false);
  const { analysis, decisions } = item;
  const counted = summary(analysis, decisions);
  useEffect(() => {
    titleRef.current?.focus();
  }, []);
  function changeColumn(header: string, field: string) {
    const next: Record<string, string> = {};
    for (const [name, mapped] of Object.entries(analysis.column_map)) {
      if (mapped !== header && name !== field) next[name] = mapped;
    }
    if (field) next[field] = header;
    onColumns(next);
  }
  const rows = analysis.rows.filter((row) => showUnchanged || row.status !== "unchanged");
  return (
    <section className="assistant-import-preview" aria-labelledby="assistant-member-preview-title">
      <div className="assistant-import-preview-scroll">
        <h3 id="assistant-member-preview-title" className="assistant-history-title" ref={titleRef} tabIndex={-1}>{t("preview.title")}</h3>
        <details className="assistant-member-columns">
          <summary>{t("preview.columns", { count: analysis.columns.filter((column) => column.field).length })}</summary>
          <div className="assistant-member-column-grid">
            {analysis.columns.map((column) => (
              <label key={column.index} className="field-stack">
                <span className="field-label">{column.header}</span>
                <Select value={column.field ?? ""} disabled={loading} onChange={(event) => changeColumn(column.header, event.target.value)}>
                  <option value="">{t("preview.notMapped")}</option>
                  {analysis.fields.map((field) => (
                    <option key={field} value={field} disabled={!analysis.may_contact && analysis.contact_fields.includes(field)}>{t(`fields.${field}`)}</option>
                  ))}
                </Select>
              </label>
            ))}
          </div>
        </details>
        {analysis.columns.some((column) => column.ignored) ? <p className="assistant-note">{t("preview.contactIgnored")}</p> : null}
        {analysis.counts.unchanged ? (
          <label className="assistant-member-toggle">
            <input type="checkbox" checked={showUnchanged} onChange={(event) => setShowUnchanged(event.target.checked)} />
            <span>{t("preview.showUnchanged", { count: analysis.counts.unchanged })}</span>
          </label>
        ) : null}
        <ul className="assistant-member-rows">
          {rows.map((row) => (
            <MemberRow key={row.row_number} row={row} decision={effectiveAction(row, decisions)} onDecide={(value) => onDecide(row.row_number, value)} />
          ))}
        </ul>
      </div>
      <div className="assistant-import-preview-foot">
        <span className="muted assistant-small" aria-live="polite">{t("preview.summary", counted)}</span>
        <div className="assistant-import-actions">
          <button type="button" className="button-ghost" onClick={onBack}>{t("preview.back")}</button>
          <button type="button" className="button-primary" disabled={committing || loading || counted.create + counted.update === 0} onClick={onImport}>
            {committing ? t("preview.importing") : t("preview.import", { count: counted.create + counted.update })}
          </button>
        </div>
      </div>
    </section>
  );
}

/** Rückfrage vor dem Übernehmen (Teilimport nur nach ausdrücklicher Wahl): was angelegt, aktualisiert, ausgelassen wird. */
export function useMemberImportConfirm() {
  const t = useTranslations("memberImport");
  const confirm = useConfirm();
  return (analysis: MemberImportAnalysis, decisions: Record<string, string>) => {
    const counted = summary(analysis, decisions);
    return confirm({ title: t("confirm.title"), message: t("confirm.message", counted), confirmLabel: t("confirm.action") });
  };
}

/** Ergebnis (wie Brief 106): Zahlen, Link zur Personenliste, «Rückgängig». */
export function MemberResultCard({ item, onUndo, onClose }: { item: Extract<MemberImportItem, { kind: "result" }>; onUndo: () => void; onClose: () => void }) {
  const t = useTranslations("memberImport");
  const { result } = item;
  return (
    <section className="assistant-import-card assistant-import-result" aria-label={t("result.title", { created: result.created_count, updated: result.updated_count })}>
      <div className="assistant-card-head">
        <Badge variant="success" dot>{t("result.title", { created: result.created_count, updated: result.updated_count })}</Badge>
      </div>
      {result.created.length ? (
        <ul className="assistant-import-sample">
          {result.created.map((person) => <li key={person.id}><span>{person.display_name}</span></li>)}
        </ul>
      ) : null}
      {result.skipped_count || result.errors.length ? (
        <p className="muted assistant-small">{t("result.skipped", { count: result.skipped_count + result.errors.length })}</p>
      ) : null}
      {item.undone ? (
        <p className="muted assistant-small">{t("result.undone", { deleted: item.undone.deleted_count, restored: item.undone.restored_count, kept: item.undone.kept_count })}</p>
      ) : (
        <div className="assistant-import-actions">
          <Link href={"/participants" as Route} className="button-secondary" onClick={onClose}>{t("result.showAll")}</Link>
          {result.batch_id ? <button type="button" className="button-ghost" onClick={onUndo}>{t("result.undo")}</button> : null}
        </div>
      )}
    </section>
  );
}

/** Text der Rückfrage «Rückgängig» aus dem Vorausblick. */
export function undoMessage(t: ReturnType<typeof useTranslations>, plan: MemberImportUndoPreview): string {
  const parts = [t("undo.deletes", { count: plan.delete_count }), t("undo.restores", { count: plan.restore_count })];
  if (plan.kept_count) {
    parts.push(t("undo.kept", { count: plan.kept_count }) + " " + plan.kept.map((kept) => (
      kept.field ? `${kept.display_name} (${t(`fields.${kept.field}`)}, ${t(`undo.reason.${kept.reason}`)})` : `${kept.display_name} (${t(`undo.reason.${kept.reason}`)})`
    )).join(", "));
  }
  return parts.join(" ");
}

/** Rückgängig aus dem Dock: zeigt vorher, was gelöscht bzw. zurückgesetzt wird und was bleibt (useConfirm, danger). */
export function useMemberImportUndo() {
  const t = useTranslations("memberImport");
  const confirm = useConfirm();
  return async (batchId: string): Promise<MemberImportUndoResult | null> => {
    const plan = await browserApiFetch<MemberImportUndoPreview>(`/api/member-imports/${encodeURIComponent(batchId)}/undo-preview`);
    if (plan.status !== "active") return null;
    const ok = await confirm({ title: t("undo.title"), message: undoMessage(t, plan), confirmLabel: t("undo.action"), tone: "danger" });
    if (!ok) return null;
    return browserApiFetch<MemberImportUndoResult>(`/api/member-imports/${encodeURIComponent(batchId)}/undo`, { method: "POST" });
  };
}
