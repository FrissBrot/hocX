"use client";

import { useEffect, useState } from "react";
import type { Route } from "next";
import Link from "next/link";
import { useTranslations } from "next-intl";

import { ImportAiNotice } from "@/components/assistant/assistant-import";
import { Badge } from "@/components/ui/badge";
import { Modal } from "@/components/ui/modal";
import { SearchInput } from "@/components/ui/search-input";
import { useConfirm } from "@/contexts/confirm-context";
import { browserApiFetch, LONG_RUNNING_TIMEOUT_MS } from "@/lib/api/client";
import type { ListFromFilePreview, ListImportSource, ListImportUndoPreview, ListImportUndoResult } from "@/lib/lists/list-import";
import { formatDate } from "@/lib/utils/format";
import type { EventFreeImportAnalysis, FileOverviewItem, StructuredListValueType } from "@/types/api";

/**
 * Listen über den Assistenten (1.20 I7, Entscheid E6): Tabelle (Gerät oder «Dateien»), Foto (lokale Texterkennung) oder
 * eingefügter Text → Vorschlagskarte «Neue Liste» → der normale Dialog «Neue Liste aus Datei» (bzw. «Einträge
 * ergänzen») mit dem Recht der Person. Die KI sieht höchstens das Spaltenprofil; Listen mit Personenspalten deutet hocX
 * nur selbst. Nichts davon im Verlauf; Rückgängig über den Import-Stapel.
 */

export type ListImportInput =
  | { kind: "file"; file: File }
  | { kind: "text"; text: string }
  | { kind: "stored"; id: string; name: string };

export type AssistantListAnalysis = {
  preview: ListFromFilePreview;
  rows: string[][] | null;
  source: "file" | "stored_file" | "rows";
  name: string;
  ai: (NonNullable<EventFreeImportAnalysis["ai"]> & { types?: Record<string, string> }) | null;
};

export type ListImportItem =
  | { kind: "proposal"; input: ListImportInput; analysis: AssistantListAnalysis; discarded?: boolean; used?: boolean }
  | { kind: "result"; listId: string; listName: string; batchId: string | null; created: number; appended: boolean; undone?: ListImportUndoResult };

export async function analyzeListImport(input: ListImportInput, ai = false): Promise<AssistantListAnalysis> {
  const body = new FormData();
  if (input.kind === "file") body.append("file", input.file);
  else if (input.kind === "stored") body.append("stored_file_id", input.id);
  else body.append("text", input.text);
  if (ai) {
    body.append("ai", "true");
    body.append("ai_ack", "true");
  }
  return browserApiFetch<AssistantListAnalysis>("/api/assistant/import/list/analyze", { method: "POST", body, timeoutMs: LONG_RUNNING_TIMEOUT_MS });
}

/** Quelle für den Dialog: Foto/Text als erkannte Zeilen, Tabelle als dieselbe Datei, «Dateien» über die ID. */
export function listSource(item: Extract<ListImportItem, { kind: "proposal" }>): ListImportSource {
  const { input, analysis } = item;
  if (input.kind === "stored") return { kind: "stored", id: input.id, name: input.name };
  if (analysis.source === "rows" || input.kind === "text") return { kind: "rows", rows: analysis.rows ?? [], name: input.kind === "file" ? input.file.name : "" };
  return { kind: "upload", file: input.file };
}

/** Typen der KI-Deutung (Spaltenindex → Typ) als Spalten-IDs der Vorschau («c<index>»). */
export function aiTypes(analysis: AssistantListAnalysis): Record<string, StructuredListValueType> | null {
  const types = analysis.ai?.used ? analysis.ai.types ?? {} : {};
  const entries = Object.entries(types).filter(([, type]) => type !== "ignore");
  return entries.length ? Object.fromEntries(entries.map(([index, type]) => [`c${index}`, type as StructuredListValueType])) : null;
}

function inputName(input: ListImportInput, t: (key: string) => string): string {
  return input.kind === "file" ? input.file.name : input.kind === "stored" ? input.name : t("textChip");
}

/** Vorschlagskarte «Neue Liste» (Kennzahlen von hocX, Spalten mit Typ, Hinweise, KI-Angebot). */
export function ListImportProposalCard({
  item,
  onOpen,
  onDiscard,
  onAi,
  aiBusy = false,
}: {
  item: Extract<ListImportItem, { kind: "proposal" }>;
  onOpen: () => void;
  onDiscard: () => void;
  onAi?: () => void;
  aiBusy?: boolean;
}) {
  const t = useTranslations("assistant.listImport");
  const tTypes = useTranslations("assistant.listImport.types");
  const preview = item.analysis.preview;
  const included = preview.columns.filter((column) => column.include);
  const name = inputName(item.input, t);
  const ai = item.analysis.ai;
  const imported = preview.preview.source_file?.imported_lists ?? [];
  return (
    <section className="assistant-import-card" aria-label={t("title")}>
      <div className="assistant-card-head">
        <strong>{t("title")}</strong>
        {ai?.used ? <Badge variant="info">{t("withAi")}</Badge> : <Badge variant="neutral">{t("local")}</Badge>}
      </div>
      <p className="muted assistant-small">{name}</p>
      <dl className="assistant-import-tiles">
        <div className="assistant-import-tile">
          <dt>{t("tiles.entries")}</dt>
          <dd className="num">{preview.preview.create_count}</dd>
        </div>
        <div className="assistant-import-tile">
          <dt>{t("tiles.columns")}</dt>
          <dd className="num">{included.length}</dd>
        </div>
      </dl>
      {included.length ? (
        <ul className="assistant-import-sample">
          {included.slice(0, 5).map((column) => (
            <li key={column.key}>
              <span>{column.title}</span>
              <span className="muted">{tTypes(column.value_type)}</span>
            </li>
          ))}
        </ul>
      ) : (
        <p className="assistant-message-text">{t("none")}</p>
      )}
      {imported.length ? <p className="muted assistant-small">{t("alreadyImported", { name: imported[0].name, date: formatDate(imported[0].imported_at) })}</p> : null}
      {(preview.classification ?? 1) >= 2 ? <p className="muted assistant-small">{t("confidential")}</p> : null}
      {ai && !item.discarded && !item.used ? <ImportAiNotice ai={ai} name={name} busy={aiBusy} onAi={onAi} /> : null}
      <p className="muted assistant-small">{t("nothingCreated")}</p>
      {item.discarded || item.used ? (
        <p className="muted assistant-small">{item.used ? t("used") : t("discarded")}</p>
      ) : (
        <div className="assistant-import-actions">
          <button type="button" className="button-ghost" onClick={onDiscard}>{t("discard")}</button>
          <button type="button" className="button-primary" onClick={onOpen} disabled={included.length === 0}>{t("open")}</button>
        </div>
      )}
    </section>
  );
}

/** Ergebnis: Liste angelegt bzw. ergänzt, «Liste öffnen», «Rückgängig» mit Vorschau (useConfirm, danger). */
export function ListImportResultCard({ item, onUndo, onClose }: { item: Extract<ListImportItem, { kind: "result" }>; onUndo: () => void; onClose: () => void }) {
  const t = useTranslations("assistant.listImport");
  return (
    <section className="assistant-import-card assistant-import-result" aria-label={t("result.title", { count: item.created })}>
      <div className="assistant-card-head">
        <Badge variant="success" dot>{t(item.appended ? "result.appended" : "result.title", { count: item.created, name: item.listName })}</Badge>
      </div>
      {item.undone ? (
        <p className="muted assistant-small">{t("result.undone", { count: item.undone.deleted_count, kept: item.undone.kept_count })}</p>
      ) : (
        <div className="assistant-import-actions">
          <Link href={`/lists?open=${encodeURIComponent(item.listId)}` as Route} className="button-secondary" onClick={onClose}>{t("result.open")}</Link>
          {item.batchId && item.created > 0 ? <button type="button" className="button-ghost" onClick={onUndo}>{t("result.undo")}</button> : null}
        </div>
      )}
    </section>
  );
}

export function useListImportUndo() {
  const t = useTranslations("assistant.listImport.undo");
  const confirm = useConfirm();
  return async (batchId: string): Promise<ListImportUndoResult | null> => {
    const plan = await browserApiFetch<ListImportUndoPreview>(`/api/list-import-batches/${encodeURIComponent(batchId)}/undo-preview`);
    if (plan.status !== "active") return null;
    const parts = [t("confirm.deletes", { count: plan.delete_count })];
    if (plan.kept_count) parts.push(t("confirm.kept", { count: plan.kept_count }));
    if (plan.updated_count) parts.push(t("confirm.updated", { count: plan.updated_count }));
    const ok = await confirm({ title: t("confirm.title"), message: parts.join(" "), confirmLabel: t("confirm.action", { count: plan.delete_count }), tone: "danger" });
    if (!ok) return null;
    return browserApiFetch<ListImportUndoResult>(`/api/list-import-batches/${encodeURIComponent(batchId)}/undo`, { method: "POST" });
  };
}

const SPREADSHEET = /\.(xlsx|xlsm|xls|ods|csv)$/i;

/** «Aus Dateien» (Konzept §14.6, A1): Tabellen-Datei aus «Dateien» suchen; gelesen wird sie mit den Rechten der Person. */
export function StoredFilePicker({ open, onClose, onPick }: { open: boolean; onClose: () => void; onPick: (file: { id: string; name: string }) => void }) {
  const t = useTranslations("assistant.listImport.picker");
  const [query, setQuery] = useState("");
  const [items, setItems] = useState<FileOverviewItem[] | null>(null);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    if (!open) return;
    let active = true;
    const timer = setTimeout(() => {
      const params = new URLSearchParams({ exclude_images: "true", limit: "40", sort_by: "created_at", sort_dir: "desc" });
      if (query.trim()) params.set("search", query.trim());
      browserApiFetch<FileOverviewItem[]>(`/api/files?${params.toString()}`)
        .then((loaded) => {
          if (!active) return;
          setFailed(false);
          setItems(loaded.filter((file) => SPREADSHEET.test(file.original_name)));
        })
        .catch(() => active && setFailed(true));
    }, 250);
    return () => {
      active = false;
      clearTimeout(timer);
    };
  }, [open, query]);
  return (
    <Modal open={open} onClose={onClose} title={t("title")} description={t("description")}>
      <div className="grid">
        <SearchInput value={query} onChange={setQuery} placeholder={t("search")} aria-label={t("search")} />
        {failed ? <p className="muted">{t("failed")}</p> : null}
        {items && !items.length ? <p className="muted">{t("empty")}</p> : null}
        <ul className="assistant-file-picker">
          {(items ?? []).map((file) => (
            <li key={file.id}>
              <button type="button" className="assistant-file-picker-item" onClick={() => onPick({ id: file.id, name: file.original_name })}>
                <span>{file.original_name}</span>
                <span className="muted assistant-small">{formatDate(file.created_at)}</span>
              </button>
            </li>
          ))}
        </ul>
      </div>
    </Modal>
  );
}
